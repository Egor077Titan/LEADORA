import datetime
from vkbottle.bot import Blueprint, Message, rules

from db import get_db
from handlers.common import get_mention, get_id_from_arg, has_role, check_ban

bp = Blueprint("moderation")


# --- Авто-бан при входе в чат ---
@bp.on.chat_message(rules.ChatActionRule("chat_invite_user"))
async def chat_invite_handler(message: Message):
    user_id = message.action.member_id
    chat_id = message.chat_id
    if await check_ban(user_id, chat_id):
        try:
            await message.ctx_api.messages.remove_chat_user(chat_id=chat_id, member_id=user_id)
            await message.answer(f"Забаненный [id{user_id}|id{user_id}] выкинут.")
        except Exception:
            pass


@bp.on.message(func=lambda m: m.text and m.text.startswith("/ban"))
async def ban_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав (нужен уровень 2+).")
        return
    parts = message.text.split()
    args = parts[1:]
    if message.reply_message:
        target_id = message.reply_message.from_id
    else:
        if not args:
            await message.answer("Ответьте на сообщение или укажите @username.")
            return
        target_id = await get_id_from_arg(message, args[0])
        args = args[1:]
        if not target_id:
            await message.answer("Пользователь не найден.")
            return

    duration, reason = 0, "Не указана"
    if args:
        if args[0].isdigit():
            duration = int(args[0])
            reason = " ".join(args[1:]) or reason
        else:
            reason = " ".join(args)

    chat_id = message.chat_id
    name = await get_mention(message, target_id, chat_id)
    end_time = None
    if duration > 0:
        end_time = (datetime.datetime.now() + datetime.timedelta(minutes=duration)).isoformat()

    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO bans (user_id, chat_id, reason, end_time) VALUES (?,?,?,?)",
            (target_id, chat_id, reason, end_time),
        )
    try:
        await message.ctx_api.messages.remove_chat_user(chat_id=chat_id, member_id=target_id)
        ban_type = f"на {duration} мин." if duration > 0 else "навсегда"
        await message.answer(f"⛔ {name} забанен {ban_type}.\n📝 {reason}")
    except Exception as e:
        await message.answer(f"В бан записал, но исключить не смог: {e}")


@bp.on.message(func=lambda m: m.text and m.text.startswith("/unban"))
async def unban_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    if message.reply_message:
        target_id = message.reply_message.from_id
    else:
        if len(parts) < 2:
            await message.answer("Ответьте или укажите @user.")
            return
        target_id = await get_id_from_arg(message, parts[1])
        if not target_id:
            await message.answer("Не найден.")
            return
    with get_db() as conn:
        conn.execute("DELETE FROM bans WHERE user_id=? AND chat_id=?",
                     (target_id, message.chat_id))
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ {name} разбанен.")


@bp.on.message(text="/banlist")
async def banlist_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id, reason, end_time FROM bans WHERE chat_id=?",
            (message.chat_id,),
        ).fetchall()
    if not rows:
        await message.answer("Забаненных нет.")
        return
    text = "⛔ Забаненные:\n\n"
    for u_id, reason, end_time in rows:
        t = ""
        if end_time:
            dt = datetime.datetime.fromisoformat(end_time)
            t = f" (до {dt.strftime('%H:%M %d.%m')})"
        text += f"• [id{u_id}|id{u_id}] — {reason}{t}\n"
    await message.answer(text)


@bp.on.message(func=lambda m: m.text and m.text.startswith("/warn"))
async def warn_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    reason = message.text[5:].strip() or "Не указана"
    target_id = message.reply_message.from_id
    chat_id = message.chat_id
    name = await get_mention(message, target_id, chat_id)
    with get_db() as conn:
        row = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?",
                           (target_id, chat_id)).fetchone()
        warns = (row[0] if row else 0) + 1
        if warns >= 3:
            conn.execute("DELETE FROM warns WHERE user_id=? AND chat_id=?", (target_id, chat_id))
            try:
                await message.ctx_api.messages.remove_chat_user(chat_id=chat_id, member_id=target_id)
                await message.answer(f"{name} — 3/3 ({reason}), исключён.")
            except Exception:
                await message.answer(f"{name} — 3/3, но исключить не смог.")
        else:
            conn.execute("INSERT OR REPLACE INTO warns VALUES (?,?,?)",
                         (target_id, chat_id, warns))
            await message.answer(f"⚠️ {name} — {warns}/3\n📝 {reason}")


@bp.on.message(func=lambda m: m.text and m.text.startswith("/unwarn"))
async def unwarn_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    target_id = message.reply_message.from_id
    chat_id = message.chat_id
    with get_db() as conn:
        row = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?",
                           (target_id, chat_id)).fetchone()
        if not row or row[0] == 0:
            await message.answer("Нет предупреждений.")
            return
        new = row[0] - 1
        if new == 0:
            conn.execute("DELETE FROM warns WHERE user_id=? AND chat_id=?", (target_id, chat_id))
        else:
            conn.execute("UPDATE warns SET count=? WHERE user_id=? AND chat_id=?",
                         (new, target_id, chat_id))
    name = await get_mention(message, target_id, chat_id)
    await message.answer(f"✅ {name}: -1 предупреждение. Осталось {new}/3")


@bp.on.message(func=lambda m: m.text and m.text.startswith("/mute"))
async def mute_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    args = parts[1:]
    if message.reply_message:
        target_id = message.reply_message.from_id
    else:
        if not args:
            await message.answer("Ответьте или укажите @user.")
            return
        target_id = await get_id_from_arg(message, args[0])
        args = args[1:]
        if not target_id:
            await message.answer("Не найден.")
            return
    if not args or not args[0].isdigit():
        await message.answer("Использование: /mute [минуты] [причина]")
        return
    minutes = int(args[0])
    reason = " ".join(args[1:]) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.request(
            "messages.changeConversationMemberRestrictions",
            {"peer_id": message.peer_id, "member_ids": str(target_id),
             "action": "ro", "for": minutes * 60},
        )
        await message.answer(f"🤐 {name} замучен на {minutes} мин. ({reason})")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


@bp.on.message(text="/unmute")
async def unmute_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    target_id = message.reply_message.from_id
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.request(
            "messages.changeConversationMemberRestrictions",
            {"peer_id": message.peer_id, "member_ids": str(target_id), "action": "rw"},
        )
        await message.answer(f"🔊 {name} размучен.")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


@bp.on.message(func=lambda m: m.text and m.text.startswith("/kick"))
async def kick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    args = parts[1:]
    if message.reply_message:
        target_id = message.reply_message.from_id
    else:
        if not args:
            await message.answer("Ответьте или укажите @user.")
            return
        target_id = await get_id_from_arg(message, args[0])
        args = args[1:]
        if not target_id:
            await message.answer("Не найден.")
            return
    reason = " ".join(args) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.messages.remove_chat_user(chat_id=message.chat_id, member_id=target_id)
        await message.answer(f"{name} исключён. 📝 {reason}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


@bp.on.message(text="/del")
async def del_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    try:
        await message.reply_message.delete()
    except Exception:
        try:
            await message.ctx_api.messages.delete(
                peer_id=message.peer_id,
                cmids=[message.reply_message.conversation_message_id],
                delete_for_all=True,
            )
        except Exception as e:
            await message.answer(f"Ошибка: {e}")


@bp.on.message(func=lambda m: m.text and m.text.startswith("/clear"))
async def clear_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Использование: /clear N")
        return
    count = min(int(parts[1]), 100)
    try:
        history = await message.ctx_api.messages.get_history(peer_id=message.peer_id, count=count)
        cmids = [m.conversation_message_id for m in history.items
                 if m.conversation_message_id != message.conversation_message_id]
        if cmids:
            await message.ctx_api.messages.delete(
                peer_id=message.peer_id, cmids=cmids, delete_for_all=True,
            )
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


@bp.on.message(text="/info")
async def info_handler(message: Message):
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    target_id = message.reply_message.from_id
    chat_id = message.chat_id
    name = await get_mention(message, target_id, chat_id)
    with get_db() as conn:
        rw = conn.execute("SELECT count FROM warns WHERE user_id=? AND chat_id=?",
                          (target_id, chat_id)).fetchone()
        rr = conn.execute("SELECT role FROM roles WHERE user_id=? AND chat_id=?",
                          (target_id, chat_id)).fetchone()
        rb = conn.execute("SELECT reason FROM bans WHERE user_id=? AND chat_id=?",
                          (target_id, chat_id)).fetchone()
    warns = rw[0] if rw else 0
    role = rr[0] if rr else 0
    ban = rb[0] if rb else "Нет"
    role_name = "Владелец" if target_id == 0 else {2: "Старший", 1: "Младший"}.get(role, "Участник")
    await message.answer(
        f"👤 {name}\n🆔 {target_id}\n👑 {role_name}\n⚠️ Варны: {warns}/3\n⛔ Бан: {ban}"
    )


# --- Ники ---

@bp.on.message(func=lambda m: m.text and m.text.startswith("/snick"))
async def snick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    nick = message.text[6:].strip()
    if not nick:
        await message.answer("Напишите ник.")
        return
    target_id = message.reply_message.from_id
    with get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO nicks VALUES (?,?,?)",
                     (target_id, message.chat_id, nick))
    await message.answer(f"Ник установлен: [id{target_id}|{nick}]")


@bp.on.message(text="/rnick")
async def rnick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    target_id = message.reply_message.from_id
    with get_db() as conn:
        conn.execute("DELETE FROM nicks WHERE user_id=? AND chat_id=?",
                     (target_id, message.chat_id))
    from handlers.common import get_user_name
    real = await get_user_name(message, target_id)
    await message.answer(f"Ник снят. Теперь [id{target_id}|{real}].")


@bp.on.message(text="/getnick")
async def getnick_handler(message: Message):
    if not message.reply_message:
        await message.answer("Ответьте на сообщение.")
        return
    target_id = message.reply_message.from_id
    with get_db() as conn:
        row = conn.execute("SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?",
                           (target_id, message.chat_id)).fetchone()
    if row:
        await message.answer(f"Ник: [id{target_id}|{row[0]}]")
    else:
        await message.answer("Ника нет.")


@bp.on.message(text="/nlist")
async def nlist_handler(message: Message):
    with get_db() as conn:
        rows = conn.execute("SELECT user_id, nickname FROM nicks WHERE chat_id=?",
                            (message.chat_id,)).fetchall()
    if not rows:
        await message.answer("Ников нет.")
        return
    text = "🏷️ Ники:\n\n" + "\n".join(f"• [id{u}|{n}]" for u, n in rows)
    await message.answer(text)
