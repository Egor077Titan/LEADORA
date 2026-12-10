import datetime
import re

from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db, get_setting

bp = Blueprint("common")

USER_NAME_CACHE = {}

# VK-упоминание: [id123|Имя], [club123|Название], *id123
_MENTION_RE = re.compile(r"\[(?:id|club)(\d+)\|")
_STAR_ID_RE = re.compile(r"^\*id(\d+)$", re.IGNORECASE)


# ============================================================
#  Базовые утилиты
# ============================================================
def command(message: Message, name: str) -> bool:
    """Точное совпадение первой команды. Не даёт /invite перехватить /inviteall."""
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


def get_group_id_for_chat(chat_id):
    if not chat_id:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM chat_groups WHERE main_chat_id=?", (chat_id,)
        ).fetchone()
        if row:
            return row[0]
        row = conn.execute(
            "SELECT group_id FROM chat_links WHERE chat_id=?", (chat_id,)
        ).fetchone()
        if row:
            return row[0]
    return None


def get_group(group_id):
    if not group_id:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM chat_groups WHERE id=?", (group_id,)
        ).fetchone()
    return dict(row) if row else None


def get_group_chat_ids(group_id):
    if not group_id:
        return []
    with get_db() as conn:
        row = conn.execute(
            "SELECT main_chat_id FROM chat_groups WHERE id=?", (group_id,)
        ).fetchone()
        ids = [row[0]] if row else []
        for link in conn.execute(
            "SELECT chat_id FROM chat_links WHERE group_id=?", (group_id,)
        ):
            if link[0] not in ids:
                ids.append(link[0])
    return ids


def get_group_faction_ids(group_id):
    with get_db() as conn:
        if group_id:
            rows = conn.execute(
                "SELECT id FROM factions WHERE group_id=?", (group_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id FROM factions WHERE group_id IS NULL"
            ).fetchall()
    return [r[0] for r in rows]


def has_any_group() -> bool:
    with get_db() as conn:
        return conn.execute("SELECT 1 FROM chat_groups LIMIT 1").fetchone() is not None


async def require_group(message: Message, silent: bool = False):
    """
    Возвращает (group_id, ok).
    Если главных групп ещё нет — режим совместимости (group_id=None, ok=True),
    чтобы бот работал до настройки /main.
    """
    if not message.chat_id:
        if not silent:
            await message.answer("⚠️ Эта команда работает только в беседе.")
        return None, False
    group_id = get_group_id_for_chat(message.chat_id)
    if group_id:
        return group_id, True
    if not has_any_group():
        return None, True
    if not silent:
        await message.answer(
            "⚠️ Эта беседа не привязана к главной группе.\n"
            "Создайте главную группу командой /main [название], "
            "затем в этой беседе выполните /link [название главной группы]."
        )
    return None, False


async def get_chat_title(message: Message) -> str:
    try:
        res = await message.ctx_api.messages.get_conversations_by_id(
            peer_ids=[message.peer_id]
        )
        if res.items:
            return res.items[0].chat_settings.title
    except Exception:
        pass
    return f"chat_{message.chat_id}"


async def is_chat_admin(message: Message, user_id: int = None) -> bool:
    user_id = user_id or message.from_id
    if not user_id or not message.peer_id:
        return False
    try:
        members = await message.ctx_api.messages.get_conversation_members(
            peer_id=message.peer_id
        )
        for m in members.items:
            if m.member_id == user_id and (m.is_admin or m.is_owner):
                return True
    except Exception:
        pass
    return False


async def is_chat_owner(message: Message, user_id: int = None) -> bool:
    user_id = user_id or message.from_id
    if not user_id or not message.peer_id:
        return False
    try:
        members = await message.ctx_api.messages.get_conversation_members(
            peer_id=message.peer_id
        )
        for m in members.items:
            if m.member_id == user_id and m.is_owner:
                return True
    except Exception:
        pass
    return False


async def can_manage_chat(message: Message, group_id=None) -> bool:
    if message.from_id and message.from_id == get_owner_id():
        return True
    group_id = group_id or get_group_id_for_chat(message.chat_id)
    if group_id:
        group = get_group(group_id)
        if group and group.get("created_by") == message.from_id:
            return True
    return await is_chat_admin(message)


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
#  Имена и упоминания
# ============================================================
async def get_user_name(message: Message, user_id: int) -> str:
    if user_id in USER_NAME_CACHE:
        return USER_NAME_CACHE[user_id]
    try:
        if user_id < 0:
            groups = await message.ctx_api.groups.get_by_id(group_ids=[abs(user_id)])
            if groups:
                name = groups[0].name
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
#  Разбор пользователя из аргумента / ответа / пересланного
# ============================================================
async def get_id_from_arg(message: Message, arg: str) -> int:
    if not arg:
        return 0
    arg = str(arg).strip()

    # [id123|Имя] / [club123|Имя] / *id123
    m = _MENTION_RE.search(arg)
    if m:
        return int(m.group(1))
    m = _STAR_ID_RE.match(arg)
    if m:
        return int(m.group(1))

    # Ссылки
    arg = arg.replace("https://", "").replace("http://", "")
    lower = arg.lower()
    for prefix in ("m.vk.com/", "www.vk.com/", "vk.com/", "vk.me/"):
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

    # Короткое имя / ссылка вида vk.com/durov
    try:
        res = await message.ctx_api.utils.resolve_screen_name(screen_name=arg)
        if res and res.type == "user":
            return int(res.object_id)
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
    """Первый пользователь из пересланных сообщений."""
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
    """Аргумент имеет приоритет, затем ответ, затем пересланное сообщение."""
    if arg:
        uid = await get_id_from_arg(message, arg)
        if uid:
            return uid
    return resolve_reply_target(message)


async def split_target(message: Message, tokens):
    """
    Пробует первый токен как пользователя. Если не получилось — ответ/пересылка.
    Возвращает (user_id, остальные_токены).
    """
    tokens = list(tokens or [])
    target = 0
    rest = tokens
    if tokens:
        uid = await get_id_from_arg(message, tokens[0])
        if uid:
            target = uid
            rest = tokens[1:]
    if not target:
        target = resolve_reply_target(message)
    return target, rest


# ============================================================
#  Роли и группы
# ============================================================
async def has_role(message: Message, required_level: int, allow_watcher: bool = True) -> bool:
    if not message.from_id:
        return False
    if message.from_id == get_owner_id() and get_owner_id():
        return True

    group_id = get_group_id_for_chat(message.chat_id)
    if group_id:
        group = get_group(group_id)
        if group and group.get("created_by") == message.from_id:
            return True

    if await is_chat_admin(message):
        return True

    chat_ids = get_group_chat_ids(group_id) if group_id else []
    if message.chat_id and message.chat_id not in chat_ids:
        chat_ids.append(message.chat_id)
    if chat_ids:
        placeholders = ",".join("?" * len(chat_ids))
        try:
            with get_db() as conn:
                row = conn.execute(
                    f"SELECT MAX(role) FROM roles WHERE user_id=? AND chat_id IN ({placeholders})",
                    (message.from_id, *chat_ids),
                ).fetchone()
                if row and row[0] is not None and row[0] >= required_level:
                    return True
        except Exception:
            pass

    if allow_watcher:
        faction_ids = get_group_faction_ids(group_id)
        if faction_ids:
            placeholders = ",".join("?" * len(faction_ids))
            try:
                with get_db() as conn:
                    row = conn.execute(
                        f"SELECT 1 FROM watchers WHERE user_id=? "
                        f"AND faction_id IN ({placeholders}) LIMIT 1",
                        (message.from_id, *faction_ids),
                    ).fetchone()
                    if row:
                        return True
            except Exception:
                pass
    return False


def resolve_faction(name_or_id: str, group_id=None):
    """Ищет фракцию строго внутри текущей главной группы."""
    if not name_or_id:
        return None
    name_or_id = str(name_or_id).strip()
    group_cond = "f.group_id=?" if group_id else "f.group_id IS NULL"
    params = (group_id,) if group_id else ()
    with get_db() as conn:
        if name_or_id.isdigit():
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days, f.server_id, f.group_id "
                "FROM factions f JOIN servers s ON s.id=f.server_id "
                f"WHERE f.id=? AND {group_cond}",
                (int(name_or_id), *params),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days, f.server_id, f.group_id "
                "FROM factions f JOIN servers s ON s.id=f.server_id "
                f"WHERE LOWER(f.name)=LOWER(?) AND {group_cond}",
                (name_or_id, *params),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "name": row[1],
            "server": row[2],
            "max_days": row[3],
            "server_id": row[4],
            "group_id": row[5],
        }


def split_faction_prefix(tokens, group_id):
    """
    Ищет самое длинное название фракции в начале токенов.
    Возвращает (faction, сколько_токенов_занято).
    """
    tokens = list(tokens or [])
    for i in range(len(tokens), 0, -1):
        faction = resolve_faction(" ".join(tokens[:i]), group_id)
        if faction:
            return faction, i
    return None, 0


# ============================================================
#  Баны (глобальный фильтр)
# ============================================================
async def check_ban(user_id: int, chat_id: int) -> bool:
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT reason, end_time FROM bans WHERE user_id=? AND chat_id=?",
                (user_id, chat_id),
            ).fetchone()
            if not row:
                return False
            reason, end_time = row
            if end_time and datetime.datetime.now() > datetime.datetime.fromisoformat(end_time):
                conn.execute(
                    "DELETE FROM bans WHERE user_id=? AND chat_id=?",
                    (user_id, chat_id),
                )
                return False
            return True
    except Exception:
        pass
    return False


# ============================================================
#  Команды
# ============================================================
@bp.on.message(func=lambda m: command(m, "/start"))
async def start_handler(message: Message):
    await message.answer(
        "Привет! Я бот-менеджер фракций.\n"
        "Напиши /help — список команд.\n\n"
        "Первый запуск:\n"
        "1) /claim — закрепить владельца (создатель беседы)\n"
        "2) /main [название] — сделать беседу главной группой\n"
        "3) в остальных беседах: /link [название главной группы]"
    )


@bp.on.message(func=lambda m: command(m, "/help"))
async def help_handler(message: Message):
    text = (
        "🛡️ МОДЕРАЦИЯ БЕСЕДЫ:\n"
        "/ban [@user|ответ] [мин] [причина]\n"
        "/unban [@user|ответ]\n"
        "/banlist\n"
        "/kick [@user|ответ] [причина]\n"
        "/warn [причина] (ответ/пересылка)\n"
        "/unwarn (ответ/пересылка)\n"
        "/mute [@user|ответ] [мин] [причина]\n"
        "/unmute (ответ/пересылка)\n"
        "/del (ответ)\n"
        "/clear [кол-во]\n"
        "/info [@user|ответ]\n"
        "/setrole [@user|ответ] [0/1/2]\n"
        "/staff — стафф беседы\n\n"
        "🏷️ НИКИ:\n"
        "/snick [@user|ответ] [ник]\n"
        "/rnick [@user|ответ] — снять ник\n"
        "/getnick [@user|ответ]\n"
        "/nlist — все ники беседы\n\n"
        "🌍 СЕРВЕРЫ:\n"
        "/server_add [название]\n"
        "/server_list\n"
        "/server_rename [id|название] [новое название]\n"
        "/server_del [id|название] confirm\n\n"
        "⭐ ФРАКЦИИ:\n"
        "/faction_add [сервер] [название] [макс_дней]\n"
        "/faction_list\n"
        "/faction_del [id|название] confirm\n\n"
        "🅰️ ЛИДЕРЫ И ЗАМЫ:\n"
        "/appoint [@user|ответ] [фракция] [leader|deputy] [тип]\n"
        "/dismiss [@user|ответ] [фракция] [причина]\n"
        "/dismissall [фракция] [причина]\n"
        "/leaders — все лидеры\n"
        "/zams — все замы\n"
        "/card [@user|ответ]\n"
        "/inactive [@user|ответ] [да|нет]\n"
        "/rep [@user|ответ] [+N|-N]\n\n"
        "‼️ НАКАЗАНИЯ ЛИДЕРАМ:\n"
        "/reprimand [@user|ответ] [причина]\n"
        "/notice [@user|ответ] [причина]\n"
        "/unreprimand [@user|ответ]\n"
        "/unnotice [@user|ответ]\n\n"
        "👁️ СЛЕДЯЩИЕ:\n"
        "/watcher_add [@user|ответ] [фракция]\n"
        "/watcher_remove [@user|ответ] [фракция]\n"
        "/watchers\n\n"
        "📨 БЕСЕДЫ И ИНВАЙТЫ:\n"
        "/conf_add [название] — зарегистрировать эту беседу\n"
        "/conf_list — беседы текущей группы\n"
        "/conf_del [название]\n"
        "/invite [@user|ответ|пересылка] [беседа1] [беседа2] ...\n"
        "/invite [@user] all — во все беседы группы\n\n"
        "🔗 ГЛАВНАЯ ГРУППА:\n"
        "/claim — закрепить владельца бота (создатель беседы)\n"
        "/main [название] — сделать эту беседу главной\n"
        "/link [название главной] — привязать эту беседу\n"
        "/unlink — отвязать эту беседу\n"
        "/groups — список главных групп\n"
        "/groupinfo — информация о текущей группе\n\n"
        "💡 Везде, где можно «@user», можно также указать:\n"
        "id123, 123, @id123, vk.com/id123, vk.com/короткое_имя, "
        "ответ на сообщение или пересланное сообщение."
    )
    await send_long(message, text)
