import datetime
from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db
from handlers.common import (
    get_id_from_arg, get_mention, get_user_name, has_role, resolve_faction,
)

bp = Blueprint("leaders")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/server add"))
async def add_server(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Only owner can do that.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Usage: /server add [name]")
        return
    name = parts[2].strip()
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO servers (name) VALUES (?)", (name,))
        await message.answer(f"✅ Server «{name}» added.")
    except Exception as e:
        await message.answer(f"Error: {e}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/faction add"))
async def add_faction(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 4 or not parts[2].isdigit():
        await message.answer("Usage: /faction add [server_id] [name] [max_days]")
        return
    server_id = int(parts[2])
    max_days = 0
    if parts[-1].isdigit():
        max_days = int(parts[-1])
        name = " ".join(parts[3:-1])
    else:
        name = " ".join(parts[3:])
    if not name:
        await message.answer("Specify faction name.")
        return
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO factions (server_id, name, max_days) VALUES (?,?,?)",
                (server_id, name, max_days),
            )
        await message.answer(f"✅ Faction «{name}» added (max_days={max_days}).")
    except Exception as e:
        await message.answer(f"Error: {e}")


@bp.on.message(text="/faction list")
async def list_factions(message: Message):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT f.id, f.name, s.name, f.max_days "
            "FROM factions f JOIN servers s ON s.id=f.server_id ORDER BY f.id"
        ).fetchall()
    if not rows:
        await message.answer("No factions yet.")
        return
    text = "🌍 Factions:\n\n"
    for fid, fname, sname, max_d in rows:
        text += f"• #{fid} — {fname} ({sname}, max {max_d} d.)\n"
    await message.answer(text)


def _norm_rank(raw: str) -> str:
    raw = raw.lower()
    if raw in ("лидер", "leader", "lead"):
        return "leader"
    if raw in ("зам", "deputy", "dep", "zam"):
        return "deputy"
    return "leader"


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/appoint"))
async def appoint_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Usage: /appoint @user [faction] [leader|deputy] [type]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("User not found.")
        return
    faction = resolve_faction(parts[2])
    if not faction:
        await message.answer("Faction not found.")
        return
    rank = _norm_rank(parts[3]) if len(parts) > 3 else "leader"
    appoint_type = " ".join(parts[4:]) if len(parts) > 4 else "Обзвон"
    now = datetime.datetime.now().isoformat()
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO leaders (user_id, faction_id, rank, appointed_at, appoint_type) "
                "VALUES (?,?,?,?,?)",
                (target_id, faction["id"], rank, now, appoint_type),
            )
        name = await get_mention(message, target_id)
        await message.answer(
            f"✅ {name} appointed as {rank} of «{faction['name']}».\nType: {appoint_type}"
        )
    except Exception as e:
        await message.answer(f"Error (already active?): {e}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/dismiss"))
async def remove_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2:
        await message.answer("Usage: /dismiss @user [reason]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("User not found.")
        return
    reason = parts[2] if len(parts) > 2 else "Not specified"
    now = datetime.datetime.now().isoformat()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (target_id,),
        ).fetchone()
        if not row:
            await message.answer("No active leader with this ID.")
            return
        conn.execute(
            "UPDATE leaders SET is_active=0, removed_at=? WHERE id=?",
            (now, row[0]),
        )
    name = await get_mention(message, target_id)
    await message.answer(f"✅ {name} dismissed. 📝 {reason}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/inactive"))
async def inactive_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 3 or parts[2].lower() not in ("yes", "no", "да", "нет"):
        await message.answer("Usage: /inactive @user [yes|no]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    val = 1 if parts[2].lower() in ("yes", "да") else 0
    with get_db() as conn:
        conn.execute("UPDATE leaders SET inactive=? WHERE user_id=? AND is_active=1",
                     (val, target_id))
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: inactive = {'Yes' if val else 'No'}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/rep "))
async def rep_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Usage: /rep @user [+N|-N]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    delta = parts[2]
    try:
        if delta.startswith("+"):
            v = int(delta[1:])
        elif delta.startswith("-"):
            v = -int(delta[1:])
        else:
            v = int(delta)
    except ValueError:
        await message.answer("Specify +N or -N.")
        return
    with get_db() as conn:
        conn.execute("UPDATE leaders SET extra_rep = extra_rep + ? "
                     "WHERE user_id=? AND is_active=1", (v, target_id))
        row = conn.execute("SELECT extra_rep FROM leaders WHERE user_id=? AND is_active=1",
                           (target_id,)).fetchone()
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: rep = {row[0] if row else 0}")


def _build_card(user_id, user_name, faction, leader_row, v_count, p_count):
    appointed = datetime.datetime.fromisoformat(leader_row["appointed_at"])
    days_on = (datetime.datetime.now() - appointed).days
    removed_at = leader_row["removed_at"]
    removed_str = (
        datetime.datetime.fromisoformat(removed_at).strftime("%d.%m.%Y")
        if removed_at else "—"
    )
    rank_display = "Лидер" if leader_row["rank"] in ("leader", "лидер") else "Зам"
    inactive = "Да" if leader_row["inactive"] else "Нет"
    max_d = faction["max_days"] if faction else 0
    max_str = str(max_d) if max_d else "0"
    return (
        f"🅰️ Лидер фракции\n"
        f"{user_name}\n"
        f"🌍 Сервер: {faction['server'] if faction else '—'}\n"
        f"⭐ Фракция: {faction['name'] if faction else '—'}\n"
        f"🎖️ Должность: {rank_display}\n"
        f"🛌 Неактив: {inactive}\n\n"
        f"📅 Дата назначения: {appointed.strftime('%d.%m.%Y')} [{days_on} д.]\n"
        f"📅 Дата снятия: {removed_str}\n"
        f"⬆️ Дополнительная репутация: {leader_row['extra_rep']}\n"
        f"⌛ Дни на лидерке: {days_on} из {max_str}\n"
        f"📦 Тип назначения: {leader_row['appoint_type']}\n\n"
        f"‼️ Выговоры: {v_count}\n"
        f"⚠️ Предупреждения: {p_count}"
    )


@bp.on.message(text="/card")
async def card_self(message: Message):
    await _send_card(message, message.from_id)


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/card "))
async def card_other(message: Message):
    parts = message.text.split(maxsplit=1)
    target_id = await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0
    if not target_id:
        await message.answer("User not found.")
        return
    await _send_card(message, target_id)


async def _send_card(message: Message, user_id: int):
    with get_db() as conn:
        leader = conn.execute(
            "SELECT * FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (user_id,),
        ).fetchone()
        if not leader:
            await message.answer("This user has no active leader position.")
            return
        faction = conn.execute(
            "SELECT f.*, s.name AS server_name FROM factions f "
            "JOIN servers s ON s.id=f.server_id WHERE f.id=?",
            (leader["faction_id"],),
        ).fetchone()
        if faction:
            faction = dict(faction)
            faction["server"] = faction["server_name"]
        v = conn.execute(
            "SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='v' AND active=1",
            (leader["id"],),
        ).fetchone()[0]
        p = conn.execute(
            "SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype='p' AND active=1",
            (leader["id"],),
        ).fetchone()[0]
    user_name = await get_user_name(message, user_id)
    text = _build_card(user_id, user_name, faction, leader, v, p)
    await message.answer(text)
