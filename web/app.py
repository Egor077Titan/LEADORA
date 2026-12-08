import datetime
import os

from fastapi import FastAPI, Request, HTTPException, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from vkbottle import API

from config import TOKEN, DB_PATH, WEB_ADMIN_TOKEN
from db import get_db, init_db

app = FastAPI(title="VK Faction Manager")
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))
api = API(TOKEN)

init_db()


def _load_leaders():
    with get_db() as conn:
        rows = conn.execute(
            """SELECT l.id, l.user_id, l.rank, l.appointed_at, l.removed_at,
                      l.inactive, l.extra_rep, l.appoint_type, l.is_active,
                      f.name AS faction, s.name AS server,
                      (SELECT COUNT(*) FROM punishments WHERE leader_id=l.id AND ptype='v' AND active=1) AS v,
                      (SELECT COUNT(*) FROM punishments WHERE leader_id=l.id AND ptype='p' AND active=1) AS p
               FROM leaders l
               JOIN factions f ON f.id=l.faction_id
               JOIN servers s ON s.id=f.server_id
               ORDER BY l.is_active DESC, l.appointed_at DESC"""
        ).fetchall()
    out = []
    for r in rows:
        appointed = datetime.datetime.fromisoformat(r["appointed_at"])
        days = (datetime.datetime.now() - appointed).days
        out.append({
            "id": r["id"],
            "user_id": r["user_id"],
            "vk_link": f"https://vk.com/id{r['user_id']}",
            "rank": r["rank"],
            "server": r["server"],
            "faction": r["faction"],
            "inactive": bool(r["inactive"]),
            "extra_rep": r["extra_rep"],
            "appoint_type": r["appoint_type"],
            "appointed": appointed.strftime("%d.%m.%Y"),
            "removed": (datetime.datetime.fromisoformat(r["removed_at"]).strftime("%d.%m.%Y")
                        if r["removed_at"] else "—"),
            "days": days,
            "v": r["v"],
            "p": r["p"],
            "is_active": bool(r["is_active"]),
        })
    return out


def _load_watchers():
    with get_db() as conn:
        rows = conn.execute(
            """SELECT w.user_id, f.name AS faction, s.name AS server
               FROM watchers w
               JOIN factions f ON f.id = w.faction_id
               JOIN servers s ON s.id = f.server_id
               ORDER BY f.name, w.user_id"""
        ).fetchall()
    return [
        {"user_id": r["user_id"], "vk_link": f"https://vk.com/id{r['user_id']}",
         "faction": r["faction"], "server": r["server"]}
        for r in rows
    ]


def _load_chats():
    with get_db() as conn:
        rows = conn.execute("SELECT id, name, chat_id FROM chat_targets ORDER BY name").fetchall()
    return [dict(r) for r in rows]


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse("index.html", {
        "request": request,
        "leaders": _load_leaders(),
        "watchers": _load_watchers(),
        "chats": _load_chats(),
    })


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/leaders")
async def api_leaders():
    return _load_leaders()


@app.get("/api/watchers")
async def api_watchers():
    return _load_watchers()


@app.post("/api/invite")
async def api_invite(
    user_link: str = Form(...),
    chat_name: str = Form(...),
    token: str = Form(...),
):
    if token != WEB_ADMIN_TOKEN:
        raise HTTPException(403, "Bad token")

    # Резолвим пользователя
    try:
        user_id = int(user_link.strip().rstrip("/").split("/")[-1].replace("id", ""))
    except ValueError:
        try:
            res = await api.utils.resolve_screen_name(screen_name=user_link.strip().split("/")[-1])
            if res.type != "user":
                raise HTTPException(400, "Не пользователь")
            user_id = res.object_id
        except Exception as e:
            raise HTTPException(400, f"Не удалось распознать пользователя: {e}")

    with get_db() as conn:
        row = conn.execute("SELECT chat_id FROM chat_targets WHERE name=?", (chat_name,)).fetchone()
    if not row:
        raise HTTPException(404, "Конфа не найдена")

    chat_id = row["chat_id"]
    try:
        await api.messages.add_chat_user(chat_id=chat_id, user_id=user_id)
    except Exception as e:
        raise HTTPException(500, f"VK API error: {e}")

    return RedirectResponse("/?ok=invited", status_code=303)
