@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/setrole"))
async def setrole_handler(message: Message):
    if not await has_role(message, 2):
        await message.answer("У вас нет прав (нужен уровень 2+).")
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

    if not args or not args[0].isdigit():
        await message.answer("Использование: /setrole @user [уровень]. Уровни: 1 (младший), 2 (старший), 0 (снять права).")
        return

    level = int(args[0])
    if level not in (0, 1, 2):
        await message.answer("Уровень должен быть 0, 1 или 2.")
        return

    with get_db() as conn:
        if level == 0:
            conn.execute("DELETE FROM roles WHERE user_id=? AND chat_id=?", (target_id, message.chat_id))
        else:
            conn.execute("INSERT OR REPLACE INTO roles (user_id, chat_id, role) VALUES (?,?,?)",
                         (target_id, message.chat_id, level))

    name = await get_mention(message, target_id, message.chat_id)
    if level == 0:
        await message.answer(f"✅ С пользователя {name} сняты все права в этой беседе.")
    else:
        await message.answer(f"✅ {name} получил уровень доступа {level} в этой беседе.")
