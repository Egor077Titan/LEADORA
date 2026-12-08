import datetime
from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db

bp = Blueprint("common")

USER_NAME_CACHE = {}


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
                name = f"{users[0].first_name} {users[0].last_name}"
                USER_NAME_CACHE[user_id] = name
                return name
    except Exception:
        pass
    return f"id{user_id}"


async def get_mention(message: Message, user_id: int, chat_id: int = None) -> str:
    if chat_id:
        try:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?",
                    (user_id, chat_id),
                ).fetchone()
                if row:
                    return f"[id{user_id}|{row[0]}]"
        except Exception:
            pass
    name = await get_user_name(message, user_id)
    return f"[id{user_id}|{name}]"


async def get_id_from_arg(message: Message, arg: str) -> int:
    arg = arg.replace("@", "").strip()
    if arg.startswith("https://vk.com/"):
        arg = arg.replace("https://vk.com/", "")
    if arg.startswith("vk.com/"):
        arg = arg.replace("vk.com/", "")
    if arg.startswith("id") and arg[2:].isdigit():
        return int(arg[2:])
    if arg.isdigit():
        return int(arg)
    try:
        res = await message.ctx_api.utils.resolve_screen_name(screen_name=arg)
        if res.type == "user":
            return res.object_id
    except Exception:
        pass
    return 0


async def has_role(message: Message, required_level: int) -> bool:
    if not message.from_id:
        return False
    if message.from_id == OWNER_ID:
        return True
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT role FROM roles WHERE user_id=? AND chat_id=?",
                (message.from_id, message.chat_id),
            ).fetchone()
            if row and row[0] >= required_level:
                return True
    except Exception:
        pass
    try:
        members = await message.ctx_api.messages.get_conversation_members(peer_id=message.peer_id)
        for m in members.items:
            if m.member_id == message.from_id and (m.is_admin or m.is_owner):
                return True
    except Exception:
        pass
    return False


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
                conn.execute("DELETE FROM bans WHERE user_id=? AND chat_id=?", (user_id, chat_id))
                return False
            return True
    except Exception:
        pass
    return False


def resolve_faction(name_or_id: str):
    with get_db() as conn:
        if name_or_id.isdigit():
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days "
                "FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.id=?",
                (int(name_or_id),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT f.id, f.name, s.name, f.max_days "
                "FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.name=?",
                (name_or_id,),
            ).fetchone()
        if not row:
            return None
        return {"id": row[0], "name": row[1], "server": row[2], "max_days": row[3]}


@bp.on.message(text="/start")
async def start_handler(message: Message):
    await message.answer("Привет! Я бот-менеджер фракций. Напиши /help, чтобы увидеть список команд.")


@bp.on.message(text="/help")
async def help_handler(message: Message):
    text = (
        "🛡️ **Модерация (команды на англ.):**\n"
        "/ban @user [мин] [причина] - Забанить\n"
        "/unban @user - Разбанить\n"
        "/banlist - Список забаненных\n"
        "/kick @user [причина] - Исключить\n"
        "/warn [причина] - Варн (в ответ)\n"
        "/unwarn - Снять варн (в ответ)\n"
        "/mute @user [мин] [причина] - Мут\n"
        "/unmute - Размутить (в ответ)\n"
        "/del - Удалить сообщение (в ответ)\n"
        "/clear [кол-во] - Очистить чат\n"
        "/info - Инфо о юзере (в ответ)\n\n"
        "🏷️ **Ники:** /snick, /rnick, /getnick, /nlist\n\n"
        "🌍 **Серверы и фракции:**\n"
        "/server add [имя] - Добавить сервер\n"
        "/faction add [id_сервера] [имя] [макс_дней] - Добавить фракцию\n"
        "/faction list - Список фракций\n\n"
        "🅰️ **Лидеры:**\n"
        "/appoint @user [фракция] [leader|deputy] [тип] - Назначить\n"
        "/dismiss @user [причина] - Снять\n"
        "/card [@user] - Карточка лидера\n"
        "/inactive @user [yes|no] - Неактив\n"
        "/rep @user [+N|-N] - Репутация\n\n"
        "‼️ **Наказания лидерам:**\n"
        "/reprimand @user [причина] - Выговор\n"
        "/notice @user [причина] - Предупреждение\n"
        "/unreprimand @user - Снять выговор\n"
        "/unnotice @user - Снять пред\n\n"
        "👁️ **Следящие:**\n"
        "/watcher add @user [фракция] - Добавить\n"
        "/watcher remove @user [фракция] - Удалить\n"
        "/watchers - Список следящих\n\n"
        "📨 **Беседы и инвайты:**\n"
        "/conf add [имя] - Запомнить эту беседу\n"
        "/conf list - Список бесед\n"
        "/invite @user [имя_беседы] - Пригласить юзера"
    )
    await message.answer(text)
