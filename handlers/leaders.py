import datetime
import asyncio
from vkbottle.bot import Blueprint, Message
from config import OWNER_ID
from db import get_db
from handlers.common import get_id_from_arg, get_mention, get_user_name, has_role, resolve_faction

bp = Blueprint("leaders")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server_add"))
async def add_server(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может добавлять сервера.")
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2: return await message.answer("Использование: /server_add [имя]")
    try:
        with get_db() as conn: conn.execute("INSERT INTO servers (name) VALUES (?)", (parts[1].strip(),))
        await message.answer(f"✅ Сервер «{parts[1].strip()}» добавлен.")
    except Exception as e: await message.answer(f"Ошибка (возможно, такой сервер уже есть): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server_remove"))
async def remove_server(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может удалять сервера.")
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit(): return await message.answer("Использование: /server_remove [id_сервера]")
    with get_db() as conn: conn.execute("DELETE FROM servers WHERE id=?", (int(parts[1]),))
    await message.answer("✅ Сервер удален.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server_rename"))
async def rename_server(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может переименовывать сервера.")
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit(): 
        return await message.answer("❌ Вы не указали ID и новое имя.\nИспользование: /server_rename [id] [новое_имя]")
    with get_db() as conn: conn.execute("UPDATE servers SET name=? WHERE id=?", (parts[2].strip(), int(parts[1])))
    await message.answer("✅ Сервер переименован.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server_list"))
async def list_servers(message: Message):
    with get_db() as conn: rows = conn.execute("SELECT id, name FROM servers ORDER BY id").fetchall()
    if not rows: return await message.answer("Серверов нет.")
    await message.answer("🌍 СПИСОК СЕРВЕРОВ (ID — Имя):\n\n" + "\n".join(f"• #{r[0]} — {r[1]}" for r in rows))

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/faction_add"))
async def add_faction(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может добавлять фракции.")
    parts = message.text.split()
    if len(parts) < 3 or not parts[1].isdigit(): return await message.answer("Использование: /faction_add [id_сервера] [имя] [макс_дней]")
    server_id, max_days = int(parts[1]), 0
    if parts[-1].isdigit(): max_days = int(parts[-1]); name = " ".join(parts[2:-1])
    else: name = " ".join(parts[2:])
    
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM factions WHERE server_id=? AND name=?", (server_id, name)).fetchone()
        if existing: return await message.answer(f"❌ Фракция «{name}» уже существует на этом сервере!")
        try:
            conn.execute("INSERT INTO factions (server_id, name, max_days) VALUES (?,?,?)", (server_id, name, max_days))
            await message.answer(f"✅ Фракция «{name}» добавлена.")
        except Exception as e: await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/faction_remove"))
async def remove_faction(message: Message):
    if message.from_id != OWNER_ID: return await message.answer("Только Владелец может удалять фракции.")
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2: return await message.answer("Использование: /faction_remove [id_или_название]")
    faction = resolve_faction(parts[1].strip())
    if not faction: return await message.answer("Фракция не найдена.")
    
    with get_db() as conn:
        leaders = conn.execute("SELECT id FROM leaders WHERE faction_id=?", (faction["id"],)).fetchall()
        for l in leaders: conn.execute("DELETE FROM punishments WHERE leader_id=?", (l[0],))
        conn.execute("DELETE FROM leaders WHERE faction_id=?", (faction["id"],))
        conn.execute("DELETE FROM watchers WHERE faction_id=?", (faction["id"],))
        conn.execute("DELETE FROM factions WHERE id=?", (faction["id"],))
    await message.answer(f"✅ Фракция «{faction['name']}» и все её данные удалены.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/faction_list"))
async def list_factions(message: Message):
    with get_db() as conn: rows = conn.execute("SELECT f.id, f.name, s.name, f.max_days FROM factions f JOIN servers s ON s.id=f.server_id ORDER BY f.id").fetchall()
    if not rows: return await message.answer("Пусто.")
    await message.answer("🌍 ФРАКЦИИ:\n\n" + "\n".join(f"• #{r[0]} — {r[1]} ({r[2]}, макс. {r[3]})" for r in rows))

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/leaders"))
async def list_leaders(message: Message):
    with get_db() as conn: rows = conn.execute("SELECT l.user_id, l.rank, f.name, s.name FROM leaders l JOIN factions f ON f.id=l.faction_id JOIN servers s ON s.id=f.server_id WHERE l.is_active=1 AND l.rank='leader' ORDER BY f.id").fetchall()
    if not rows: return await message.answer("Лидеров нет.")
    text = "🅰️ ЛИДЕРЫ:\n\n"
    current = None
    for u, r, f_name, s_name in rows:
        if current != f_name: text += f"\n🔹 {f_name} ({s_name}):\n"; current = f_name
        text += f"  • {await get_mention(message, u, message.chat_id)}\n"
    await message.answer(text)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/zams"))
async def list_zams(message: Message):
    with get_db() as conn: rows = conn.execute("SELECT l.user_id, f.name, s.name FROM leaders l JOIN factions f ON f.id=l.faction_id JOIN servers s ON s.id=f.server_id WHERE l.is_active=1 AND l.rank='deputy' ORDER BY f.id").fetchall()
    if not rows: return await message.answer("Замов нет.")
    text = "🎖️ ЗАМЫ:\n\n"
    current = None
    for u, f_name, s_name in rows:
        if current != f_name: text += f"\n🔹 {f_name} ({s_name}):\n"; current = f_name
        text += f"  • {await get_mention(message, u, message.chat_id)}\n"
    await message.answer(text)

def _norm_rank(raw: str) -> str:
    raw = raw.lower()
    if raw in ("лидер", "leader", "lead"): return "leader"
    if raw in ("зам", "deputy", "dep", "zam"): return "deputy"
    return "leader"

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/appoint"))
async def appoint_leader(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав (нужен уровень 1+).")
    parts = message.text.split(maxsplit=4)
    if len(parts) < 3: return await message.answer("Использование: /appoint @user [фракция] [лидер|зам] [тип]")
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ на сообщение.")
    rest_parts = parts[2:] if message.reply_message else parts[2:]
    faction_name, rank_idx = "", 0
    for i in range(len(rest_parts)):
        if rest_parts[i].lower() in ("лидер", "leader", "lead", "зам", "deputy", "dep", "zam"):
            rank_idx = i
            break
        faction_name += rest_parts[i] + " "
    faction_name = faction_name.strip()
    if not faction_name and rank_idx < len(rest_parts): faction_name = rest_parts[rank_idx - 1]
    faction = resolve_faction(faction_name)
    if not faction: return await message.answer(f"Фракция «{faction_name}» не найдена.")
    rank = _norm_rank(rest_parts[rank_idx]) if rank_idx < len(rest_parts) else "leader"
    appoint_type = " ".join(rest_parts[rank_idx+1:]) if rank_idx+1 < len(rest_parts) else "Обзвон"
    try:
        with get_db() as conn: conn.execute("INSERT INTO leaders (user_id, faction_id, rank, appointed_at, appoint_type) VALUES (?,?,?,?,?)", (target_id, faction["id"], rank, datetime.datetime.now().isoformat(), appoint_type))
        await message.answer(f"✅ {await get_mention(message, target_id)} назначен ({rank}).")
    except Exception as e: await message.answer(f"Ошибка (возможно, пользователь уже лидер): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/dismiss"))
async def remove_leader(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав.")
    parts = message.text.split(maxsplit=2)
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ.")
    
    reason = parts[2] if len(parts) > 2 else "Не указана"
    with get_db() as conn:
        row = conn.execute("SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1", (target_id,)).fetchone()
        if not row: return await message.answer("Нет активной лидерки.")
        conn.execute("UPDATE leaders SET is_active=0, removed_at=? WHERE id=?", (datetime.datetime.now().isoformat(), row[0]))
        
        chats = conn.execute("SELECT chat_id, name FROM chat_targets").fetchall()

    name = await get_mention(message, target_id)
    await message.answer(f"✅ {name} снят с должности.\n📝 {reason}")
    
    if chats:
        kicked, failed = [], []
        for c_id, c_name in chats:
            try:
                # Добавляем паузу, чтобы ВК не выдавал ошибку Too Many Requests
                await asyncio.sleep(0.5) 
                await message.ctx_api.messages.remove_chat_user(chat_id=c_id, member_id=target_id)
                kicked.append(c_name)
            except Exception:
                failed.append(c_name)
                
        report = ""
        if kicked:
            report += f"👢 Кикнут из: {', '.join(kicked)}\n"
        if failed:
            report += f"⚠️ Не удалось кикнуть из: {', '.join(failed)}.\n(Причина: бот не админ в этих беседах, или ВК заблокировал запрос)."
            
        if report:
            await message.answer(report)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/inactive"))
async def inactive_cmd(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0)
    val_str = parts[-1].lower()
    if not target_id or val_str not in ("yes", "no", "да", "нет"): return await message.answer("❌ Ошибка. Используйте: /inactive @user [да|нет]")
    val = 1 if val_str in ("yes", "да") else 0
    with get_db() as conn: conn.execute("UPDATE leaders SET inactive=? WHERE user_id=? AND is_active=1", (val, target_id))
    await message.answer(f"✅ Статус неактива изменен.")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/rep "))
async def rep_cmd(message: Message):
    if not await has_role(message, 1): return await message.answer("У вас нет прав.")
    parts = message.text.split()
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0)
    if not target_id: return await message.answer("❌ Пользователь не найден. Используйте ответ.")
    delta = parts[-1]
    try: v = int(delta.replace("+", "")) if delta.startswith("+") else -int(delta.replace("-", "")) if delta.startswith("-") else int(delta)
    except: return await message.answer("Укажите число (например, +5).")
    with get_db() as conn: conn.execute("UPDATE leaders SET extra_rep = extra_rep + ? WHERE user_id=? AND is_active=1", (v, target_id))
    await message.answer(f"✅ Репутация изменена на {delta}.")

def _build_card(user_id, user_name, faction, leader_row, v_count, p_count):
    appointed = datetime.datetime.fromisoformat(leader_row["appointed_at"])
    days_on = (datetime.datetime.now() - appointed).days
    removed_str = datetime.datetime.fromisoformat(leader_row["removed_at"]).strftime("%d.%m.%Y") if leader_row["removed_at"] else "—"
    return (f"🅰️ Лидер фракции\n{user_name}\n🌍 Сервер: {faction['server'] if faction else '—'}\n⭐ Фракция: {faction['name'] if faction else '—'}\n🎖️ Должность: {'Лидер' if leader_row['rank'] == 'leader' else 'Зам'}\n🛌 Неактив: {'Да' if leader_row['inactive'] else 'Нет'}\n\n📅 Назначен: {appointed.strftime('%d.%m.%Y')} [{days_on} д.]\n📅 Снят: {removed_str}\n⬆️ Репа: {leader_row['extra_rep']}\n⌛ Дни: {days_on} из {faction['max_days'] if faction and faction['max_days'] else 0}\n📦 Тип: {leader_row['appoint_type']}\n\n‼️ Выговоры: {v_count}\n⚠️ Преды: {p_count}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/card"))
async def card_handler(message: Message):
    parts = message.text.split()
    target_id = message.reply_message.from_id if message.reply_message else (await get_id_from_arg(message, parts[1]) if len(parts) > 1 else message.from_id)
    if not target_id: return await message.answer("Пользователь не найден.")
    with get_db() as conn:
        leader = conn.execute("SELECT * FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1", (target_id,)).fetchone()
        if not leader: return await message.answer("Нет лидерки.")
        faction = conn.execute("SELECT f.*, s.name AS server_name FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.id=?", (leader["faction_id"],)).fetchone()
        if faction:
            faction = dict(faction)
            faction["server"] = faction["server_name"]
        v = conn.execute("SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='v' AND active=1", (leader["id"],)).fetchone()[0]
        p = conn.execute("SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='p' AND active=1", (leader["id"],)).fetchone()[0]
    await message.answer(_build_card(target_id, await get_user_name(message, target_id), faction, leader, v, p))
