import datetime
from vkbottle.bot import Blueprint, Message
from config import OWNER_ID
from db import get_db
from handlers.common import get_id_from_arg, get_mention, has_role, resolve_faction, get_effective_chat_id

bp = Blueprint("social")

def get_clean_args(message: Message) -> list:
    parts = message.text.split()
    if not parts: return []
    return [p for p in parts[1:] if not p.startswith("@")]

async def _apply_punishment(message: Message, ptype: str, add: bool, cmd: str):
    if message.from_id != OWNER_ID and not await has_role(message, 1): return await message.answer("У вас нет прав (Ур. 1+).")
    parts = message.text.split(maxsplit=2)
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ.")
    reason = parts[-1] if not message.reply_message and len(parts) > 2 else parts[2] if len(parts) > 2 else "Не указана"
    with get_db() as conn:
        leader = conn.execute("SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1", (target_id,)).fetchone()
        if not leader: return await message.answer("Нет лидерки.")
        leader_id = leader[0]
        if add: conn.execute("INSERT INTO punishments (leader_id, ptype, reason, issued_by, issued_at) VALUES (?,?,?,?,?)", (leader_id, ptype, reason, message.from_id, datetime.datetime.now().isoformat()))
        else:
            row = conn.execute("SELECT id FROM punishments WHERE leader_id=? AND ptype=? AND active=1 ORDER BY id DESC LIMIT 1", (leader_id, ptype)).fetchone()
            if not row: return await message.answer("Нечего снимать.")
            conn.execute("UPDATE punishments SET active=0 WHERE id=?", (row[0],))
        cnt = conn.execute("SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype=? AND active=1", (leader_id, ptype)).fetchone()[0]
    label = {"v": "выговор", "p": "пред"}[ptype]
    await message.answer(f"✅ {await get_mention(message, target_id)}: {'+' if add else '−'}1 {label}. Всего: {cnt}.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/reprimand"))
async def add_v(message: Message): await _apply_punishment(message, "v", True, "/reprimand")
@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/notice"))
async def add_p(message: Message): await _apply_punishment(message, "p", True, "/notice")
@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/unreprimand"))
async def rem_v(message: Message): await _apply_punishment(message, "v", False, "/unreprimand")
@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/unnotice"))
async def rem_p(message: Message): await _apply_punishment(message, "p", False, "/unnotice")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/watcher_add"))
async def add_watcher(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав (Ур. 2+).")
    parts = message.text.split()
    args = parts[1:]
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ.")
    faction = resolve_faction(" ".join(args if message.reply_message else args[1:]))
    if not faction: return await message.answer("Фракция не найдена.")
    try:
        with get_db() as conn: conn.execute("INSERT INTO watchers (user_id, faction_id, added_by, added_at) VALUES (?,?,?,?)", (target_id, faction["id"], message.from_id, datetime.datetime.now().isoformat()))
        await message.answer(f"✅ {await get_mention(message, target_id)} теперь следящий за «{faction['name']}».")
    except: await message.answer("Уже следящий.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/watcher_remove"))
async def rem_watcher(message: Message):
    if not await has_role(message, 2): return await message.answer("У вас нет прав (Ур. 2+).")
    parts = message.text.split()
    args = parts[1:]
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, args[0]) if args else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ.")
    faction = resolve_faction(" ".join(args if message.reply_message else args[1:]))
    if not faction: return
    with get_db() as conn: conn.execute("DELETE FROM watchers WHERE user_id=? AND faction_id=?", (target_id, faction["id"]))
    await message.answer(f"✅ Снят с должности следящего.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/watchers"))
async def list_watchers(message: Message):
    with get_db() as conn: rows = conn.execute("SELECT w.user_id, f.name FROM watchers w JOIN factions f ON f.id = w.faction_id ORDER BY f.id").fetchall()
    if not rows: return await message.answer("Следящих нет.")
    text = "👁️ СЛЕДЯЩИЕ:\n\n"
    current = None
    for u, fname in rows:
        if current != fname: text += f"\n🔹 {fname}:\n"; current = fname
        text += f"  • {await get_mention(message, u, message.chat_id)}\n"
    await message.answer(text)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_add"))
async def add_chat_target(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может добавлять беседы.")
    if not message.chat_id: return await message.answer("❌ Эту команду нужно писать в самой беседе, а не в ЛС.")
    args = get_clean_args(message)
    if not args: return await message.answer("Использование: /conf_add [имя]")
    name = " ".join(args)
    with get_db() as conn:
        existing = conn.execute("SELECT name FROM chat_targets WHERE chat_id=?", (message.chat_id,)).fetchone()
        if existing: return await message.answer(f"Эта беседа уже добавлена как «{existing[0]}». Используйте /conf_rename чтобы изменить имя.")
        try:
            conn.execute("INSERT INTO chat_targets (name, chat_id) VALUES (?,?)", (name, message.chat_id))
            await message.answer(f"✅ Беседа «{name}» сохранена.")
        except Exception as e: await message.answer(f"Ошибка (возможно, имя уже занято): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_rename"))
async def rename_chat_target(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может переименовывать беседы.")
    if not message.chat_id: return await message.answer("❌ Эту команду нужно писать в самой беседе.")
    args = get_clean_args(message)
    if not args: return await message.answer("Использование: /conf_rename [новое_имя]")
    new_name = " ".join(args)
    with get_db() as conn:
        row = conn.execute("SELECT id FROM chat_targets WHERE chat_id=?", (message.chat_id,)).fetchone()
        if not row: return await message.answer("Эта беседа еще не добавлена. Сначала используйте /conf_add.")
        try:
            conn.execute("UPDATE chat_targets SET name=? WHERE chat_id=?", (new_name, message.chat_id))
            await message.answer(f"✅ Название беседы изменено на «{new_name}».")
        except Exception as e: await message.answer(f"Ошибка (возможно, такое имя уже занято): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_remove"))
async def rem_chat_target(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может удалять беседы.")
    args = get_clean_args(message)
    if not args: return await message.answer("Использование: /conf_remove [имя_беседы]")
    name = " ".join(args)
    
    with get_db() as conn:
        row = conn.execute("SELECT chat_id FROM chat_targets WHERE name=?", (name,)).fetchone()
        if row:
            cid = row[0]
            conn.execute("DELETE FROM chat_targets WHERE chat_id=?", (cid,))
            conn.execute("DELETE FROM chat_links WHERE main_chat_id=? OR linked_chat_id=?", (cid, cid))
            await message.answer(f"✅ Беседа «{name}» и её привязки удалены из базы.")
        else:
            await message.answer(f"Беседа с именем «{name}» не найдена.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_link"))
async def link_chat(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может привязывать беседы.")
    if not message.chat_id: return await message.answer("❌ Эту команду нужно писать в дочерней беседе, а не в ЛС.")
    args = get_clean_args(message)
    if not args: return await message.answer("Использование: /conf_link [имя_главной_беседы]")
    main_name = " ".join(args)
    
    with get_db() as conn:
        row = conn.execute("SELECT chat_id, name FROM chat_targets WHERE name LIKE ?", (f"%{main_name}%",)).fetchone()
        if not row: return await message.answer(f"❌ Главная беседа с названием «{main_name}» не найдена. Сначала напишите /conf_add {main_name} в главной беседе.")
        if row[0] == message.chat_id: return await message.answer("❌ Нельзя привязать беседу к самой себе.")
        
        conn.execute("INSERT OR REPLACE INTO chat_links (main_chat_id, linked_chat_id) VALUES (?,?)", (row[0], message.chat_id))
        main_real_name = row[1]
        
    await message.answer(f"✅ Успешно! Теперь эта беседа привязана к главной «{main_real_name}».")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_unlink"))
async def unlink_chat(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может отвязывать беседы.")
    if not message.chat_id: return await message.answer("❌ Эту команду нужно писать в той беседе, которую хотите отвязать.")
    with get_db() as conn:
        row = conn.execute("SELECT main_chat_id FROM chat_links WHERE linked_chat_id=?", (message.chat_id,)).fetchone()
        if not row: return await message.answer("❌ Эта беседа не привязана ни к какой главной беседе.")
        conn.execute("DELETE FROM chat_links WHERE linked_chat_id=?", (message.chat_id,))
    await message.answer("✅ Успешно! Беседа отвязана от главной.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf_list"))
async def list_chat_targets(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может смотреть список.")
    
    with get_db() as conn:
        # ОЧИСТКА МЕРТВЫХ СВЯЗЕЙ (защита от "Удаленная беседа")
        conn.execute("DELETE FROM chat_links WHERE main_chat_id NOT IN (SELECT chat_id FROM chat_targets)")
        conn.execute("DELETE FROM chat_links WHERE linked_chat_id NOT IN (SELECT chat_id FROM chat_targets)")

        all_chats = conn.execute("SELECT chat_id, name FROM chat_targets ORDER BY name").fetchall()
        if not all_chats: return await message.answer("В базе вообще нет сохраненных бесед.")
        
        links = {r[1]: r[0] for r in conn.execute("SELECT main_chat_id, linked_chat_id FROM chat_links").fetchall()}
        names_dict = {r[0]: r[1] for r in all_chats}
        
        text = "📨 СПИСОК ВСЕХ БЕСЕД:\n\n"
        
        for chat_id, name in all_chats:
            if chat_id in links:
                main_name = names_dict.get(links[chat_id], "Неизвестная беседа")
                text += f"🔗 {name} (ID: {chat_id}) -> привязана к «{main_name}»\n"
            else:
                children = [names_dict.get(cid, "Удаленная беседа") for cid, mid in links.items() if mid == chat_id]
                if children:
                    text += f"👑 {name} (ID: {chat_id}) — ГЛАВНАЯ\n"
                    for child in children:
                        text += f"    └ 🔗 {child}\n"
                else:
                    text += f"⚪ {name} (ID: {chat_id}) — независимая\n"
                    
    await message.answer(text)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/invite"))
async def invite_user(message: Message):
    if not await has_role(message, 1, allow_watcher=True): return await message.answer("У вас нет прав (Ур. 1+ / Следящие).")
    parts = message.text.split()
    args = parts[1:]
    
    if not message.reply_message and not args:
        return await message.answer("❌ Вы не указали пользователя!\nОтветьте на сообщение человека или напишите: /invite @id123 [Фракция]")

    target_id = message.reply_message.from_id if message.reply_message else await get_id_from_arg(message, args[0])
    if not target_id: 
        return await message.answer("❌ Пользователь не найден. Если это ссылка, проверьте её правильность, или просто ответьте на сообщение человека.")
        
    if not message.reply_message: args = args[1:]
    
    if not args: return await message.answer("Укажите название беседы или название фракции.")
    
    query = " ".join(args)
    chat_id = None
    invite_text = f"Приглашение по ссылке.\n🔗 Ссылка: "

    faction = resolve_faction(query)
    if faction:
        with get_db() as conn:
            row = conn.execute("SELECT chat_id FROM chat_targets WHERE name=?", (faction["server"],)).fetchone()
            if row:
                chat_id = row[0]
                l_row = conn.execute("SELECT rank FROM leaders WHERE user_id=? AND faction_id=? AND is_active=1", (target_id, faction["id"])).fetchone()
                rank = "Лидер" if l_row and l_row[0] == "leader" else "Зам" if l_row else "Участник"
                invite_text = f"Вас приглашают на сервер «{faction['server']}».\n⭐ Фракция: {faction['name']}\n🎖️ Ваша должность: {rank}\n\n🔗 Ссылка: "
    
    if not chat_id:
        with get_db() as conn:
            row = conn.execute("SELECT chat_id FROM chat_targets WHERE name=?", (query,)).fetchone()
            if row: chat_id = row[0]

    if not chat_id: 
        return await message.answer(f"❌ Беседа или фракция «{query}» не найдены.\nУбедитесь, что вы сделали /conf_add в этой беседе или создали фракцию с таким названием.")

    peer_id = 2000000000 + chat_id
    try:
        res = await message.ctx_api.messages.get_invite_link(peer_id=peer_id)
        invite_link = res.link
        try:
            await message.ctx_api.messages.send(user_id=target_id, message=f"{invite_text}{invite_link}", random_id=0)
            await message.answer(f"✅ Приглашение для {await get_mention(message, target_id)} отправлено в ЛС.")
        except Exception: 
            await message.answer(f"✅ {invite_text}{invite_link}\n(ЛС закрыты, перешлите ссылку вручную)")
    except Exception as e: await message.answer(f"❌ Ошибка при создании ссылки: {e}")
