import datetime
from vkbottle.bot import Blueprint, Message
from config import OWNER_ID
from db import get_db
from handlers.common import get_id_from_arg, get_mention, get_user_name, has_role, resolve_faction

bp = Blueprint("leaders")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server_add"))
async def add_server(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Только создатель бота может добавлять сервера.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: /server_add [название]. Пример: /server_add RU-1")
        return
    name = parts[1].strip()
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO servers (name) VALUES (?)", (name,))
        await message.answer(f"✅ Сервер «{name}» добавлен.")
    except Exception as e:
        await message.answer(f"Ошибка (возможно, такой сервер уже есть): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/faction_add"))
async def add_faction(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("У вас нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer("Использование: /faction_add [id_сервера] [название] [макс_дней]\nПример: /faction_add 1 Мэрия 30")
        return
    server_id = int(parts[1])
    max_days = 0
    if parts[-1].isdigit():
        max_days = int(parts[-1])
        name = " ".join(parts[2:-1])
    else:
        name = " ".join(parts[2:])
    if not name:
        await message.answer("Укажите название фракции.")
        return
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO factions (server_id, name, max_days) VALUES (?,?,?)", (server_id, name, max_days))
        await message.answer(f"✅ Фракция «{name}» добавлена (макс. срок: {max_days} дн.).")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/faction_list")
async def list_factions(message: Message):
    with get_db() as conn:
        rows = conn.execute("SELECT f.id, f.name, s.name, f.max_days FROM factions f JOIN servers s ON s.id=f.server_id ORDER BY f.id").fetchall()
    if not rows:
        await message.answer("Список фракций пуст. (Убедитесь, что вы создали сервер через /server_add)")
        return
    text = "🌍 СПИСОК ФРАКЦИЙ:\n\n"
    for fid, fname, sname, max_d in rows:
        text += f"• #{fid} — {fname} ({sname}, макс. {max_d} дн.)\n"
    await message.answer(text)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/leaders"))
async def list_leaders(message: Message):
    with get_db() as conn:
        rows = conn.execute("SELECT l.user_id, l.rank, f.name, s.name FROM leaders l JOIN factions f ON f.id=l.faction_id JOIN servers s ON s.id=f.server_id WHERE l.is_active=1 ORDER BY f.id, l.rank").fetchall()
    if not rows:
        await message.answer("Список лидеров пуст.")
        return
    text = "🅰️ СПИСОК АКТИВНЫХ ЛИДЕРОВ:\n\n"
    current_faction = None
    for user_id, rank, f_name, s_name in rows:
        if current_faction != f_name:
            text += f"\n🔹 {f_name} ({s_name}):\n"
            current_faction = f_name
        mention = await get_mention(message, user_id, message.chat_id)
        role_text = "Лидер" if rank == "leader" else "Зам"
        text += f"  • {role_text}: {mention}\n"
    await message.answer(text)

# НОВАЯ КОМАНДА /zams
@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/zams"))
async def list_zams(message: Message):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT l.user_id, f.name, s.name FROM leaders l "
            "JOIN factions f ON f.id=l.faction_id "
            "JOIN servers s ON s.id=f.server_id "
            "WHERE l.is_active=1 AND l.rank='deputy' ORDER BY f.id"
        ).fetchall()
    if not rows:
        await message.answer("Список замов пуст.")
        return
    text = "🎖️ СПИСОК АКТИВНЫХ ЗАМОВ:\n\n"
    current_faction = None
    for user_id, f_name, s_name in rows:
        if current_faction != f_name:
            text += f"\n🔹 {f_name} ({s_name}):\n"
            current_faction = f_name
        mention = await get_mention(message, user_id, message.chat_id)
        text += f"  • {mention}\n"
    await message.answer(text)

def _norm_rank(raw: str) -> str:
    raw = raw.lower()
    if raw in ("лидер", "leader", "lead"): return "leader"
    if raw in ("зам", "deputy", "dep", "zam"): return "deputy"
    return "leader"

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/appoint"))
async def appoint_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("У вас нет прав.")
        return
    parts = message.text.split(maxsplit=4)
    if len(parts) < 3:
        await message.answer("Использование: /appoint @user [фракция] [лидер|зам] [тип]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Не удалось найти такого пользователя.")
        return
    faction_name = ""
    rank_idx = 2
    for i in range(2, len(parts)):
        if parts[i].lower() in ("лидер", "leader", "lead", "зам", "deputy", "dep", "zam"):
            rank_idx = i
            break
        faction_name += parts[i] + " "
    faction_name = faction_name.strip()
    if not faction_name and rank_idx < len(parts):
        faction_name = parts[rank_idx - 1]
    faction = resolve_faction(faction_name)
    if not faction:
        await message.answer(f"Фракция «{faction_name}» не найдена.")
        return
    rank = _norm_rank(parts[rank_idx]) if rank_idx < len(parts) else "leader"
    appoint_type = " ".join(parts[rank_idx+1:]) if rank_idx+1 < len(parts) else "Обзвон"
    now = datetime.datetime.now().isoformat()
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO leaders (user_id, faction_id, rank, appointed_at, appoint_type) VALUES (?,?,?,?,?)", (target_id, faction["id"], rank, now, appoint_type))
        name = await get_mention(message, target_id)
        await message.answer(f"✅ {name} назначен на должность ({rank}) фракции «{faction['name']}».\n📦 Тип: {appoint_type}")
    except Exception as e:
        await message.answer(f"Ошибка (возможно, пользователь уже лидер): {e}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/dismiss"))
async def remove_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("У вас нет прав.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2:
        await message.answer("Использование: /dismiss @user [причина]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Пользователь не найден.")
        return
    reason = parts[2] if len(parts) > 2 else "Не указана"
    now = datetime.datetime.now().isoformat()
    with get_db() as conn:
        row = conn.execute("SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1", (target_id,)).fetchone()
        if not row:
            await message.answer("У пользователя нет активной лидерки.")
            return
        conn.execute("UPDATE leaders SET is_active=0, removed_at=? WHERE id=?", (now, row[0]))
    name = await get_mention(message, target_id)
    await message.answer(f"✅ {name} снят с должности.\n📝 Причина: {reason}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/inactive"))
async def inactive_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("У вас нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 3 or parts[2].lower() not in ("yes", "no", "да", "нет"):
        await message.answer("Использование: /inactive @user [да|нет]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    val = 1 if parts[2].lower() in ("yes", "да") else 0
    with get_db() as conn:
        conn.execute("UPDATE leaders SET inactive=? WHERE user_id=? AND is_active=1", (val, target_id))
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: статус неактива = {'Да' if val else 'Нет'}")

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/rep "))
async def rep_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("У вас нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Использование: /rep @user [+N|-N]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    delta = parts[2]
    try:
        if delta.startswith("+"): v = int(delta[1:])
        elif delta.startswith("-"): v = -int(delta[1:])
        else: v = int(delta)
    except ValueError:
        await message.answer("Укажите число с плюсом или минусом.")
        return
    with get_db() as conn:
        conn.execute("UPDATE leaders SET extra_rep = extra_rep + ? WHERE user_id=? AND is_active=1", (v, target_id))
        row = conn.execute("SELECT extra_rep FROM leaders WHERE user_id=? AND is_active=1", (target_id,)).fetchone()
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: репутация изменена. Теперь: {row[0] if row else 0}")

def _build_card(user_id, user_name, faction, leader_row, v_count, p_count):
    appointed = datetime.datetime.fromisoformat(leader_row["appointed_at"])
    days_on = (datetime.datetime.now() - appointed).days
    removed_at = leader_row["removed_at"]
    removed_str = datetime.datetime.fromisoformat(removed_at).strftime("%d.%m.%Y") if removed_at else "—"
    rank_display = "Лидер" if leader_row["rank"] in ("leader", "лидер") else "Зам"
    inactive = "Да" if leader_row["inactive"] else "Нет"
    max_d = faction["max_days"] if faction else 0
    max_str = str(max_d) if max_d else "0"
    return (f"🅰️ Лидер фракции\n{user_name}\n🌍 Сервер: {faction['server'] if faction else '—'}\n⭐ Фракция: {faction['name'] if faction else '—'}\n🎖️ Должность: {rank_display}\n🛌 Неактив: {inactive}\n\n📅 Дата назначения: {appointed.strftime('%d.%m.%Y')} [{days_on} д.]\n📅 Дата снятия: {removed_str}\n⬆️ Дополнительная репутация: {leader_row['extra_rep']}\n⌛ Дни на лидерке: {days_on} из {max_str}\n📦 Тип назначения: {leader_row['appoint_type']}\n\n‼️ Выговоры: {v_count}\n⚠️ Предупреждения: {p_count}")

@bp.on.message(func=lambda m: m.text and m.text.lower() == "/card")
async def card_self(message: Message):
    await _send_card(message, message.from_id)

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/card "))
async def card_other(message: Message):
    parts = message.text.split(maxsplit=1)
    target_id = await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0
    if not target_id:
        await message.answer("Пользователь не найден.")
        return
    await _send_card(message, target_id)

async def _send_card(message: Message, user_id: int):
    with get_db() as conn:
        leader = conn.execute("SELECT * FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1", (user_id,)).fetchone()
        if not leader:
            await message.answer("У этого пользователя нет активной лидерки.")
            return
        faction = conn.execute("SELECT f.*, s.name AS server_name FROM factions f JOIN servers s ON s.id=f.server_id WHERE f.id=?", (leader["faction_id"],)).fetchone()
        if faction:
            faction = dict(faction)
            faction["server"] = faction["server_name"]
        v = conn.execute("SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='v' AND active=1", (leader["id"],)).fetchone()[0]
        p = conn.execute("SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='p' AND active=1", (leader["id"],)).fetchone()[0]
    user_name = await get_user_name(message, user_id)
    text = _build_card(user_id, user_name, faction, leader, v, p)
    await message.answer(text)
