import datetime
import re

from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db, get_setting, set_setting

bp = Blueprint("common")

USER_NAME_CACHE = {}

_MENTION_RE = re.compile(r"\[(?:id|club)(\d+)\|")
_STAR_ID_RE = re.compile(r"^\*id(\d+)$", re.IGNORECASE)


# ============================================================
#  Команды и права
# ============================================================
def command(message: Message, name: str) -> bool:
    """Точное совпадение первой команды (чтобы /ban не перехватывал /banlist)."""
    if not getattr(message, "text", None):
        return False
    first = message.text.split(maxsplit=1)[0].lower()
    return first.split("@", 1)[0] == name.lower()


def get_owner_id() -> int:
    if OWNER_ID:
        return OWNER_ID
    value = get_setting("owner_id")
    try:
        return int(value) if value else 0
    except (TypeError, ValueError):
        return 0


def is_owner(message: Message) -> bool:
    owner = get_owner_id()
    return bool(owner and message.from_id == owner)


def get_effective_chat_id(chat_id):
    """Для дочерней беседы возвращает ID главной. Для остальных — свой ID."""
    if not chat_id:
        return chat_id
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT main_chat_id FROM chat_links WHERE linked_chat_id=?",
                (chat_id,),
            ).fetchone()
            if row:
                return row[0]
    except Exception:
        pass
    return chat_id


def has_registered_chats() -> bool:
    try:
        with get_db() as conn:
            return conn.execute(
                "SELECT 1 FROM chat_targets LIMIT 1"
            ).fetchone() is not None
    except Exception:
        return False


def is_group_chat(chat_id) -> bool:
    if not chat_id:
        return False
    if get_effective_chat_id(chat_id) != chat_id:
        return True
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT 1 FROM chat_targets WHERE chat_id=? LIMIT 1",
                (chat_id,),
            ).fetchone()
            return row is not None
    except Exception:
        return False


async def require_group(message: Message):
    """
    Возвращает (group_chat_id, ok).
    Пока ни одна беседа не зарегистрирована — режим совместимости.
    """
    if not message.chat_id:
        await message.answer("⚠️ Эта команда работает только в беседе.")
        return None, False
    group_chat_id = get_effective_chat_id(message.chat_id)
    if not has_registered_chats():
        # Режим совместимости: данных, привязанных к беседе, ещё нет.
        return None, True
    if not is_group_chat(message.chat_id):
        await message.answer(
            "⚠️ Эта беседа не привязана к главной группе.\n"
            "Зайдите в главную беседу и выполните /conf_add [название], "
            "затем в этой беседе: /conf_link [название главной]."
        )
        return None, False
    return group_chat_id, True


async def get_chat_title(message: Message) -> str:
    try:
        res = await message.ctx_api.messages.get_conversations_by_id(
            peer_ids=[message.peer_id]
        )
        if res.items:
            return res.items[0].chat_settings.title
    except Exception:
        pass
    return f"Беседа {message.chat_id}"


_MEMBERS_CACHE = {}


async def _get_members(message: Message):
    """Список участников беседы с кэшем на 60 секунд (лимиты ВК)."""
    peer_id = message.peer_id
    if not peer_id:
        return []
    cached = _MEMBERS_CACHE.get(peer_id)
    now = datetime.datetime.now().timestamp()
    if cached and now - cached[0] < 60:
        return cached[1]
    try:
        members = await message.ctx_api.messages.get_conversation_members(
            peer_id=peer_id
        )
        items = list(members.items or [])
        _MEMBERS_CACHE[peer_id] = (now, items)
        return items
    except Exception:
        return cached[1] if cached else []


async def is_chat_admin(message: Message, user_id: int = None) -> bool:
    user_id = user_id or message.from_id
    if not user_id:
        return False
    for m in await _get_members(message):
        if getattr(m, "member_id", None) == user_id and (
            getattr(m, "is_admin", False) or getattr(m, "is_owner", False)
        ):
            return True
    return False


async def is_chat_owner(message: Message, user_id: int = None) -> bool:
    user_id = user_id or message.from_id
    if not user_id:
        return False
    for m in await _get_members(message):
        if getattr(m, "member_id", None) == user_id and getattr(m, "is_owner", False):
            return True
    return False


async def send_long(message: Message, text: str, limit: int = 3900):
    """Делит длинный текст на несколько сообщений (лимит ВК ~4096)."""
    text = text or ""
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        await message.answer(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        await message.answer(text)


# ============================================================
#  Имена / ники / упоминания
# ============================================================
async def get_user_name(message: Message, user_id: int) -> str:
    if user_id in USER_NAME_CACHE:
        return USER_NAME_CACHE[user_id]
    try:
        if user_id < 0:
            res = await message.ctx_api.groups.get_by_id(group_ids=[abs(user_id)])
            items = getattr(res, "groups", None) or getattr(res, "items", None) or []
            if items:
                name = items[0].name
                USER_NAME_CACHE[user_id] = name
                return name
        else:
            users = await message.ctx_api.users.get(user_ids=[user_id])
            if users:
                name = f"{users[0].first_name} {users[0].last_name}".strip()
                USER_NAME_CACHE[user_id] = name
                return name
    except Exception:
        pass
    return f"id{user_id}"


async def get_nick(message: Message, user_id: int, chat_id: int = None) -> str:
    if not chat_id:
        return ""
    chat_id = get_effective_chat_id(chat_id)
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?",
                (user_id, chat_id),
            ).fetchone()
            if row:
                return row[0]
    except Exception:
        pass
    return ""


async def get_mention(message: Message, user_id: int, chat_id: int = None) -> str:
    nick = await get_nick(message, user_id, chat_id)
    if nick:
        return f"[id{user_id}|{nick}]"
    name = await get_user_name(message, user_id)
    return f"[id{user_id}|{name}]"


async def get_display_name(message: Message, user_id: int, chat_id: int = None) -> str:
    nick = await get_nick(message, user_id, chat_id)
    if nick:
        return nick
    return await get_user_name(message, user_id)


# ============================================================
#  Разбор пользователя: @, ссылка, ID, короткое имя, ответ, пересылка
# ============================================================
async def get_id_from_arg(message: Message, arg: str) -> int:
    if not arg:
        return 0
    arg = str(arg).strip()

    m = _MENTION_RE.search(arg)
    if m:
        # [club123|...] — это сообщество, не пользователь
        return 0 if "[club" in arg.lower() else int(m.group(1))
    m = _STAR_ID_RE.match(arg)
    if m:
        return int(m.group(1))

    arg = arg.replace("https://", "").replace("http://", "")
    lower = arg.lower()
    for prefix in ("https://vk.com", "https://vk.com", "https://vk.com", "vk.me/"):
        if lower.startswith(prefix):
            arg = arg[len(prefix):]
            break
    arg = arg.split("?", 1)[0].split("#", 1)[0].strip("/")
    if arg.startswith("@"):
        arg = arg[1:]

    if arg.lower().startswith("id") and arg[2:].isdigit():
        return int(arg[2:])
    if arg.isdigit():
        return int(arg)

    # Короткое имя: https://vk.com или просто durov
    try:
        res = await message.ctx_api.utils.resolve_screen_name(screen_name=arg)
        if res and res.type == "user":
            return int(res.object_id)
        if res and res.type == "group":
            return 0
    except Exception:
        pass
    try:
        users = await message.ctx_api.users.get(user_ids=[arg])
        if users:
            return int(users[0].id)
    except Exception:
        pass
    return 0


def _fwd_target(message: Message) -> int:
    for fm in (getattr(message, "fwd_messages", None) or []):
        fid = getattr(fm, "from_id", 0) or 0
        if fid > 0:
            return int(fid)
    reply = getattr(message, "reply_message", None)
    if reply:
        for fm in (getattr(reply, "fwd_messages", None) or []):
            fid = getattr(fm, "from_id", 0) or 0
            if fid > 0:
                return int(fid)
    return 0


def resolve_reply_target(message: Message) -> int:
    reply = getattr(message, "reply_message", None)
    if reply and getattr(reply, "from_id", 0) and reply.from_id > 0:
        return int(reply.from_id)
    return _fwd_target(message)


async def resolve_target(message: Message, arg: str = None) -> int:
    """Аргумент приоритетнее ответа, затем ответ, затем пересылка."""
    if arg:
        uid = await get_id_from_arg(message, arg)
        if uid:
            return uid
    return resolve_reply_target(message)


async def split_target(message: Message, tokens):
    """
    Если первый токен — пользователь, берём его и сдвигаем аргументы.
    Иначе берём пользователя из ответа/пересылки.
    """
    tokens = list(tokens or [])
    target = 0
    rest = tokens
    if tokens:
        uid = await get_id_from_arg(message, tokens[0])
        if uid:
            target = uid
            rest = tokens[1:]
