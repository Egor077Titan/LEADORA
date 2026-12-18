import asyncio
import datetime
import re
import time

from vkbottle import API

from config import TOKEN
from db import get_db

_api = None


def get_api():
    global _api
    if _api is None:
        _api = API(token=TOKEN)
    return _api


_ID_RE = re.compile(r"^\[?(?:id)?(\d+)(?:\|.*)?\]?$", re.IGNORECASE)


def parse_vk_id(raw: str):
    """Понимает 123, id123, [id123|имя], ссылки vk.com/id123."""
    if not raw:
        return 0
    raw = str(raw).strip()
    m = re.search(r"\[(?:id)(\d+)\|", raw, re.IGNORECASE)
    if m:
        return int(m.group(1))
    if raw.isdigit():
        return int(raw)
    m = re.match(r"^id(\d+)$", raw, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:vk\.(?:com|ru)|vk\.me)/(?:id)?(\d+)(?:[/?#]|$)", raw, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return 0


async def resolve_user_id(raw: str) -> int:
    """ID из числа/ссылки или короткого имени через VK API."""
    uid = parse_vk_id(raw)
    if uid:
        return uid
    name = (raw or "").strip()
    if not name or not TOKEN:
        return 0
    name = re.sub(
        r"^(https?://)?(m\.)?(vk\.(com|ru)|vk\.me)/", "", name, flags=re.IGNORECASE
    )
    name = name.split("?")[0].split("#")[0].strip("/")
    if not name or name.startswith("club") or name.startswith("public"):
        return 0
    try:
        res = await get_api().utils.resolve_screen_name(screen_name=name)
        if res and getattr(res, "type", None) == "user":
            return int(res.object_id)
    except Exception:
        pass
    return 0


async def ensure_names(user_ids):
    """Догружает имена пользователей в кэш vk_names и возвращает {id: name}."""
    ids = {int(uid) for uid in user_ids if uid and int(uid) > 0}
    result = {}
    if not ids:
        return result
    with get_db() as conn:
        placeholders = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT user_id, name FROM vk_names WHERE user_id IN ({placeholders})",
            (*ids,),
        ).fetchall()
    for uid, name in rows:
        result[uid] = name
    missing = sorted(ids - set(result))
    if not missing or not TOKEN:
        return result
    for start in range(0, len(missing), 100):
        chunk = missing[start:start + 100]
        try:
            users = await get_api().users.get(user_ids=chunk)
        except Exception:
            break
        now = datetime.datetime.now().isoformat()
        with get_db() as conn:
            for user in users or []:
                uid = int(getattr(user, "id", 0) or 0)
                if not uid:
                    continue
                first = getattr(user, "first_name", "") or ""
                last = getattr(user, "last_name", "") or ""
                name = f"{first} {last}".strip() or f"id{uid}"
                result[uid] = name
                conn.execute(
                    "INSERT INTO vk_names (user_id, name, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, "
                    "updated_at=excluded.updated_at",
                    (uid, name, now),
                )
        await asyncio.sleep(0.34)
    return result


def short_chat_id(chat_id: int) -> int:
    return chat_id - 2000000000 if chat_id >= 2000000000 else int(chat_id)


async def get_chat_invite_link(chat_id: int, stored_link: str = None):
    """Возвращает ссылку-приглашение беседы: сохранённую или через VK API."""
    if stored_link:
        return stored_link
    if not TOKEN or not chat_id:
        return None
    real_id = short_chat_id(chat_id)
    peer_id = 2000000000 + real_id
    api = get_api()
    for reset_val in (0, 1):
        try:
            res = await api.request(
                "messages.getInviteLink",
                {"peer_id": peer_id, "reset": reset_val},
            )
            link = res.get("link") if isinstance(res, dict) else getattr(res, "link", None)
            if link:
                return link
        except Exception:
            continue
    try:
        res = await api.messages.get_invite_link(peer_id=peer_id)
        link = res.get("link") if isinstance(res, dict) else getattr(res, "link", None)
        if link:
            return link
    except Exception:
        pass
    return None


async def send_invite_links_to_user(user_id: int, chats):
    """Отправляет пользователю в ЛС ссылки-приглашения в выбранные беседы.

    chats — список словарей с ключами name, chat_id, invite_link.
    Возвращает {"sent": bool, "links": [(name, link)], "failed": [name], "error": str|None}.
    """
    links = []
    failed = []
    for idx, chat in enumerate(chats or []):
        name = chat.get("name") or f"Беседа {chat.get('chat_id')}"
        link = await get_chat_invite_link(
            int(chat.get("chat_id") or 0), chat.get("invite_link")
        )
        if link:
            links.append((name, link))
        else:
            failed.append(name)
        if idx + 1 < len(chats or []):
            await asyncio.sleep(0.34)

    result = {"sent": False, "links": links, "failed": failed, "error": None}
    if not links:
        result["error"] = "не удалось получить ссылки-приглашения"
        return result
    if not TOKEN:
        result["error"] = "VK_TOKEN не задан — ссылки не отправлены в ЛС"
        return result
    lines = ["🔗 Ссылки-приглашения в беседы:"]
    for name, link in links:
        lines.append(f"• {name}: {link}")
    if failed:
        lines.append("")
        lines.append("⚠️ Не удалось получить ссылку: " + ", ".join(failed))
    try:
        await get_api().messages.send(
            user_id=int(user_id),
            message="\n".join(lines),
            random_id=int(time.time() * 1000) % 2_000_000_000,
        )
    except Exception as exc:
        result["error"] = f"не удалось отправить сообщение ВКонтакте: {exc}"
        return result
    result["sent"] = True
    return result


async def kick_from_group(group_chat_id: int, user_id: int):
    """Кикает пользователя из всех бесед группы. Возвращает (kicked, failed)."""
    kicked, failed = [], []
    if not TOKEN or not user_id:
        return kicked, failed
    with get_db() as conn:
        if group_chat_id:
            rows = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE COALESCE(group_chat_id, chat_id)=? OR chat_id=? ORDER BY id",
                (group_chat_id, group_chat_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE group_chat_id IS NULL ORDER BY id"
            ).fetchall()
    if not rows:
        return kicked, failed
    for name, chat_id in rows:
        try:
            await get_api().messages.remove_chat_user(
                chat_id=short_chat_id(chat_id), member_id=user_id
            )
            kicked.append(name)
        except Exception:
            failed.append(name)
        await asyncio.sleep(0.35)
    return kicked, failed
