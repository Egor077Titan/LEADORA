import asyncio
import datetime
import os
import threading
import traceback
from contextlib import asynccontextmanager
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile as StarletteUploadFile

from config import (
    COOKIE_SECURE,
    SESSION_TTL_DAYS,
    SKIN_DIR,
    SKIN_MAX_FILES,
    SKIN_MAX_MB,
)
from db import get_db, init_db
from webapp import services, vk
from webapp.auth import (
    accessible_groups,
    create_session,
    delete_session,
    get_explicit_role,
    get_session,
    is_admin_user,
    redeem_login_code,
    resolve_access,
    user_can_open_panel,
)
from webapp.vk import ensure_names, resolve_user_id

COOKIE_NAME = "leadora_session"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

BUILD = "2026-12-18-3"

_schema_ready = False
_schema_lock = threading.Lock()


def _columns(conn, table):
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except Exception:
        return set()


def _ensure_panel_schema_fallback():
    """Страховка, если на сервере остался старый db.py.

    Создаёт критичные для панели таблицу/колонки, из-за отсутствия которых
    падали страницы лидеров и скинов.
    """
    with get_db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS inactive_requests ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "leader_id INTEGER NOT NULL, "
            "user_id INTEGER NOT NULL, "
            "faction_id INTEGER NOT NULL, "
            "group_chat_id INTEGER, "
            "requested_by INTEGER, "
            "action TEXT NOT NULL DEFAULT 'inactive', "
            "until_date TEXT, "
            "reason TEXT, "
            "status TEXT NOT NULL DEFAULT 'pending', "
            "reviewed_by INTEGER, "
            "reviewed_at TEXT, "
            "review_comment TEXT, "
            "created_at TEXT NOT NULL)"
        )
        columns = {
            "leaders": {
                "inactive_until": "TEXT",
                "removed_reason": "TEXT",
                "removed_by": "INTEGER",
            },
            "skins": {
                "batch_id": "TEXT",
                "source_url": "TEXT",
            },
        }
        for table, wanted in columns.items():
            existing = _columns(conn, table)
            for name, sql_type in wanted.items():
                if name in existing:
                    continue
                try:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"
                    )
                except Exception:
                    pass
        for sql in (
            "CREATE INDEX IF NOT EXISTS idx_inactive_req_group "
            "ON inactive_requests(group_chat_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_skins_batch ON skins(batch_id)",
        ):
            try:
                conn.execute(sql)
            except Exception:
                pass


def _ensure_schema():
    """Гарантирует таблицы/колонки панели независимо от способа запуска."""
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        init_db()
        _ensure_panel_schema_fallback()
        _schema_ready = True


async def _inactivity_loop():
    while True:
        await asyncio.sleep(300)
        try:
            await asyncio.to_thread(services.process_expired_inactivity)
        except Exception:
            traceback.print_exc()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _ensure_schema()
    try:
        await asyncio.to_thread(services.process_expired_inactivity)
    except Exception:
        traceback.print_exc()
    task = asyncio.create_task(_inactivity_loop())
    try:
        yield
    finally:
        task.cancel()


# Инициализируем/мигрируем схему сразу при импорте приложения панели:
# так таблицы и новые колонки появятся, даже если ASGI-сервер запущен
# без lifespan или панель поднята отдельным процессом.
_ensure_schema()

app = FastAPI(title="LEADORA Panel", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")


# ============================================================
#  Вспомогательные функции
# ============================================================
def _to_int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _redirect(url: str, ok: str = None, err: str = None):
    params = {}
    if ok:
        params["ok"] = ok
    if err:
        params["err"] = err
    if params:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urlencode(params)}"
    return RedirectResponse(url, status_code=303)


def _group_url(group_chat_id, path: str = "/", **params):
    query = {"group": int(group_chat_id or 0)}
    query.update({k: v for k, v in params.items() if v not in (None, "")})
    return f"{path}?{urlencode(query)}"


def _check_csrf(session, form):
    if (form.get("csrf") or "") != session.get("csrf"):
        raise HTTPException(status_code=400, detail="Неверный токен формы. Обновите страницу.")


def _session_from_request(request: Request):
    return get_session(request.cookies.get(COOKIE_NAME))


def _build_ctx(request: Request, session):
    user_id = int(session["user_id"])
    groups = accessible_groups(user_id)
    if not groups:
        if is_admin_user(user_id) or get_explicit_role(user_id) == "supervisor":
            groups = [{"id": 0, "name": "Без группы"}]
        else:
            return {
                "session": session,
                "user_id": user_id,
                "groups": [],
                "group": 0,
                "group_name": "Нет доступных групп",
                "access": None,
                "denied": True,
            }
    requested = request.query_params.get("group")
    selected = None
    if requested is not None and str(requested).strip().lstrip("-").isdigit():
        requested_id = int(requested)
        selected = next((g for g in groups if g["id"] == requested_id), None)
    if selected is None:
        selected = next((g for g in groups if g.get("kind", "main") == "main"), groups[0])
    # Данные всегда привязаны к главной беседе; выбранная дочерняя
    # (привязанная) беседа используется только как контекст переключателя.
    group_id = int(selected.get("main_id", selected["id"]))
    group_name = next(
        (
            g["name"] for g in groups
            if g["id"] == group_id and g.get("kind", "main") == "main"
        ),
        selected.get("main_name") or selected["name"],
    )
    return {
        "session": session,
        "user_id": user_id,
        "groups": groups,
        "group": group_id,
        "selected_group": selected["id"],
        "selected_group_name": selected["name"],
        "group_name": group_name,
        "access": resolve_access(user_id, group_id),
        "denied": False,
    }


async def _render(request: Request, ctx, template: str, status_code: int = 200, **extra):
    names = await ensure_names([ctx["user_id"]])
    data = {
        "request": request,
        "user_id": ctx["user_id"],
        "user_name": names.get(ctx["user_id"], f"id{ctx['user_id']}"),
        "groups": ctx.get("groups") or [],
        "group": ctx.get("group") or 0,
        "selected_group": ctx.get("selected_group", ctx.get("group") or 0),
        "group_name": ctx.get("group_name") or "",
        "access": ctx.get("access"),
        "csrf": ctx["session"]["csrf"],
        "ok": request.query_params.get("ok"),
        "err": request.query_params.get("err"),
    }
    data.update(extra)
    return templates.TemplateResponse(request, template, data, status_code=status_code)


async def _require_ctx(request: Request):
    _ensure_schema()
    session = _session_from_request(request)
    if not session:
        return None, None, RedirectResponse("/login", status_code=303)
    ctx = _build_ctx(request, session)
    return session, ctx, None


def _denied_response(request, ctx, message: str, status_code: int = 403):
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "request": request,
            "user_id": ctx["user_id"],
            "user_name": f"id{ctx['user_id']}",
            "groups": ctx.get("groups") or [],
            "group": ctx.get("group") or 0,
            "selected_group": ctx.get("selected_group", ctx.get("group") or 0),
            "group_name": ctx.get("group_name") or "",
            "access": ctx.get("access"),
            "csrf": ctx["session"]["csrf"],
            "ok": None,
            "err": None,
            "message": message,
        },
        status_code=status_code,
    )


# ============================================================
#  Здоровье, вход, выход
# ============================================================
@app.get("/health")
async def health():
    try:
        _ensure_schema()
        with get_db() as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            leader_cols = _columns(conn, "leaders")
            skin_cols = _columns(conn, "skins")
        schema_ok = (
            "inactive_requests" in tables
            and "inactive_until" in leader_cols
            and "source_url" in skin_cols
            and "batch_id" in skin_cols
        )
        return JSONResponse({
            "status": "ok" if schema_ok else "degraded",
            "build": BUILD,
            "schema": "ok" if schema_ok else "outdated",
        })
    except Exception as exc:
        return JSONResponse(
            {"status": "error", "build": BUILD, "error": str(exc)},
            status_code=500,
        )


@app.get("/login")
async def login_page(request: Request):
    _ensure_schema()
    session = _session_from_request(request)
    current_user = None
    if session:
        uid = int(session["user_id"])
        names = await ensure_names([uid])
        current_user = {"id": uid, "name": names.get(uid, f"id{uid}")}
    code = (request.query_params.get("code") or "").strip()
    if not (len(code) == 6 and code.isdigit()):
        code = ""
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "request": request,
            "err": request.query_params.get("err"),
            "ok": request.query_params.get("ok"),
            "code": code,
            "current_user": current_user,
        },
    )


@app.post("/login")
async def login_submit(request: Request):
    _ensure_schema()
    form = await request.form()
    user_id, group_chat_id = redeem_login_code(form.get("code") or "")
    if not user_id:
        return _redirect(
            "/login",
            err="Код неверный, уже использован или истёк. Отправьте боту /panel ещё раз.",
        )
    if not user_can_open_panel(user_id):
        return _redirect(
            "/login",
            err="У вас пока нет доступа к панели. Доступ появляется у лидеров, замов, "
                "следящих и назначенных администраторов.",
        )
    # Вход под другим аккаунтом в том же браузере: закрываем прежнюю сессию.
    old_token = request.cookies.get(COOKIE_NAME)
    if old_token:
        delete_session(old_token)
    session = create_session(user_id)
    target = "/"
    if group_chat_id is not None:
        target = _group_url(group_chat_id, "/")
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        session["token"],
        max_age=SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE,
        path="/",
    )
    return response


@app.post("/logout")
async def logout(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    delete_session(token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


# ============================================================
#  Главная
# ============================================================
@app.get("/")
async def dashboard(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    if ctx.get("denied") or ctx.get("access") is None:
        return _denied_response(
            request, ctx,
            "У вас нет доступа к этой группе. Напишите боту /panel, чтобы войти заново.",
            403,
        )
    stats = services.group_stats(ctx["group"])
    audit = services.list_audit(ctx["group"], 12)
    names = await ensure_names([row["user_id"] for row in audit if row["user_id"]])
    for row in audit:
        uid = row["user_id"]
        row["user_name"] = names.get(uid, f"id{uid}") if uid else "Система"
    return await _render(
        request, ctx, "dashboard.html",
        stats=stats, audit=audit,
        access=ctx["access"],
    )


# ============================================================
#  Лидеры и замы
# ============================================================
@app.get("/leaders")
async def leaders_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа к этой группе.", 403)

    rank = request.query_params.get("rank") or "all"
    if rank not in ("all", "leader", "deputy"):
        rank = "all"
    faction_filter = _to_int(request.query_params.get("faction"), 0)

    rows = services.list_leaders(
        ctx["group"],
        rank=None if rank == "all" else rank,
        faction_id=faction_filter or None,
    )
    names = await ensure_names([r["user_id"] for r in rows])
    for row in rows:
        row["user_name"] = names.get(row["user_id"], f"id{row['user_id']}")
        row["rank_label"] = "Лидер" if (row["rank"] or "").lower() in ("leader", "лидер") else "Зам"
        row["can_dismiss"] = access.can_dismiss(row)
        row["can_manage"] = access.can_manage_member(row)
        row["can_rep"] = access.can_adjust_rep_for(row)
        row["inactive_until"] = row.get("inactive_until") or ""

    raw_requests = services.list_inactive_requests(ctx["group"], status="pending")
    req_names = await ensure_names([
        r["user_id"] for r in raw_requests
    ] + [r["requested_by"] for r in raw_requests if r["requested_by"]])
    pending_by_leader = {}
    for req in raw_requests:
        req["user_name"] = req_names.get(req["user_id"], f"id{req['user_id']}")
        req["requested_by_name"] = (
            req_names.get(req["requested_by"], f"id{req['requested_by']}")
            if req["requested_by"] else "—"
        )
        req["created_str"] = "—"
        try:
            req["created_str"] = datetime.datetime.fromisoformat(
                req["created_at"]
            ).strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            pass
        pending_by_leader[req["leader_id"]] = req
    for row in rows:
        req = pending_by_leader.get(row["id"])
        if req:
            row["pending_request"] = req
            if req["action"] == "inactive":
                row["inactive_until"] = req["until_date"] or row["inactive_until"]

    can_review_inactive = access.is_admin or access.is_supervisor
    factions = services.list_factions(ctx["group"])
    return await _render(
        request, ctx, "leaders.html",
        leaders=rows, factions=factions, rank=rank,
        faction_filter=faction_filter, access=access,
        today=datetime.date.today().isoformat(),
        inactive_requests=raw_requests if can_review_inactive else [],
        can_review_inactive=can_review_inactive,
    )


@app.post("/leaders/dismiss")
async def leaders_dismiss(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    form = await request.form()
    _check_csrf(session, form)
    record_id = _to_int(form.get("record_id"))
    record = services.get_record(record_id)
    if not record or (record["group_chat_id"] or 0) != ctx["group"]:
        return _redirect(_group_url(ctx["group"], "/leaders"), err="Запись не найдена.")
    if not access.can_dismiss(record):
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Недостаточно прав для снятия этой должности.",
        )
    reason = (form.get("reason") or "").strip()
    if not reason:
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Укажите причину снятия — без причины снятие с сайта недоступно.",
        )
    try:
        result = await services.dismiss_record(record_id, reason, ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/leaders"), err=str(exc))

    parts = [
        f"Снято: id{record['user_id']} — «{record['faction_name']}».",
        f"Причина: {result['reason']}.",
    ]
    if result["remaining"]:
        parts.append(f"Остались другие должности ({result['remaining']}) — кик не выполнялся.")
    elif result["kicked"]:
        parts.append("Кикнут из бесед: " + ", ".join(result["kicked"]) + ".")
    if result["failed"]:
        parts.append(
            "Не удалось кикнуть из: " + ", ".join(result["failed"])
            + " (бот не админ или пользователь — создатель беседы)."
        )
    return _redirect(_group_url(ctx["group"], "/leaders"), ok=" ".join(parts))


@app.post("/leaders/inactive")
async def leaders_inactive(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    form = await request.form()
    _check_csrf(session, form)
    record_id = _to_int(form.get("record_id"))
    record = services.get_record(record_id)
    if not record or (record["group_chat_id"] or 0) != ctx["group"]:
        return _redirect(_group_url(ctx["group"], "/leaders"), err="Запись не найдена.")
    if not access.can_manage_member(record):
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Недостаточно прав для изменения неактива.",
        )
    until = (form.get("until") or "").strip()
    reason = (form.get("reason") or "").strip()
    if access.is_admin or access.is_supervisor:
        try:
            services.set_inactive(record_id, until, ctx["user_id"])
        except ValueError as exc:
            return _redirect(_group_url(ctx["group"], "/leaders"), err=str(exc))
        msg = (
            f"Неактив установлен до {until} для id{record['user_id']}."
            if until else f"id{record['user_id']} возвращён в актив."
        )
        return _redirect(_group_url(ctx["group"], "/leaders"), ok=msg)

    # Лидер/зам не может менять неактив напрямую — создаётся заявка,
    # которую одобряет или отклоняет следящий/администратор.
    try:
        req = services.create_inactive_request(
            record_id, until, ctx["user_id"], reason
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/leaders"), err=str(exc))
    if req["action"] == "inactive":
        msg = (
            f"Заявка на неактив до {until} для id{record['user_id']} отправлена "
            "на одобрение следящему или администратору."
        )
    else:
        msg = (
            f"Заявка на возврат id{record['user_id']} в актив отправлена "
            "на одобрение следящему или администратору."
        )
    return _redirect(_group_url(ctx["group"], "/leaders"), ok=msg)


@app.post("/leaders/review_inactive")
async def leaders_review_inactive(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not (access.is_admin or access.is_supervisor):
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Одобрять и отклонять заявки на неактив могут только следящие и администраторы.",
        )
    form = await request.form()
    _check_csrf(session, form)
    request_id = _to_int(form.get("request_id"))
    req = services.get_inactive_request(request_id)
    if not req or int(req["group_chat_id"] or 0) != ctx["group"]:
        return _redirect(_group_url(ctx["group"], "/leaders"), err="Заявка не найдена.")
    action = (form.get("action") or "").strip().lower()
    if action not in ("approve", "reject"):
        return _redirect(_group_url(ctx["group"], "/leaders"), err="Неизвестное действие.")
    comment = (form.get("comment") or "").strip()
    try:
        result = services.review_inactive_request(
            request_id, action == "approve", comment, ctx["user_id"]
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/leaders"), err=str(exc))
    if result["status"] == "approved":
        if result["req_action"] == "inactive":
            msg = (
                f"Неактив для id{result['user_id']} одобрен до "
                f"{result['until_date']}."
            )
        else:
            msg = f"Возврат id{result['user_id']} в актив одобрен."
    else:
        msg = f"Заявка на неактив для id{result['user_id']} отклонена."
    return _redirect(_group_url(ctx["group"], "/leaders"), ok=msg)


@app.post("/leaders/rep")
async def leaders_rep(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    form = await request.form()
    _check_csrf(session, form)
    if not access.can_adjust_rep():
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Менять репутацию могут только следящие и администраторы.",
        )
    record_id = _to_int(form.get("record_id"))
    record = services.get_record(record_id)
    if not record or (record["group_chat_id"] or 0) != ctx["group"]:
        return _redirect(_group_url(ctx["group"], "/leaders"), err="Запись не найдена.")
    try:
        delta = int(str(form.get("delta") or "").replace(" ", ""))
    except ValueError:
        return _redirect(
            _group_url(ctx["group"], "/leaders"),
            err="Укажите целое число, например +5 или -3.",
        )
    try:
        new_value = services.adjust_rep(record_id, delta, ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/leaders"), err=str(exc))
    return _redirect(
        _group_url(ctx["group"], "/leaders"),
        ok=f"Репутация id{record['user_id']} изменена на {delta:+d}. Итого: {new_value}.",
    )


# ============================================================
#  Следящие
# ============================================================
@app.get("/supervisors")
async def supervisors_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа к этой группе.", 403)
    watchers = services.list_watchers(ctx["group"])
    names = await ensure_names(
        [w["user_id"] for w in watchers] + [w["added_by"] for w in watchers if w["added_by"]]
    )
    for w in watchers:
        w["user_name"] = names.get(w["user_id"], f"id{w['user_id']}")
        w["added_by_name"] = names.get(w["added_by"], f"id{w['added_by']}") if w["added_by"] else "—"
        try:
            w["added_str"] = datetime.datetime.fromisoformat(w["added_at"]).strftime("%d.%m.%Y")
        except (TypeError, ValueError):
            w["added_str"] = "—"
    factions = services.list_factions(ctx["group"])
    return await _render(
        request, ctx, "supervisors.html",
        watchers=watchers, factions=factions, access=access,
    )


@app.post("/supervisors/add")
async def supervisors_add(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.can_manage_watchers():
        return _redirect(_group_url(ctx["group"], "/supervisors"), err="Недостаточно прав.")
    form = await request.form()
    _check_csrf(session, form)
    raw = (form.get("user") or "").strip()
    uid = await resolve_user_id(raw)
    if not uid:
        return _redirect(
            _group_url(ctx["group"], "/supervisors"),
            err="Не удалось определить пользователя ВКонтакте.",
        )
    faction_id = _to_int(form.get("faction_id"))
    try:
        services.add_watcher(ctx["group"], uid, faction_id, ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/supervisors"), err=str(exc))
    return _redirect(
        _group_url(ctx["group"], "/supervisors"),
        ok=f"Следящий id{uid} добавлен.",
    )


@app.post("/supervisors/remove")
async def supervisors_remove(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.can_manage_watchers():
        return _redirect(_group_url(ctx["group"], "/supervisors"), err="Недостаточно прав.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.remove_watcher(_to_int(form.get("watcher_id")), ctx["group"], ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/supervisors"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/supervisors"), ok="Следящий удалён.")


# ============================================================
#  Серверы
# ============================================================
@app.get("/servers")
async def servers_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа к этой группе.", 403)
    if not access.is_admin:
        return _denied_response(request, ctx, "Управление серверами доступно администраторам.", 403)
    servers = services.list_servers(ctx["group"])
    return await _render(request, ctx, "servers.html", servers=servers, access=access)


@app.post("/servers/create")
async def servers_create(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/servers"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        server_id = services.create_server(form.get("name") or "")
        services.link_server(ctx["group"], server_id, ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/servers"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/servers"), ok="Сервер создан и привязан к группе.")


@app.post("/servers/link")
async def servers_link(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/servers"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.link_server(ctx["group"], _to_int(form.get("server_id")), ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/servers"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/servers"), ok="Сервер привязан к группе.")


@app.post("/servers/unlink")
async def servers_unlink(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/servers"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.unlink_server(ctx["group"], _to_int(form.get("server_id")), ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/servers"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/servers"), ok="Сервер отвязан от группы.")


# ============================================================
#  Фракции
# ============================================================
@app.get("/factions")
async def factions_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа к этой группе.", 403)
    if not access.is_admin:
        return _denied_response(request, ctx, "Управление фракциями доступно администраторам.", 403)
    factions = services.list_factions(ctx["group"])
    servers = services.list_servers(ctx["group"])
    return await _render(
        request, ctx, "factions.html",
        factions=factions, servers=servers, access=access,
    )


@app.post("/factions/create")
async def factions_create(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/factions"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.create_faction(
            ctx["group"],
            _to_int(form.get("server_id")),
            form.get("name") or "",
            form.get("max_days") or 0,
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/factions"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/factions"), ok="Фракция создана.")


@app.post("/factions/update")
async def factions_update(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/factions"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.update_faction_max_days(
            _to_int(form.get("faction_id")), ctx["group"], form.get("max_days") or 0
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/factions"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/factions"), ok="Максимальный срок обновлён.")


@app.post("/factions/delete")
async def factions_delete(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/factions"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.delete_faction(_to_int(form.get("faction_id")), ctx["group"], ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/factions"), err=str(exc))
    return _redirect(
        _group_url(ctx["group"], "/factions"),
        ok="Фракция удалена вместе с должностями, следящими и скинами.",
    )


# ============================================================
#  Скины
# ============================================================
@app.get("/skins")
async def skins_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа к этой группе.", 403)
    status = request.query_params.get("status") or "all"
    if status not in ("all", "pending", "approved", "rejected"):
        status = "all"

    if access.is_admin or access.is_supervisor:
        faction_ids = None
        upload_factions = services.list_factions(ctx["group"])
    elif access.is_leader:
        faction_ids = sorted(access.faction_ids)
        upload_factions = [
            f for f in services.list_factions(ctx["group"])
            if access.can_upload_skin(f["id"])
        ]
    else:
        faction_ids = []
        upload_factions = []

    raw_skins = services.list_skins(
        ctx["group"], faction_ids=faction_ids, status=None if status == "all" else status
    )
    names = await ensure_names(
        [s["user_id"] for s in raw_skins]
        + [s["reviewed_by"] for s in raw_skins if s["reviewed_by"]]
    )
    grouped = {}
    for row in raw_skins:
        key = row["batch_id"] or f"single-{row['id']}"
        card = grouped.get(key)
        if card is None:
            card = {
                "batch_id": row["batch_id"],
                "primary_id": row["id"],
                "user_id": row["user_id"],
                "faction_id": row["faction_id"],
                "faction_name": row["faction_name"],
                "server_name": row["server_name"],
                "uploaded_str": row["uploaded_str"],
                "status": row["status"],
                "comment": row["comment"],
                "reviewed_by": row["reviewed_by"],
                "reviewer_name": (
                    names.get(row["reviewed_by"], f"id{row['reviewed_by']}")
                    if row["reviewed_by"] else "—"
                ),
                "rep_awarded": 0,
                "source_url": "",
                "files": [],
            }
            grouped[key] = card
        if row.get("source_url") and not card.get("source_url"):
            card["source_url"] = row["source_url"]
        card["files"].append({
            "id": row["id"],
            "filename": row["filename"],
            "original_name": row["original_name"] or f"skin_{row['id']}",
        })
        card["rep_awarded"] += int(row["rep_awarded"] or 0)
    skins = []
    for card in grouped.values():
        card["files"].sort(key=lambda f: f["id"])
        card["primary_id"] = card["files"][0]["id"]
        card["files_count"] = len(card["files"])
        card["title"] = card["files"][0]["original_name"]
        card["user_name"] = names.get(card["user_id"], f"id{card['user_id']}")
        card["can_review"] = (
            access.can_approve_skins()
            and card["status"] == "pending"
            and card["user_id"] != ctx["user_id"]
        )
        skins.append(card)
    return await _render(
        request, ctx, "skins.html",
        skins=skins, status=status, upload_factions=upload_factions,
        access=access, max_mb=SKIN_MAX_MB,
        max_files=SKIN_MAX_FILES,
        rep_reward=services.SKIN_REP_REWARD,
    )


@app.post("/skins/upload")
async def skins_upload(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    form = await request.form()
    _check_csrf(session, form)
    faction_id = _to_int(form.get("faction_id"))
    if not access.can_upload_skin(faction_id):
        return _redirect(
            _group_url(ctx["group"], "/skins"),
            err="Загружать скины могут лидер и замы своей фракции, а также следящий или администратор.",
        )
    uploads = [
        u for u in form.getlist("files")
        if isinstance(u, StarletteUploadFile) and getattr(u, "filename", "")
    ]
    if not uploads:
        # Совместимость со старым полем из одного файла
        uploads = [
            u for u in form.getlist("file")
            if isinstance(u, StarletteUploadFile) and getattr(u, "filename", "")
        ]
    link = (form.get("link") or "").strip()
    if not uploads and not link:
        return _redirect(
            _group_url(ctx["group"], "/skins"),
            err="Выберите файл(ы) скина или укажите ссылку на изображение.",
        )
    if len(uploads) + (1 if link else 0) > SKIN_MAX_FILES:
        return _redirect(
            _group_url(ctx["group"], "/skins"),
            err=f"За один раз можно загрузить не более {SKIN_MAX_FILES} файлов.",
        )
    max_bytes = max(1, SKIN_MAX_MB) * 1024 * 1024
    files = []
    for upload in uploads:
        filename = upload.filename
        data = await upload.read(max_bytes + 1)
        if not data:
            return _redirect(
                _group_url(ctx["group"], "/skins"),
                err=f"Файл «{filename}» пустой.",
            )
        if len(data) > max_bytes:
            return _redirect(
                _group_url(ctx["group"], "/skins"),
                err=f"Файл «{filename}» больше {SKIN_MAX_MB} МБ.",
            )
        files.append((filename, data))
    if link:
        try:
            url_item = await asyncio.to_thread(services.fetch_skin_from_url, link)
        except ValueError as exc:
            return _redirect(_group_url(ctx["group"], "/skins"), err=str(exc))
        except Exception as exc:
            return _redirect(
                _group_url(ctx["group"], "/skins"),
                err=f"Не удалось загрузить изображение по ссылке: {exc}",
            )
        files.append(url_item)
    try:
        result = await asyncio.to_thread(
            services.save_skins_upload, ctx["user_id"], faction_id, files
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/skins"), err=str(exc))
    count = len(result["ids"])
    msg = (
        "Скин загружен и отправлен на проверку."
        if count == 1
        else f"Загружено файлов: {count}. Заявка отправлена на проверку."
    )
    return _redirect(_group_url(ctx["group"], "/skins"), ok=msg)


@app.post("/skins/review")
async def skins_review(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.can_approve_skins():
        return _redirect(
            _group_url(ctx["group"], "/skins"),
            err="Проверять скины могут только следящие и администраторы.",
        )
    form = await request.form()
    _check_csrf(session, form)
    skin_id = _to_int(form.get("skin_id"))
    skin = services.get_skin(skin_id)
    if not skin or (skin["group_chat_id"] or 0) != ctx["group"]:
        return _redirect(_group_url(ctx["group"], "/skins"), err="Скин не найден.")
    if skin["user_id"] == ctx["user_id"]:
        return _redirect(
            _group_url(ctx["group"], "/skins"),
            err="Нельзя проверять собственный скин.",
        )
    action = form.get("action")
    approve = action == "approve"
    if action not in ("approve", "reject"):
        return _redirect(_group_url(ctx["group"], "/skins"), err="Неизвестное действие.")
    try:
        result = services.review_skin(
            skin_id, approve, form.get("comment") or "", ctx["user_id"]
        )
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/skins"), err=str(exc))
    if approve:
        msg = "Скин одобрен."
        if result.get("files", 1) > 1:
            msg = f"Заявка из {result['files']} файлов одобрена."
        if result["awarded"]:
            msg += f" Начислена репутация +{result['awarded']}."
        else:
            msg += " Репутация не начислена: у автора нет активной должности."
    else:
        msg = "Скин отклонён."
        if result.get("files", 1) > 1:
            msg = f"Заявка из {result['files']} файлов отклонена."
    return _redirect(_group_url(ctx["group"], "/skins"), ok=msg)


@app.get("/skins/file/{skin_id}")
async def skins_file(request: Request, skin_id: int):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    skin = services.get_skin(skin_id)
    if not skin or (skin["group_chat_id"] or 0) != ctx["group"]:
        raise HTTPException(status_code=404, detail="Файл не найден")
    allowed = access.is_admin or access.is_supervisor or access.manage_faction(skin["faction_id"])
    if not allowed:
        raise HTTPException(status_code=403, detail="Нет доступа к файлу")
    path = os.path.join(SKIN_DIR, skin["filename"])
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(path)


# ============================================================
#  Доступ к панели
# ============================================================
@app.get("/access")
async def access_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _denied_response(request, ctx, "Управление доступом доступно администраторам.", 403)
    roles = services.list_panel_roles()
    names = await ensure_names(
        [r["user_id"] for r in roles] + [r["granted_by"] for r in roles if r["granted_by"]]
    )
    for role in roles:
        role["user_name"] = names.get(role["user_id"], f"id{role['user_id']}")
        role["granted_by_name"] = (
            names.get(role["granted_by"], f"id{role['granted_by']}")
            if role["granted_by"] else "—"
        )
        try:
            role["granted_str"] = datetime.datetime.fromisoformat(role["granted_at"]).strftime("%d.%m.%Y")
        except (TypeError, ValueError):
            role["granted_str"] = "—"
    return await _render(
        request, ctx, "access.html",
        roles=roles, access=access,
        grant_groups=services.list_all_linkable_groups(),
        grant_servers=services.list_linkable_servers(),
        grant_factions=services.list_linkable_factions(),
        grant_chats=services.list_chat_targets(None),
    )


@app.post("/access/grant")
async def access_grant(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/access"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    raw = (form.get("user") or "").strip()
    uid = await resolve_user_id(raw)
    if not uid:
        return _redirect(
            _group_url(ctx["group"], "/access"),
            err="Не удалось определить пользователя ВКонтакте.",
        )
    role = (form.get("role") or "").strip().lower()
    if role in ("leader", "deputy"):
        group_id = _to_int(form.get("group_chat_id"))
        server_id = _to_int(form.get("server_id"))
        faction_id = _to_int(form.get("faction_id"))
        faction = services.get_faction(faction_id) if faction_id else None
        if not group_id:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Выберите конкретную главную беседу.",
            )
        if not server_id:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Выберите сервер.",
            )
        if not faction:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Выберите фракцию выбранного сервера и главной беседы.",
            )
        if int(faction["group_chat_id"] or 0) != group_id:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Фракция не относится к выбранной главной беседе.",
            )
        if int(faction["server_id"] or 0) != server_id:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Фракция не относится к выбранному серверу.",
            )
        raw_chat_ids = []
        for value in form.getlist("chat_ids"):
            cid = _to_int(value)
            if cid and cid not in raw_chat_ids:
                raw_chat_ids.append(cid)
        if not raw_chat_ids:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Выберите хотя бы одну беседу для отправки ссылок-приглашений.",
            )
        allowed_chats = {
            int(c["chat_id"]): c
            for c in services.list_chat_targets(group_id)
        }
        bad_chat = next((cid for cid in raw_chat_ids if cid not in allowed_chats), None)
        if bad_chat is not None:
            return _redirect(
                _group_url(ctx["group"], "/access"),
                err="Выбранная беседа не относится к указанной главной беседе.",
            )
        try:
            granted = services.grant_leader_access(uid, faction_id, role, ctx["user_id"])
        except ValueError as exc:
            return _redirect(_group_url(ctx["group"], "/access"), err=str(exc))
        chats = [allowed_chats[cid] for cid in raw_chat_ids]
        invite_res = await vk.send_invite_links_to_user(uid, chats)
        rank_text = "Лидер" if role == "leader" else "Зам"
        msg = (
            f"Доступ выдан: id{uid} — {rank_text} фракции «{granted['faction_name']}» "
            f"({granted['server_name']})."
        )
        if invite_res.get("sent"):
            names = ", ".join(name for name, _link in invite_res.get("links", []))
            msg += f" Ссылки-приглашения отправлены в ЛС: {names}."
            if invite_res.get("failed"):
                msg += (
                    " Не удалось получить ссылку: "
                    + ", ".join(invite_res["failed"]) + "."
                )
        else:
            msg += (
                " ⚠️ Ссылки-приглашения не отправлены: "
                + (invite_res.get("error") or "неизвестная ошибка") + "."
            )
        return _redirect(
            _group_url(group_id, "/access"), ok=msg
        )
    if role in ("admin", "supervisor"):
        try:
            services.grant_panel_role(uid, role, ctx["user_id"])
        except ValueError as exc:
            return _redirect(_group_url(ctx["group"], "/access"), err=str(exc))
        return _redirect(
            _group_url(ctx["group"], "/access"),
            ok=f"Доступ выдан пользователю id{uid}.",
        )
    return _redirect(
        _group_url(ctx["group"], "/access"),
        err="Выберите роль: лидер, зам, следящий или администратор.",
    )


@app.post("/access/revoke")
async def access_revoke(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not access.is_admin:
        return _redirect(_group_url(ctx["group"], "/access"), err="Только для администраторов.")
    form = await request.form()
    _check_csrf(session, form)
    try:
        services.revoke_panel_role(_to_int(form.get("user_id")), ctx["user_id"])
    except ValueError as exc:
        return _redirect(_group_url(ctx["group"], "/access"), err=str(exc))
    return _redirect(_group_url(ctx["group"], "/access"), ok="Доступ отозван.")


# ============================================================
#  Журнал действий
# ============================================================
@app.get("/audit")
async def audit_page(request: Request):
    session, ctx, redirect = await _require_ctx(request)
    if redirect:
        return redirect
    access = ctx.get("access")
    if ctx.get("denied") or access is None:
        return _denied_response(request, ctx, "Нет доступа.", 403)
    if not (access.is_admin or access.is_supervisor):
        return _denied_response(request, ctx, "Журнал доступен следящим и администраторам.", 403)
    rows = services.list_audit(ctx["group"], 150)
    names = await ensure_names([r["user_id"] for r in rows if r["user_id"]])
    for row in rows:
        uid = row["user_id"]
        row["user_name"] = names.get(uid, f"id{uid}") if uid else "Система"
    return await _render(request, ctx, "audit.html", rows=rows, access=access)
