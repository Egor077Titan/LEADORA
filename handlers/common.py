import datetime
import re
from vkbottle.bot import Blueprint, Message
from config import OWNER_ID
from db import get_db

bp = Blueprint("common")
USER_NAME_CACHE = {}

def get_effective_chat_id(chat_id: int) -> int:
    if not chat_id: return chat_id
    try:
        with get_db() as conn:
            row = conn.execute("SELECT main_chat_id FROM chat_links WHERE linked_chat_id=?", (chat_id,)).fetchone()
            if row: return row[0]
    except Exception:
        pass
    return chat_id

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
    eff_chat_id = get_effective_chat_id(chat_id) if chat_id else None
    if eff_chat_id:
        try:
            with get_db() as conn:
                row = conn.execute("SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?", (user_id, eff_chat_id)).fetchone()
                if row: return f"[id{user_id}|{row[0]}]"
        except Exception:
            pass
    name = await get_user_name(message, user_id)
    return f"[id{user_id}|{name}]"

# ЖЕЛЕЗОБЕТОННЫЙ ПОИСК ПОЛЬЗОВАТЕЛЯ
async def get_id_from_arg(message: Message, arg: str) -> int:
    # 1. Формат ВК: [id12345|Имя]
    match = re.search(r'\[id(\d+)\|', arg)
    if match: return int(match.group(1))
    
    arg = arg.replace("@", "").strip()
    
    # 2. Просто цифры или id12345
    if arg.startswith("id") and arg[2:].isdigit(): return int(arg[2:])
    if arg.isdigit(): return int(arg)
    
    # 3. Ссылки vk.com/id12345
    if "vk.com/id" in arg:
        parts = arg.split("id")
        if parts[-1].isdigit(): return int(parts[-1])
    if "vk.com/" in arg:
        arg = arg.split("vk.com/")[-1].split("?")[0].strip("/")
        
    # 4. Короткое имя (если всё остальное не сработало)
    try:
        res = await message.ctx_api.utils.resolve_screen_name(screen_name=arg)
        if res and res.type == "user": return res.object_id
        elif res and res.type == "group": return -res.object_id
    except Exception:
        pass
        
    return 0

async def has_role(message: Message, required_level: int, allow_watcher: bool = True) -> bool:
    if not message.from_id: return False
    if message.from_id == OWNER_ID: return True

    eff_chat_id = get_effective_chat_id(message.chat_id)

    if allow_watcher:
        try:
            with get_db() as conn:
                w = conn.execute("SELECT 1 FROM watchers WHERE user_id=?", (message.from_id,)).fetchone()
                if w: return True
        except Exception: pass

    try:
        with get_db() as conn:
            row = conn.execute("SELECT role FROM roles WHERE user_id=? AND chat_id=?", (message.from_id, eff_chat_id)).fetchone()
            if row and row[0] >= required_level: return True
    except Exception: pass

    try:
        members = await message.ctx_api.messages.get_conversation_members(peer_id=message.peer_id)
        for m in members.items:
            if m.member_id == message.from_id and (m.is_admin or m.is_owner): return True
    except Exception: pass
    return False

async def check_ban(user_id: int, chat_id: int) -> bool:
    eff_chat_id = get_effective_chat_id(chat_id)
    try:
        with get_db() as conn:
            row = conn.execute("SELECT reason, end_time FROM bans WHERE user_id=? AND chat_id=?", (user_id, eff_chat_id)).fetchone()
            if not row: return False
            reason, end_time = row
            if end_time and datetime.datetime.now() > datetime.datetime.fromisoformat(end_time):
                conn.execute("DELETE FROM bans WHERE user_id=? AND chat_id=?", (user_id, eff_chat_id))
                return False
            return True
    except Exception: pass
    return False

def resolve_faction(name_or_id: str):
    with get_db() as conn:
        if name_or_id.isdigit():
            row = conn.execute("SELECT f.id, f.name, s.name, f.max_days FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.id=?", (int(name_or_id),)).fetchone()
        else:
            row = conn.execute("SELECT f.id, f.name, s.name, f.max_days FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.name=?", (name_or_id,)).fetchone()
        if not row: return None
        return {"id": row[0], "name": row[1], "server": row[2], "max_days": row[3]}

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/start"))
async def start_handler(message: Message):
    await message.answer("Привет! Я бот-менеджер фракций. Напиши /help, чтобы увидеть список команд.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/help"))
async def help_handler(message: Message):
    text = (
        "🛡️ МОДЕРАЦИЯ:\n"
        "/ban @user [мин] [причина] - Забанить\n"
        "/unban @user - Разбанить\n"
        "/banlist - Список забаненных\n"
        "/kick @user [причина] - Исключить\n"
        "/warn [причина] - Выдать варн (в ответ)\n"
        "/unwarn - Снять варн (в ответ)\n"
        "/mute @user [мин] [причина] - Замутить\n"
        "/unmute - Размутить (в ответ)\n"
        "/del - Удалить сообщение (в ответ)\n"
        "/clear [кол-во] - Очистить чат\n"
        "/info - Инфо о юзере (в ответ)\n"
        "/setrole @user [0/1/2] - Выдать права (в ответ)\n"
        "/staff - Список стаффа\n\n"
        "🏷️ НИКИ:\n"
        "/snick [ник] - Установить ник (в ответ)\n"
        "/rnick - Снять ник (в ответ)\n"
        "/getnick - Узнать ник (в ответ)\n"
        "/nlist - Список ников в беседе\n\n"
        "🌍 СЕРВЕРА И ФРАКЦИИ:\n"
        "/server_add [имя] - Добавить сервер\n"
        "/server_remove [id] - Удалить сервер\n"
        "/server_rename [id] [имя] - Переименовать сервер\n"
        "/faction_add [id_сервера] [имя] [макс_дней] - Добавить фракцию\n"
        "/faction_list - Список всех фракций\n"
        "/leaders - Список всех лидеров\n"
        "/zams - Список всех замов\n\n"
        "🅰️ УПРАВЛЕНИЕ ЛИДЕРАМИ:\n"
        "/appoint @user [фракция] [лидер|зам] [тип] - Назначить\n"
        "/dismiss @user [причина] - Снять (по @user, ссылке или в ответ)\n"
        "/card [@user] - Карточка лидера\n"
        "/inactive @user [да|нет] - Статус неактива\n"
        "/rep @user [+N|-N] - Изменить репутацию\n\n"
        "‼️ НАКАЗАНИЯ ЛИДЕРАМ:\n"
        "/reprimand @user [причина] - Выговор\n"
        "/notice @user [причина] - Предупреждение\n"
        "/unreprimand @user - Снять выговор\n"
        "/unnotice @user - Снять пред\n\n"
        "👁️ СЛЕДЯЩИЕ:\n"
        "/watcher_add @user [фракция] - Добавить следящего\n"
        "/watcher_remove @user [фракция] - Снять следящего\n"
        "/watchers - Список всех следящих\n\n"
        "📨 БЕСЕДЫ И ИНВАЙТЫ (для админов):\n"
        "/conf_add [имя] - Запомнить эту беседу\n"
        "/conf_link [Главная_беседа] - Привязать к главной\n"
        "/conf_list - Список всех бесед\n"
        "/invite @user [беседа1] [беседа2] - Пригласить в беседы"
    )
    await message.answer(text)
