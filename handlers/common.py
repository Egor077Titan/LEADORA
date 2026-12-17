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
                _cache_name(user_id, name)
                return name
        else:
            users = await message.ctx_api.users.get(user_ids=[user_id])
            if users:
                name = f"{users[0].first_name} {users[0].last_name}".strip()
                USER_NAME_CACHE[user_id] = name
                _cache_name(user_id, name)
                return name
    except Exception:
        pass
    return f"id{user_id}"


def _cache_name(user_id: int, name: str):
    """Кэшируем имя в БД, чтобы веб-панель показывала его без запроса к ВК."""
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO vk_names (user_id, name, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, "
                "updated_at=excluded.updated_at",
                (user_id, name, datetime.datetime.now().isoformat()),
            )
    except Exception:
        pass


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
    arg = str(arg).strip().rstrip(",;")

    m = _MENTION_RE.search(arg)
    if m:
        return 0 if "[club" in arg.lower() else int(m.group(1))
    m = _STAR_ID_RE.match(arg)
    if m:
        return int(m.group(1))

    low = arg.lower()
    for scheme in ("https://", "http://"):
        if low.startswith(scheme):
            arg = arg[len(scheme):]
            break
    lower = arg.lower()
    for prefix in (
        "m.vk.com/",
        "www.vk.com/",
        "vk.com/",
        "m.vk.ru/",
        "www.vk.ru/",
        "vk.ru/",
        "m.vk.me/",
        "vk.me/",
    ):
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
    if not target:
        target = resolve_reply_target(message)
    return target, rest


# ============================================================
#  Роли и группы
# ============================================================
async def has_role(message: Message, required_level: int, allow_watcher: bool = True) -> bool:
    if not message.from_id:
        return False

    owner = get_owner_id()
    if owner and message.from_id == owner:
        return True

    chat_id = get_effective_chat_id(message.chat_id)
    if chat_id:
        try:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT role FROM roles WHERE user_id=? AND chat_id=?",
                    (message.from_id, chat_id),
                ).fetchone()
                if row and row[0] >= required_level:
                    return True
        except Exception:
            pass

    if allow_watcher and required_level <= 1:
        try:
            with get_db() as conn:
                if has_registered_chats():
                    row = conn.execute(
                        "SELECT 1 FROM watchers w "
                        "JOIN factions f ON f.id = w.faction_id "
                        "WHERE w.user_id=? AND f.group_chat_id=? LIMIT 1",
                        (message.from_id, chat_id),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT 1 FROM watchers WHERE user_id=? LIMIT 1",
                        (message.from_id,),
                    ).fetchone()
                if row:
                    return True
        except Exception:
            pass

    if await is_chat_admin(message):
        return True
    return False


def get_group_faction_ids(group_chat_id):
    with get_db() as conn:
        if has_registered_chats():
            rows = conn.execute(
                "SELECT id FROM factions WHERE group_chat_id=?",
                (group_chat_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id FROM factions WHERE group_chat_id IS NULL"
            ).fetchall()
    return [r[0] for r in rows]


def resolve_faction(name_or_id: str, group_chat_id=None):
    if not name_or_id:
        return None
    name_or_id = str(name_or_id).strip()
    if has_registered_chats():
        group_cond = "f.group_chat_id=?"
        params = (group_chat_id,)
    else:
        group_cond = "f.group_chat_id IS NULL"
        params = ()
    with get_db() as conn:
        if name_or_id.isdigit():
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days, f.server_id, f.group_chat_id "
                "FROM factions f JOIN servers s ON s.id=f.server_id "
                f"WHERE f.id=? AND {group_cond}",
                (int(name_or_id), *params),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days, f.server_id, f.group_chat_id "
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
            "group_chat_id": row[5],
        }


def split_faction_prefix(tokens, group_chat_id):
    """Ищет самое длинное название фракции в начале токенов."""
    tokens = list(tokens or [])
    for i in range(len(tokens), 0, -1):
        faction = resolve_faction(" ".join(tokens[:i]), group_chat_id)
        if faction:
            return faction, i
    return None, 0


# ============================================================
#  Баны (глобальный фильтр)
# ============================================================
async def check_ban(user_id: int, chat_id: int) -> bool:
    chat_id = get_effective_chat_id(chat_id)
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT reason, end_time FROM bans WHERE user_id=? AND chat_id=?",
                (user_id, chat_id),
            ).fetchone()
            if not row:
                return False
            _reason, end_time = row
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


def check_mute(user_id: int, chat_id: int) -> bool:
    """Мут реализован через авто-кик: ВК больше не даёт ботам ограничивать чат."""
    chat_id = get_effective_chat_id(chat_id)
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT until FROM mutes WHERE user_id=? AND chat_id=?",
                (user_id, chat_id),
            ).fetchone()
            if not row:
                return False
            until = row[0]
            if until and datetime.datetime.now() > datetime.datetime.fromisoformat(until):
                conn.execute(
                    "DELETE FROM mutes WHERE user_id=? AND chat_id=?",
                    (user_id, chat_id),
                )
                return False
            return True
    except Exception:
        pass
    return False


# ============================================================
#  Базовые команды
# ============================================================
@bp.on.message(func=lambda m: command(m, "/start"))
async def start_handler(message: Message):
    await message.answer(
        "Привет! Я бот-менеджер фракций.\n"
        "Напиши /help — список команд.\n\n"
        "Первый запуск:\n"
        "1) /claim — закрепить владельца (создатель беседы)\n"
        "2) /conf_add [название] — сделать эту беседу главной\n"
        "3) в остальных беседах: /conf_link [название главной]\n"
        "4) /conf_setlink [ссылка] — привязать ссылку для инвайтов"
    )


@bp.on.message(func=lambda m: command(m, "/claim"))
async def claim_owner(message: Message):
    if get_owner_id():
        await message.answer("ℹ️ Владелец бота уже настроен.")
        return
    if not message.chat_id:
        await message.answer("Эту команду нужно выполнять в беседе.")
        return
    members = await _get_members(message)
    if not members:
        await message.answer(
            "❌ Не удалось получить список участников беседы.\n"
            "Выдайте боту права администратора в этой беседе "
            "или укажите OWNER_ID в переменных bothost."
        )
        return
    me = next(
        (
            m
            for m in members
            if getattr(m, "member_id", None) == message.from_id
        ),
        None,
    )
    if not me or not getattr(me, "is_owner", False):
        await message.answer(
            "❌ Закрепить владельца может только создатель этой беседы."
        )
        return
    set_setting("owner_id", message.from_id)
    name = await get_mention(message, message.from_id, message.chat_id)
    await message.answer(f"✅ Владелец бота закреплён: {name}")


@bp.on.message(func=lambda m: command(m, "/help"))
async def help_handler(message: Message):
    text = (
        "🛡️ МОДЕРАЦИЯ БЕСЕДЫ:\n"
        "/ban [@user|ответ|пересылка] [мин] [причина]\n"
        "/unban [@user|ответ]\n"
        "/banlist\n"
        "/kick [@user|ответ] [причина]\n"
        "/warn [причина] (ответ/пересылка)\n"
        "/unwarn (ответ/пересылка)\n"
        "/mute [@user|ответ] [мин] [причина]\n"
        "/unmute [@user|ответ]\n"
        "/del (ответ)\n"
        "/clear [кол-во]\n"
        "/info [@user|ответ]\n"
        "/setrole [@user|ответ] [0/1/2]\n"
        "/staff — стафф беседы\n"
        "/staffclear — снять роли со всех\n\n"
        "🏷️ НИКИ (1+):\n"
        "/snick [@user|ответ] [ник]\n"
        "/rnick [@user|ответ]\n"
        "/getnick [@user|ответ]\n"
        "/nlist\n\n"
        "🌍 ОБЩИЕ СЕРВЕРА (владелец, видны во всех беседах):\n"
        "/server_add [название]\n"
        "/server_list\n"
        "/server_rename [id|название] [новое название]\n"
        "/server_remove [id|название] confirm\n\n"
        "⭐ ФРАКЦИИ (владелец):\n"
        "/faction_add [сервер] [название] [макс_дней]\n"
        "/faction_list\n"
        "/faction_remove [id|название] confirm\n\n"
        "🅰️ ЛИДЕРЫ И ЗАМЫ (1+):\n"
        "/appoint [@user|ответ] [фракция] [leader|deputy] [тип]\n"
        "/dismiss [@user|ответ] [фракция] [причина]\n"
        "/dismissall [фракция] [причина]\n"
        "/leaders\n"
        "/zams\n"
        "/card [@user|ответ] — карточка (срок, дата снятия, дни до снятия)\n"
        "/inactive [@user|ответ] [да|нет]\n"
        "/rep [@user|ответ] [+N|-N]\n\n"
        "‼️ НАКАЗАНИЯ ЛИДЕРАМ (1+):\n"
        "/reprimand [@user|ответ] [причина]\n"
        "/notice [@user|ответ] [причина]\n"
        "/unreprimand [@user|ответ]\n"
        "/unnotice [@user|ответ]\n\n"
        "👁️ СЛЕДЯЩИЕ (2+):\n"
        "/watcher_add [@user|ответ] [фракция]\n"
        "/watcher_remove [@user|ответ] [фракция]\n"
        "/watchers\n\n"
        "📨 БЕСЕДЫ (владелец) И ИНВАЙТЫ (1+):\n"
        "/conf_add [название] — сделать эту беседу главной\n"
        "/conf_setlink [название] [ссылка] — задать ссылку для инвайта\n"
        "/conf_rename [новое название]\n"
        "/conf_remove [название]\n"
        "/conf_link [название главной] — привязать эту беседу\n"
        "/conf_unlink — отвязать эту беседу\n"
        "/conf_list — дерево бесед и статус ссылок\n"
        "/invite [@user|ответ|пересылка] [беседа|фракция|all] ...\n"
        "/invite [@user] all — во все беседы группы\n"
        "/invite [@user] — в текущую беседу\n\n"
        "ℹ️ ОБЩЕЕ:\n"
        "/claim — закрепить владельца бота (создатель беседы)\n"
        "/panel — ссылка и код для входа в веб-панель (в ЛС код приходит в чат)\n\n"
        "💡 Вместо @user можно указать: id123, 123, vk.com/id123, vk.ru/id123, "
        "vk.com/короткое_имя, ответ на сообщение или пересланное сообщение."
    )
    await send_long(message, text)
