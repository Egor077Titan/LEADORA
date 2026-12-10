import datetime
from vkbottle.bot import Blueprint, Message, rules
from db import get_db
from handlers.common import get_mention, get_id_from_arg, get_user_name, has_role, check_ban, get_effective_chat_id

bp = Blueprint("moderation")

@bp.on.chat_message(rules.ChatActionRule("chat_invite_user"))
async def chat_invite_handler(message: Message):
    user_id = message.action.member_id
    if await check_ban(user_id, message.chat_id):
        try:
            await message.ctx_api.messages.remove_chat_user(chat_id=message.chat_id, member_id=user_id)
            await message.answer(f"Забаненный [id{user_id}|id{user_id}] был выкинут.")
        except Exception: pass

@bp.on.message(func=lambda m: m.text and m.text.startswith("/ban"))
async def ban_handler(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    args = parts[1:]
    
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден.\nНажмите «Ответить» на его сообщение и повторите команду.")
    if not message.reply_message: args = args[1:]
    
    duration, reason = 0, "Не указана"
    if args:
        if args[0].isdigit():
            duration = int(args[0])
            reason = " ".join(args[1:]) or reason
        else:
            reason = " ".join(args)

    eff_chat_id = get_effective_chat_id(message.chat_id)
    name = await get_mention(message, target_id, message.chat_id)
    end_time = None
    if duration > 0: end_time = (datetime.datetime.now() + datetime.timedelta(minutes=duration)).isoformat()
    
    with get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO bans (user_id, chat_id, reason, end_time) VALUES (?,?,?,?)", (target_id, eff_chat_id, reason, end_time))
    try:
        await message.ctx_api.messages.remove_chat_user(chat_id=message.chat_id, member_id=target_id)
        ban_type = f"на {duration} мин." if duration > 0 else "навсегда"
        await message.answer(f"⛔ {name} забанен {ban_type}.\n📝 {reason}")
    except Exception as e:
        await message.answer(f"Записал в бан, но не исключил: {e}")

@bp.on.message(func=lambda m: m.text and m.text.startswith("/unban"))
async def unban_handler(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    args = parts[1:]
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ на сообщение.")
    
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: conn.execute("DELETE FROM bans WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id))
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ {name} разбанен.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/banlist"))
async def banlist_handler(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав.")
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: rows = conn.execute("SELECT user_id, reason, end_time FROM bans WHERE chat_id=?", (eff_chat_id,)).fetchall()
    if not rows: return await message.answer("Нет забаненных.")
    text = "⛔ ЗАБАНЕННЫЕ:\n\n"
    for u_id, reason, end_time in rows:
        t = f" (до {datetime.datetime.fromisoformat(end_time).strftime('%H:%M %d.%m')})" if end_time else ""
        text += f"• [id{u_id}|id{u_id}] ({reason}){t}\n"
    await message.answer(text)

@bp.on.message(func=lambda m: m.text and m.text.startswith("/warn"))
async def warn_handler(message: Message):
    if not await has_role(message, 1) or not message.reply_message: return
    reason = message.text[5:].strip() or "Не указана"
    target_id = message.reply_message.from_id
    eff_chat_id = get_effective_chat_id(message.chat_id)
    name = await get_mention(message, target_id, message.chat_id)
    with get_db() as conn:
        row = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id)).fetchone()
        warns = (row[0] if row else 0) + 1
        if warns >= 3:
            conn.execute("DELETE FROM warns WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id))
            try:
                await message.ctx_api.messages.remove_chat_user(chat_id=message.chat_id, member_id=target_id)
                await message.answer(f"Участник {name} получил 3/3 ({reason}) и исключен.")
            except Exception: await message.answer(f"{name} получил 3/3, но не исключен.")
        else:
            conn.execute("INSERT OR REPLACE INTO warns VALUES (?,?,?)", (target_id, eff_chat_id, warns))
            await message.answer(f"⚠️ {name} получил предупреждение ({warns}/3).\n📝 {reason}")

@bp.on.message(func=lambda m: m.text and m.text.startswith("/unwarn"))
async def unwarn_handler(message: Message):
    if not await has_role(message, 1) or not message.reply_message: return
    target_id = message.reply_message.from_id
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        row = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id)).fetchone()
        if not row or row[0] == 0: return
        new = row[0] - 1
        if new == 0: conn.execute("DELETE FROM warns WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id))
        else: conn.execute("UPDATE warns SET count=? WHERE user_id=? AND chat_id=?", (new, target_id, eff_chat_id))
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ С {name} снято 1 предупреждение. Осталось: {new}/3")

@bp.on.message(func=lambda m: m.text and m.text.startswith("/mute"))
async def mute_handler(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    args = parts[1:]
    
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ на сообщение.")
    if not message.reply_message: args = args[1:]
    
    if not args or not args[0].isdigit(): return await message.answer("Использование: /mute [мин] [причина]")
    minutes = int(args[0])
    reason = " ".join(args[1:]) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.request("messages.changeConversationMemberRestrictions", {"peer_id": message.peer_id, "member_ids": str(target_id), "action": "ro", "for": minutes * 60})
        await message.answer(f"🤐 {name} замучен на {minutes} мин.\n📝 {reason}")
    except Exception as e: await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/unmute"))
async def unmute_handler(message: Message):
    if not await has_role(message, 1) or not message.reply_message: return
    target_id = message.reply_message.from_id
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.request("messages.changeConversationMemberRestrictions", {"peer_id": message.peer_id, "member_ids": str(target_id), "action": "rw"})
        await message.answer(f"🔊 {name} размучен.")
    except Exception as e: await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.startswith("/kick"))
async def kick_handler(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    args = parts[1:]
    
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ на сообщение.")
    if not message.reply_message: args = args[1:]
    
    reason = " ".join(args) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.messages.remove_chat_user(chat_id=message.chat_id, member_id=target_id)
        await message.answer(f"Участник {name} исключен.\n📝 {reason}")
    except Exception as e: await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/del")
async def del_handler(message: Message):
    if not await has_role(message, 1) or not message.reply_message: return
    try: await message.reply_message.delete()
    except Exception: pass

@bp.on.message(func=lambda m: m.text and m.text.startswith("/clear"))
async def clear_handler(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit(): return await message.answer("Использование: /clear [кол-во]")
    count = min(int(parts[1]), 100)
    try:
        history = await message.ctx_api.messages.get_history(peer_id=message.peer_id, count=count)
        cmids = [m.conversation_message_id for m in history.items if m.conversation_message_id != message.conversation_message_id]
        if cmids: await message.ctx_api.messages.delete(peer_id=message.peer_id, cmids=cmids, delete_for_all=True)
    except Exception as e: await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/info")
async def info_handler(message: Message):
    if not await has_role(message, 1, allow_watcher=False) or not message.reply_message: return
    target_id = message.reply_message.from_id
    eff_chat_id = get_effective_chat_id(message.chat_id)
    name = await get_mention(message, target_id, message.chat_id)
    from config import OWNER_ID
    with get_db() as conn:
        rw = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id)).fetchone()
        rr = conn.execute("SELECT role FROM roles WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id)).fetchone()
        rb = conn.execute("SELECT reason FROM bans WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id)).fetchone()
    warns, role, ban = (rw[0] if rw else 0), (rr[0] if rr else 0), (rb[0] if rb else "Нет")
    role_name = "Владелец" if target_id == OWNER_ID else {2: "Старший", 1: "Младший"}.get(role, "Участник")
    await message.answer(f"👤 {name}\n🆔 {target_id}\n👑 {role_name}\n⚠️ Варны: {warns}/3\n⛔ Бан: {ban}")

@bp.on.message(func=lambda m: m.text and m.text.startswith("/snick"))
async def snick_handler(message: Message):
    if not await has_role(message, 2) or not message.reply_message: return
    nick = message.text[6:].strip()
    if not nick: return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: conn.execute("INSERT OR REPLACE INTO nicks VALUES (?,?,?)", (message.reply_message.from_id, eff_chat_id, nick))
    await message.answer(f"✅ Ник изменен на: [id{message.reply_message.from_id}|{nick}]")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/rnick")
async def rnick_handler(message: Message):
    if not await has_role(message, 2) or not message.reply_message: return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: conn.execute("DELETE FROM nicks WHERE user_id=? AND chat_id=?", (message.reply_message.from_id, eff_chat_id))
    real = await get_user_name(message, message.reply_message.from_id)
    await message.answer(f"✅ Ник удален. Теперь снова [id{message.reply_message.from_id}|{real}].")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/getnick")
async def getnick_handler(message: Message):
    if not message.reply_message: return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: row = conn.execute("SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?", (message.reply_message.from_id, eff_chat_id)).fetchone()
    if row: await message.answer(f"Ник: [id{message.reply_message.from_id}|{row[0]}]")
    else: await message.answer("У пользователя нет ника.")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/nlist")
async def nlist_handler(message: Message):
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: rows = conn.execute("SELECT user_id, nickname FROM nicks WHERE chat_id=?", (eff_chat_id,)).fetchall()
    if not rows: return await message.answer("Ников нет.")
    await message.answer("🏷️ НИКИ:\n\n" + "\n".join(f"• [id{u}|{n}]" for u, n in rows))

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/setrole"))
async def setrole_handler(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    args = parts[1:]
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    level = int(args[-1]) if args and args[-1].isdigit() else -1
    
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ на сообщение.")
    if level not in (0, 1, 2): return await message.answer("Укажите уровень: 0, 1 или 2.")
    
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        if level == 0: conn.execute("DELETE FROM roles WHERE user_id=? AND chat_id=?", (target_id, eff_chat_id))
        else: conn.execute("INSERT OR REPLACE INTO roles (user_id, chat_id, role) VALUES (?,?,?)", (target_id, eff_chat_id, level))
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ {name} получил уровень {level}." if level > 0 else f"✅ С {name} сняты права.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/staff"))
async def staff_handler(message: Message):
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn: rows = conn.execute("SELECT user_id, role FROM roles WHERE chat_id=? AND role > 0 ORDER BY role DESC", (eff_chat_id,)).fetchall()
    from config import OWNER_ID
    text = "👑 СТАФФ:\n\n"
    if OWNER_ID: text += f"👑 Владелец: {await get_mention(message, OWNER_ID, message.chat_id)}\n\n"
    if not rows: text += "Модераторов нет."
    else:
        seniors = [f"• {await get_mention(message, u, message.chat_id)}" for u, r in rows if r == 2]
        juniors = [f"• {await get_mention(message, u, message.chat_id)}" for u, r in rows if r == 1]
        if seniors: text += "🔹 СТАРШИЕ:\n" + "\n".join(seniors) + "\n\n"
        if juniors: text += "🔸 МЛАДШИЕ:\n" + "\n".join(juniors) + "\n\n"
    await message.answer(text)
