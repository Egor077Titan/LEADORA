import datetime
from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db
from handlers.common import (
    get_id_from_arg, get_mention, get_user_name, has_role, resolve_faction,
)

bp = Blueprint("leaders")


# ---------- Серверы ----------

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/сервер добавить"))
async def add_server(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Только владелец.")
        return
    name = message.text.split(maxsplit=2)
    if len(name) < 3:
        await message.answer("Использование: /сервер добавить [имя]")
        return
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO servers (name) VALUES (?)", (name[2].strip(),))
        await message.answer(f"✅ Сервер «{name[2].strip()}» добавлен.")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


# ---------- Фракции ----------

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/фракция добавить"))
async def add_faction(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    # /фракция добавить server_id name [max_days]
    if len(parts) < 4 or not parts[2].isdigit():
        await message.answer("Использование: /фракция добавить [server_id] [имя] [max_days]")
        return
    server_id = int(parts[2])
    max_days = 0
    if parts[-1].isdigit():
        max_days = int(parts[-1])
        name = " ".join(parts[3:-1])
    else:
        name = " ".join(parts[3:])
    if not name:
        await message.answer("Укажите имя фракции.")
        return
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO factions (server_id, name, max_days) VALUES (?,?,?)",
                (server_id, name, max_days),
            )
        await message.answer(f"✅ Фракция «{name}» добавлена (max_days={max_days}).")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")


@bp.on.message(text="/фракция список")
async def list_factions(message: Message):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT f.id, f.name, s.name, f.max_days "
            "FROM factions f JOIN servers s ON s.id=f.server_id ORDER BY f.id"
        ).fetchall()
    if not rows:
        await message.answer("Фракций нет.")
        return
    text = "🌍 Фракции:\n\n"
    for fid, fname, sname, max_d in rows:
        text += f"• #{fid} — {fname} ({sname}, max {max_d} д.)\n"
    await message.answer(text)


# ---------- Назначение / снятие ----------

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/назначить"))
async def appoint_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    # /назначить @user faction [лидер|зам] [тип...]
    if len(parts) < 3:
        await message.answer("Использование: /назначить @user [фракция] [лидер|зам] [тип]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Пользователь не найден.")
        return
    faction = resolve_faction(parts[2])
    if not faction:
        await message.answer("Фракция не найдена.")
        return
    rank = parts[3] if len(parts) > 3 else "лидер"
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
            f"✅ {name} назначен {rank} фракции «{faction['name']}».\nТип: {appoint_type}"
        )
    except Exception as e:
        await message.answer(f"Ошибка (возможно, уже активен): {e}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/снять "))
async def remove_leader(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2:
        await message.answer("Использование: /снять @user [причина]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("Не найден.")
        return
    reason = parts[2] if len(parts) > 2 else "Не указана"
    now = datetime.datetime.now().isoformat()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (target_id,),
        ).fetchone()
        if not row:
            await message.answer("Активного лидера с таким ID нет.")
            return
        conn.execute(
            "UPDATE leaders SET is_active=0, removed_at=? WHERE id=?",
            (now, row[0]),
        )
    name = await get_mention(message, target_id)
    await message.answer(f"✅ {name} снят. 📝 {reason}")


# ---------- Неактив / репа ----------

@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/неактив"))
async def inactive_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 3 or parts[2].lower() not in ("да", "нет"):
        await message.answer("Использование: /неактив @user [да|нет]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    val = 1 if parts[2].lower() == "да" else 0
    with get_db() as conn:
        conn.execute("UPDATE leaders SET inactive=? WHERE user_id=? AND is_active=1",
                     (val, target_id))
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: неактив = {'Да' if val else 'Нет'}")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/репа"))
async def rep_cmd(message: Message):
    if not await has_role(message, 2):
        await message.answer("Нет прав.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Использование: /репа @user [+N|-N]")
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
        await message.answer("Укажите +N или -N.")
        return
    with get_db() as conn:
        conn.execute("UPDATE leaders SET extra_rep = extra_rep + ? "
                     "WHERE user_id=? AND is_active=1", (v, target_id))
        row = conn.execute("SELECT extra_rep FROM leaders WHERE user_id=? AND is_active=1",
                           (target_id,)).fetchone()
    name = await get_mention(message, target_id)
    await message.answer(f"{name}: репа = {row[0] if row else 0}")


# ---------- Карточка лидера ----------

def _build_card(user_id, user_name, faction, leader_row, v_count, p_count):
    appointed = datetime.datetime.fromisoformat(leader_row["appointed_at"])
    days_on = (datetime.datetime.now() - appointed).days
    removed_at = leader_row["removed_at"]
    removed_str = (
        datetime.datetime.fromisoformat(removed_at).strftime("%d.%m.%Y")
        if removed_at else "—"
    )
    rank = "Лидер" if leader_row["rank"] == "лидер" else "Зам"
    inactive = "Да" if leader_row["inactive"] else "Нет"
    max_d = faction["max_days"] if faction else 0
    max_str = str(max_d) if max_d else "0"
    return (
        f"🅰️ Лидер фракции\n"
        f"{user_name}\n"
        f"🌍 Сервер: {faction['server'] if faction else '—'}\n"
        f"⭐ Фракция: {faction['name'] if faction else '—'}\n"
        f"🎖️ Должность: {rank}\n"
        f"🛌 Неактив: {inactive}\n\n"
        f"📅 Дата назначения: {appointed.strftime('%d.%m.%Y')} [{days_on} д.]\n"
        f"📅 Дата снятия: {removed_str}\n"
        f"⬆️ Дополнительная репутация: {leader_row['extra_rep']}\n"
        f"⌛ Дни на лидерке: {days_on} из {max_str}\n"
        f"📦 Тип назначения: {leader_row['appoint_type']}\n\n"
        f"‼️ Выговоры: {v_count}\n"
        f"⚠️ Предупреждения: {p_count}"
    )


@bp.on.message(text="/карточка")
async def card_self(message: Message):
    await _send_card(message, message.from_id)


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/карточка "))
async def card_other(message: Message):
    parts = message.text.split(maxsplit=1)
    target_id = await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0
    if not target_id:
        await message.answer("Пользователь не найден.")
        return
    await _send_card(message, target_id)


async def _send_card(message: Message, user_id: int):
    with get_db() as conn:
        leader = conn.execute(
            "SELECT * FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (user_id,),
        ).fetchone()
        if not leader:
            await message.answer("У пользователя нет активной лидерки.")
            return
        faction = conn.execute(
            "SELECT f.*, s.name AS server_name FROM factions f "
            "JOIN servers s ON s.id=f.server_id WHERE f.id=?",
            (leader["faction_id"],),
        ).fetchone()
        if faction:
            faction = dict(faction)
            faction["server"] = faction["server_name"]
            faction["name"] = faction["name"]
            faction["max_days"] = faction["max_days"]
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
