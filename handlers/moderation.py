import datetime

from vkbottle.bot import Blueprint, Message, rules

from db import get_db
from handlers.common import (
    check_ban,
    check_mute,
    command,
    get_effective_chat_id,
    get_id_from_arg,
    get_mention,
    get_owner_id,
    get_user_name,
    has_role,
    resolve_reply_target,
    send_long,
)

bp = Blueprint("moderation")


@bp.on.chat_message(rules.ChatActionRule("chat_invite_user"))
async def chat_invite_handler(message: Message):
    user_id = message.action.member_id
    chat_id = message.chat_id
    banned = await check_ban(user_id, chat_id)
    muted = check_mute(user_id, chat_id)
    if banned or muted:
        try:
            await message.ctx_api.messages.remove_chat_user(
                chat_id=chat_id, member_id=user_id
            )
            reason = "забанен" if banned else "замучен"
            await message.answer(
                f"Пользователь [id{user_id}|id{user_id}] {reason} "
                "и был выкинут."
            )
        except Exception:
            pass


@bp.on.message(func=lambda m: command(m, "/ban"))
async def ban_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return
    parts = message.text.split()
    args = parts[1:]
    target_id = 0
    if message.reply_message and message.reply_message.from_id > 0:
        target_id = message.reply_message.from_id
    elif args:
        target_id = await get_id_from_arg(message, args[0])
        if target_id:
            args = args[1:]
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer("Ответьте на сообщение, укажите @user, ссылку или ID.")
        return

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
    if duration > 0:
        end_time = (
            datetime.datetime.now() + datetime.timedelta(minutes=duration)
        ).isoformat()

    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO bans (user_id, chat_id, reason, end_time) "
            "VALUES (?,?,?,?)",
            (target_id, eff_chat_id, reason, end_time),
        )
    try:
        await message.ctx_api.messages.remove_chat_user(
            chat_id=message.chat_id, member_id=target_id
        )
        ban_type = f"на {duration} мин." if duration > 0 else "навсегда"
        await message.answer(f"⛔ {name} забанен {ban_type}.\n📝 Причина: {reason}")
    except Exception as e:
        await message.answer(
            f"Записал в бан, но не смог исключить (нет прав ВК). Ошибка: {e}"
        )


@bp.on.message(func=lambda m: command(m, "/unban"))
async def unban_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return
    parts = message.text.split()
    target_id = resolve_reply_target(message)
    if not target_id and len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        conn.execute(
            "DELETE FROM bans WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        )
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ {name} разбанен. Теперь он может зайти в беседу.")


@bp.on.message(func=lambda m: command(m, "/banlist"))
async def banlist_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id, reason, end_time FROM bans WHERE chat_id=?",
            (eff_chat_id,),
        ).fetchall()
    if not rows:
        await message.answer("В этой беседе нет забаненных.")
        return
    text = "⛔ ЗАБАНЕННЫЕ В ЭТОЙ БЕСЕДЕ:\n\n"
    for u_id, reason, end_time in rows:
        t = ""
        if end_time:
            dt = datetime.datetime.fromisoformat(end_time)
            t = f" (до {dt.strftime('%H:%M %d.%m')})"
        mention = await get_mention(message, u_id, message.chat_id)
        text += f"• {mention} (Причина: {reason}){t}\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/warn"))
async def warn_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    args = message.text.split()[1:]
    target_id = 0
    if args:
        uid = await get_id_from_arg(message, args[0])
        if uid:
            target_id = uid
            args = args[1:]
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer(
            "Ответьте на сообщение нарушителя, перешлите его "
            "или укажите @user/ссылку/ID."
        )
        return
    reason = " ".join(args).strip() or "Не указана"
    eff_chat_id = get_effective_chat_id(message.chat_id)
    name = await get_mention(message, target_id, message.chat_id)
    with get_db() as conn:
        row = conn.execute(
            "SELECT count FROM warns WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
        warns = (row[0] if row else 0) + 1
        if warns >= 3:
            conn.execute(
                "DELETE FROM warns WHERE user_id=? AND chat_id=?",
                (target_id, eff_chat_id),
            )
            try:
                await message.ctx_api.messages.remove_chat_user(
                    chat_id=message.chat_id, member_id=target_id
                )
                await message.answer(
                    f"Участник {name} получил 3/3 (Причина: {reason}) и исключён."
                )
            except Exception:
                await message.answer(
                    f"{name} получил 3/3 (Причина: {reason}), но я не смог исключить."
                )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO warns VALUES (?,?,?)",
                (target_id, eff_chat_id, warns),
            )
            await message.answer(
                f"⚠️ {name} получил предупреждение ({warns}/3).\n"
                f"📝 Причина: {reason}"
            )


@bp.on.message(func=lambda m: command(m, "/unwarn"))
async def unwarn_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    target_id = 0
    if len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer(
            "Ответьте на сообщение или укажите @user/ссылку/ID."
        )
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        row = conn.execute(
            "SELECT count FROM warns WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
        if not row or row[0] == 0:
            await message.answer("У пользователя нет предупреждений.")
            return
        new = row[0] - 1
        if new == 0:
            conn.execute(
                "DELETE FROM warns WHERE user_id=? AND chat_id=?",
                (target_id, eff_chat_id),
            )
        else:
            conn.execute(
                "UPDATE warns SET count=? WHERE user_id=? AND chat_id=?",
                (new, target_id, eff_chat_id),
            )
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(
        f"✅ С пользователя {name} снято 1 предупреждение. Осталось: {new}/3"
    )


@bp.on.message(func=lambda m: command(m, "/mute"))
async def mute_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    args = parts[1:]
    target_id = 0
    if message.reply_message and message.reply_message.from_id > 0:
        target_id = message.reply_message.from_id
    elif args:
        target_id = await get_id_from_arg(message, args[0])
        if target_id:
            args = args[1:]
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    if not args or not args[0].isdigit():
        await message.answer("Использование: /mute [@user|ответ] [минуты] [причина]")
        return
    minutes = int(args[0])
    reason = " ".join(args[1:]) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    eff_chat_id = get_effective_chat_id(message.chat_id)

    end_time = None
    if minutes > 0:
        end_time = (
            datetime.datetime.now() + datetime.timedelta(minutes=minutes)
        ).isoformat()

    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO mutes (user_id, chat_id, until, reason) "
            "VALUES (?,?,?,?)",
            (target_id, eff_chat_id, end_time, reason),
        )

    try:
        await message.ctx_api.messages.remove_chat_user(
            chat_id=message.chat_id, member_id=target_id
        )
    except Exception:
        await message.answer(
            "⚠️ Записал мут, но исключить не смог (бот не админ беседы). "
            "Мут начнёт действовать, когда бот получит права."
        )
        return

    if minutes > 0:
        await message.answer(
            f"🤐 {name} замучен на {minutes} мин. (авто-кик при повторном входе).\n"
            f"📝 Причина: {reason}"
        )
    else:
        await message.answer(
            f"🤐 {name} замучен бессрочно (авто-кик при повторном входе).\n"
            f"📝 Причина: {reason}"
        )


@bp.on.message(func=lambda m: command(m, "/unmute"))
async def unmute_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    target_id = resolve_reply_target(message)
    if not target_id and len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    name = await get_mention(message, target_id, message.chat_id)
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        conn.execute(
            "DELETE FROM mutes WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        )
    await message.answer(f"🔊 {name} размучен.")


@bp.on.message(func=lambda m: command(m, "/kick"))
async def kick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    args = parts[1:]
    target_id = 0
    if message.reply_message and message.reply_message.from_id > 0:
        target_id = message.reply_message.from_id
    elif args:
        target_id = await get_id_from_arg(message, args[0])
        if target_id:
            args = args[1:]
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    reason = " ".join(args) or "Не указана"
    name = await get_mention(message, target_id, message.chat_id)
    try:
        await message.ctx_api.messages.remove_chat_user(
            chat_id=message.chat_id, member_id=target_id
        )
        await message.answer(f"Участник {name} исключён.\n📝 Причина: {reason}")
    except Exception as e:
        await message.answer(f"Не удалось исключить {name}: {e}")


@bp.on.message(func=lambda m: command(m, "/del"))
async def del_handler(message: Message):
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав.")
        return
    if not message.reply_message:
        await message.answer("Ответьте на сообщение, которое нужно удалить.")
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
            await message.answer(f"Не удалось удалить. Ошибка: {e}")


@bp.on.message(func=lambda m: command(m, "/clear"))
async def clear_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Использование: /clear [кол-во]. Пример: /clear 10")
        return
    count = min(int(parts[1]), 100)
    try:
        history = await message.ctx_api.messages.get_history(
            peer_id=message.peer_id, count=count
        )
        cmids = [
            m.conversation_message_id
            for m in history.items
            if m.conversation_message_id != message.conversation_message_id
        ]
        if cmids:
            await message.ctx_api.messages.delete(
                peer_id=message.peer_id, cmids=cmids, delete_for_all=True
            )
    except Exception as e:
        await message.answer(
            f"❌ Не удалось очистить. ВК не даёт удалять сообщения старше 24ч "
            f"или у бота нет прав администратора. Ошибка: {e}"
        )


@bp.on.message(func=lambda m: command(m, "/info"))
async def info_handler(message: Message):
    if not await has_role(message, 1, allow_watcher=False):
        await message.answer("❌ У вас нет прав на просмотр инфо.")
        return
    parts = message.text.split()
    target_id = resolve_reply_target(message)
    if not target_id and len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    name = await get_mention(message, target_id, message.chat_id)
    with get_db() as conn:
        rw = conn.execute(
            "SELECT count FROM warns WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
        rr = conn.execute(
            "SELECT role FROM roles WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
        rb = conn.execute(
            "SELECT reason FROM bans WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
        rm = conn.execute(
            "SELECT until FROM mutes WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
    warns = rw[0] if rw else 0
    role = rr[0] if rr else 0
    ban = rb[0] if rb else "Нет"
    mute = "Нет"
    if rm:
        until = rm[0]
        mute = (
            f"до {datetime.datetime.fromisoformat(until).strftime('%d.%m %H:%M')}"
            if until else "бессрочно"
        )
    role_name = (
        "Владелец"
        if target_id == get_owner_id()
        else {2: "Старший", 1: "Младший"}.get(role, "Участник")
    )
    await message.answer(
        f"👤 ИНФОРМАЦИЯ О {name}\n"
        f"🆔 ID: {target_id}\n"
        f"👑 Роль: {role_name}\n"
        f"⚠️ Варны: {warns}/3\n"
        f"⛔ Бан: {ban}\n"
        f"🤐 Мут: {mute}"
    )


# ============================================================
#  Ники
# ============================================================
async def _nick_target(message: Message, arg_text: str):
    """Возвращает (target_id, ник). Поддерживает @user, ссылку, ID, ответ."""
    tokens = arg_text.split(maxsplit=1)
    if tokens:
        uid = await get_id_from_arg(message, tokens[0])
        if uid and len(tokens) > 1:
            return uid, tokens[1].strip()
    target = resolve_reply_target(message)
    if target:
        return target, arg_text.strip()
    if tokens:
        uid = await get_id_from_arg(message, tokens[0])
        if uid:
            return uid, tokens[1].strip() if len(tokens) > 1 else ""
    return 0, ""


@bp.on.message(func=lambda m: command(m, "/snick"))
async def snick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split(maxsplit=1)
    arg_text = parts[1] if len(parts) > 1 else ""
    target_id, nick = await _nick_target(message, arg_text)
    if not target_id:
        await message.answer(
            "Ответьте на сообщение или укажите пользователя.\n"
            "Пример: /snick @user Кибер-Кот"
        )
        return
    if not nick:
        await message.answer("Напишите ник. Пример: /snick Кибер-Кот")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO nicks VALUES (?,?,?)",
            (target_id, eff_chat_id, nick),
        )
    await message.answer(f"✅ Пользователю установлен ник: [id{target_id}|{nick}]")


@bp.on.message(func=lambda m: command(m, "/rnick"))
async def rnick_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав.")
        return
    parts = message.text.split()
    target_id = resolve_reply_target(message)
    if not target_id and len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        conn.execute(
            "DELETE FROM nicks WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        )
    real = await get_user_name(message, target_id)
    await message.answer(
        f"✅ Ник снят. Теперь пользователь снова [id{target_id}|{real}]."
    )


@bp.on.message(func=lambda m: command(m, "/getnick"))
async def getnick_handler(message: Message):
    parts = message.text.split()
    target_id = resolve_reply_target(message)
    if not target_id and len(parts) > 1:
        target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Ответьте на сообщение или укажите @user/ссылку/ID.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        row = conn.execute(
            "SELECT nickname FROM nicks WHERE user_id=? AND chat_id=?",
            (target_id, eff_chat_id),
        ).fetchone()
    if row:
        await message.answer(
            f"Ник пользователя в этой беседе: [id{target_id}|{row[0]}]"
        )
    else:
        await message.answer("У этого пользователя нет установленного ника в беседе.")


@bp.on.message(func=lambda m: command(m, "/nlist"))
async def nlist_handler(message: Message):
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id, nickname FROM nicks WHERE chat_id=? ORDER BY user_id",
            (eff_chat_id,),
        ).fetchall()
    if not rows:
        await message.answer("В этой беседе пока никому не установлены ники.")
        return
    text = "🏷️ СПИСОК НИКОВ В БЕСЕДЕ:\n\n" + "\n".join(
        f"• [id{u}|{n}]" for u, n in rows
    )
    await send_long(message, text)


# ============================================================
#  Роли
# ============================================================
@bp.on.message(func=lambda m: command(m, "/setrole"))
async def setrole_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer(
            "❌ У вас нет прав (нужен уровень 2+).\n"
            "Права есть у владельца бота (или /claim), создателя/админа беседы."
        )
        return

    tokens = message.text.split()[1:]
    target_id = 0
    level = -1

    reply_target = resolve_reply_target(message)
    if reply_target:
        target_id = reply_target
        for token in tokens:
            if token in ("0", "1", "2"):
                level = int(token)
                break
    else:
        if len(tokens) == 1 and tokens[0] in ("0", "1", "2"):
            # /setrole 2 — выдать себе (только если права уже есть)
            target_id = message.from_id
            level = int(tokens[0])
        elif len(tokens) >= 2:
            target_id = await get_id_from_arg(message, tokens[0])
            for token in tokens[1:]:
                if token in ("0", "1", "2"):
                    level = int(token)
                    break
        elif len(tokens) == 1:
            target_id = await get_id_from_arg(message, tokens[0])

    if not target_id:
        await message.answer("Пользователь не найден. Укажите @user, ссылку или ID.")
        return
    if level not in (0, 1, 2):
        await message.answer(
            "Укажите уровень: 0 (снять), 1 (младший), 2 (старший).\n"
            "Пример: /setrole @user 2"
        )
        return

    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        if level == 0:
            conn.execute(
                "DELETE FROM roles WHERE user_id=? AND chat_id=?",
                (target_id, eff_chat_id),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO roles (user_id, chat_id, role) "
                "VALUES (?,?,?)",
                (target_id, eff_chat_id, level),
            )
    name = await get_mention(message, target_id, message.chat_id)
    if level == 0:
        await message.answer(f"✅ С пользователя {name} сняты все права.")
    else:
        await message.answer(
            f"✅ {name} получил уровень доступа {level}. "
            "Права действуют во всех беседах этой группы."
        )


@bp.on.message(func=lambda m: command(m, "/staff"))
async def staff_handler(message: Message):
    if not message.chat_id:
        await message.answer("Эта команда работает только в беседах.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id, role FROM roles WHERE chat_id=? AND role > 0 "
            "ORDER BY role DESC",
            (eff_chat_id,),
        ).fetchall()

    text = "👑 СОСТАВ СТАФФА:\n\n"
    owner_id = get_owner_id()
    if owner_id:
        owner_mention = await get_mention(message, owner_id, message.chat_id)
        text += f"👑 Владелец бота: {owner_mention}\n\n"

    if not rows:
        text += "В этой группе пока нет назначенных модераторов (используйте /setrole)."
        await send_long(message, text)
        return

    seniors, juniors = [], []
    for user_id, role in rows:
        mention = await get_mention(message, user_id, message.chat_id)
        if role == 2:
            seniors.append(f"• {mention}")
        elif role == 1:
            juniors.append(f"• {mention}")
    if seniors:
        text += "🔹 СТАРШИЕ МОДЕРАТОРЫ:\n" + "\n".join(seniors) + "\n\n"
    if juniors:
        text += "🔸 МЛАДШИЕ МОДЕРАТОРЫ:\n" + "\n".join(juniors) + "\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/staffclear"))
async def staffclear_handler(message: Message):
    if not await has_role(message, 2, allow_watcher=False):
        await message.answer("❌ У вас нет прав на очистку стаффа.")
        return
    if not message.chat_id:
        await message.answer("Только в беседе.")
        return
    eff_chat_id = get_effective_chat_id(message.chat_id)
    with get_db() as conn:
        cur = conn.execute(
            "DELETE FROM roles WHERE chat_id=?", (eff_chat_id,)
        )
        count = cur.rowcount
    await message.answer(
        f"✅ Сняты роли со всех модераторов группы. Записей удалено: {count}."
    )
