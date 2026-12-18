import asyncio
import datetime

from vkbottle.bot import Blueprint, Message

from db import get_db
from handlers.common import (
    command,
    get_display_name,
    get_group_faction_ids,
    get_id_from_arg,
    get_mention,
    get_owner_id,
    has_registered_chats,
    has_role,
    is_owner,
    require_group,
    resolve_faction,
    resolve_reply_target,
    send_long,
    split_faction_prefix,
)

bp = Blueprint("leaders")

RANKS = {"лидер", "leader", "lead", "зам", "deputy", "dep", "zam"}


def _norm_rank(raw: str) -> str:
    return "deputy" if raw.lower() in ("зам", "deputy", "dep", "zam") else "leader"


def _find_server(name_or_id: str):
    """Серверы общие для всех бесед, поэтому ищем по всей таблице."""
    if not name_or_id:
        return None
    raw = str(name_or_id).strip()
    with get_db() as conn:
        if raw.isdigit():
            row = conn.execute(
                "SELECT id, name FROM servers WHERE id=?", (int(raw),)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id, name FROM servers WHERE LOWER(name)=LOWER(?) "
                "ORDER BY id LIMIT 1",
                (raw,),
            ).fetchone()
    return dict(row) if row else None


def _short_chat_id(chat_id: int) -> int:
    return chat_id - 2000000000 if chat_id >= 2000000000 else chat_id


def _group_chat_targets(group_chat_id):
    """Все беседы группы (главная + привязанные)."""
    with get_db() as conn:
        if has_registered_chats() and group_chat_id:
            rows = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE COALESCE(group_chat_id, chat_id)=? OR chat_id=? ORDER BY id",
                (group_chat_id, group_chat_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT name, chat_id FROM chat_targets ORDER BY id"
            ).fetchall()
    return [(r[0], r[1]) for r in rows]


async def _kick_from_group(message: Message, user_id: int, group_chat_id):
    """Кикает пользователя из всех бесед группы. Возвращает (kicked, failed)."""
    kicked, failed = [], []
    for chat_name, chat_id in _group_chat_targets(group_chat_id):
        try:
            await message.ctx_api.messages.remove_chat_user(
                chat_id=_short_chat_id(chat_id), member_id=user_id
            )
            kicked.append(chat_name)
        except Exception:
            failed.append(chat_name)
        await asyncio.sleep(0.4)
    return kicked, failed


# ============================================================
#  Сервера (только владелец)
# ============================================================
@bp.on.message(func=lambda m: command(m, "/server_add"))
async def add_server(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /server_add [название]\nПример: /server_add RU-1")
        return
    name = parts[1].strip()
    try:
        with get_db() as conn:
            existing = conn.execute(
                "SELECT id FROM servers WHERE LOWER(name)=LOWER(?)", (name,)
            ).fetchone()
            if existing:
                await message.answer(
                    f"❌ Сервер «{name}» уже есть в базе (ID: #{existing[0]})."
                )
                return
            conn.execute(
                "INSERT INTO servers (name, group_chat_id) VALUES (?, NULL)",
                (name,),
            )
        await message.answer(
            f"✅ Общий сервер «{name}» добавлен.\n"
            "Он доступен во всех беседах — фракции на нём добавляйте "
            "в нужной беседе через /faction_add."
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка (возможно, такой сервер уже есть): {e}")


@bp.on.message(func=lambda m: command(m, "/server_list"))
async def list_servers(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, name FROM servers ORDER BY id"
        ).fetchall()
    if not rows:
        await message.answer("Серверов пока нет. Добавьте: /server_add [название]")
        return
    text = "🌍 ОБЩИЕ СЕРВЕРА (доступны во всех беседах):\n\n"
    with get_db() as conn:
        for sid, name in rows:
            count = conn.execute(
                "SELECT COUNT(*) FROM factions WHERE server_id=?", (sid,)
            ).fetchone()[0]
            text += f"• #{sid} — {name} (фракций: {count})\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/server_rename"))
async def rename_server(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.answer(
            "Использование: /server_rename [id|название] [новое название]\n"
            "Если в названии есть пробелы — используйте ID сервера."
        )
        return
    server = _find_server(parts[1])
    if not server:
        await message.answer(f"❌ Сервер «{parts[1]}» не найден.")
        return
    new_name = parts[2].strip()
    try:
        with get_db() as conn:
            clash = conn.execute(
                "SELECT id FROM servers WHERE LOWER(name)=LOWER(?) AND id<>?",
                (new_name, server["id"]),
            ).fetchone()
            if clash:
                await message.answer(
                    f"❌ Сервер с названием «{new_name}» уже существует."
                )
                return
            conn.execute(
                "UPDATE servers SET name=? WHERE id=?", (new_name, server["id"])
            )
        await message.answer(f"✅ Сервер «{server['name']}» переименован в «{new_name}».")
    except Exception as e:
        await message.answer(f"❌ Ошибка (возможно, название занято): {e}")


@bp.on.message(func=lambda m: command(m, "/server_remove"))
async def remove_server(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer(
            "Использование: /server_remove [id|название] confirm\n"
            "⚠️ Удалятся все фракции, лидеры, замы и следящие этого сервера."
        )
        return
    if parts[-1].lower() != "confirm":
        await message.answer(
            "⚠️ Подтвердите удаление: добавьте слово confirm в конец.\n"
            f"Пример: {message.text.strip()} confirm"
        )
        return
    server = _find_server(" ".join(parts[1:-1]))
    if not server:
        await message.answer("❌ Сервер не найден.")
        return
    sid = server["id"]
    try:
        with get_db() as conn:
            conn.execute(
                "DELETE FROM punishments WHERE leader_id IN ("
                "SELECT id FROM leaders WHERE faction_id IN ("
                "SELECT id FROM factions WHERE server_id=?))",
                (sid,),
            )
            conn.execute(
                "DELETE FROM leaders WHERE faction_id IN ("
                "SELECT id FROM factions WHERE server_id=?)",
                (sid,),
            )
            conn.execute(
                "DELETE FROM watchers WHERE faction_id IN ("
                "SELECT id FROM factions WHERE server_id=?)",
                (sid,),
            )
            conn.execute("DELETE FROM factions WHERE server_id=?", (sid,))
            conn.execute("DELETE FROM servers WHERE id=?", (sid,))
        await message.answer(
            f"✅ Общий сервер «{server['name']}» и все его данные удалены "
            "во всех беседах."
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка удаления: {e}")


# ============================================================
#  Фракции (только владелец)
# ============================================================
@bp.on.message(func=lambda m: command(m, "/faction_add"))
async def add_faction(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer(
            "Использование: /faction_add [сервер] [название] [макс_дней]\n"
            "Пример: /faction_add 1 Мэрия 30"
        )
        return

    server = _find_server(parts[1])
    if not server:
        await message.answer(
            f"❌ Сервер «{parts[1]}» не найден. Посмотрите /server_list"
        )
        return

    max_days = 0
    if len(parts) > 3 and parts[-1].isdigit():
        max_days = int(parts[-1])
        name = " ".join(parts[2:-1]).strip()
    else:
        name = " ".join(parts[2:]).strip()
    if not name:
        await message.answer("❌ Укажите название фракции.")
        return

    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO factions "
                "(server_id, name, max_days, group_chat_id) "
                "VALUES (?,?,?,?)",
                (server["id"], name, max_days, group_chat_id),
            )
        await message.answer(
            f"✅ Фракция «{name}» добавлена на сервере «{server['name']}» "
            f"(макс. срок: {max_days} дн.)."
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка (возможно, фракция уже есть): {e}")


@bp.on.message(func=lambda m: command(m, "/faction_list"))
async def list_factions(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    with get_db() as conn:
        if has_registered_chats():
            cond = "f.group_chat_id=?"
            params = (group_chat_id or 0,)
        else:
            cond = "f.group_chat_id IS NULL"
            params = ()
        rows = conn.execute(
            "SELECT f.id, f.name, s.name, f.max_days "
            "FROM factions f JOIN servers s ON s.id=f.server_id "
            f"WHERE {cond} ORDER BY f.id",
            params,
        ).fetchall()
    if not rows:
        await message.answer("Фракций пока нет. Добавьте: /faction_add ...")
        return
    text = "⭐ СПИСОК ФРАКЦИЙ:\n\n"
    for fid, fname, sname, max_d in rows:
        text += f"• #{fid} — {fname} ({sname}, макс. {max_d} дн.)\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/faction_remove"))
async def remove_faction(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("Использование: /faction_remove [id|название] confirm")
        return
    if parts[-1].lower() != "confirm":
        await message.answer(
            "⚠️ Подтвердите удаление: добавьте слово confirm в конец.\n"
            f"Пример: {message.text.strip()} confirm"
        )
        return
    faction = resolve_faction(" ".join(parts[1:-1]), group_chat_id)
    if not faction:
        await message.answer("❌ Фракция не найдена.")
        return
    fid = faction["id"]
    try:
        with get_db() as conn:
            conn.execute(
                "DELETE FROM punishments WHERE leader_id IN ("
                "SELECT id FROM leaders WHERE faction_id=?)",
                (fid,),
            )
            conn.execute("DELETE FROM leaders WHERE faction_id=?", (fid,))
            conn.execute("DELETE FROM watchers WHERE faction_id=?", (fid,))
            conn.execute("DELETE FROM factions WHERE id=?", (fid,))
        await message.answer(f"✅ Фракция «{faction['name']}» и все её данные удалены.")
    except Exception as e:
        await message.answer(f"❌ Ошибка удаления: {e}")


# ============================================================
#  Лидеры и замы (доступ 1+)
# ============================================================
@bp.on.message(func=lambda m: command(m, "/appoint"))
async def appoint_leader(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return

    parts = message.text.split()
    if len(parts) < 2:
        await message.answer(
            "Использование: /appoint [@user|ответ] [фракция] [leader|deputy] [тип]\n"
            "Пример: /appoint @id123 Мэрия leader Обзвон"
        )
        return

    rest = parts[1:]
    target_id = await get_id_from_arg(message, rest[0]) if rest else 0
    if target_id:
        rest = rest[1:]
    else:
        target_id = resolve_reply_target(message)

    if not target_id:
        await message.answer(
            "❌ Пользователь не найден. Укажите @user, ссылку, ID "
            "или ответьте на сообщение."
        )
        return
    if not rest:
        await message.answer("❌ Укажите фракцию и должность.")
        return

    rank_idx = None
    for i, token in enumerate(rest):
        if token.lower() in RANKS:
            rank_idx = i
            break

    if rank_idx is not None:
        faction_name = " ".join(rest[:rank_idx]).strip()
        rank = _norm_rank(rest[rank_idx])
        appoint_type = " ".join(rest[rank_idx + 1:]).strip() or "Обзвон"
        faction = resolve_faction(faction_name, group_chat_id) if faction_name else None
    else:
        faction, used = split_faction_prefix(rest, group_chat_id)
        rank = "leader"
        appoint_type = " ".join(rest[used:]).strip() or "Обзвон"

    if not faction:
        await message.answer("❌ Фракция не найдена. Проверьте /faction_list")
        return

    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO leaders "
                "(user_id, faction_id, rank, appointed_at, appoint_type) "
                "VALUES (?,?,?,?,?)",
                (
                    target_id,
                    faction["id"],
                    rank,
                    datetime.datetime.now().isoformat(),
                    appoint_type,
                ),
            )
    except Exception as e:
        await message.answer(
            f"❌ Ошибка (возможно, у пользователя уже есть эта должность): {e}"
        )
        return

    name = await get_mention(message, target_id, message.chat_id)
    rank_text = "Лидер" if rank == "leader" else "Зам"
    await message.answer(
        f"✅ {name} назначен: {rank_text} фракции «{faction['name']}».\n"
        f"📦 Тип назначения: {appoint_type}"
    )


@bp.on.message(func=lambda m: command(m, "/dismiss"))
async def dismiss_leader(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return

    parts = message.text.split()
    rest = parts[1:]
    target_id = await get_id_from_arg(message, rest[0]) if rest else 0
    if target_id:
        rest = rest[1:]
    else:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer(
            "Использование: /dismiss [@user|ответ|ссылка] [фракция] [причина]\n"
            "Без фракции снимаются все должности пользователя в этой группе."
        )
        return
    if target_id == message.from_id:
        await message.answer("❌ Нельзя снять с должности самого себя.")
        return

    faction, used = split_faction_prefix(rest, group_chat_id)
    reason = " ".join(rest[used:]).strip() or "Не указана"
    now_dt = datetime.datetime.now()
    now = now_dt.isoformat()
    group_faction_ids = get_group_faction_ids(group_chat_id)

    with get_db() as conn:
        if faction:
            rows = conn.execute(
                "SELECT id FROM leaders WHERE user_id=? AND faction_id=? AND is_active=1",
                (target_id, faction["id"]),
            ).fetchall()
        else:
            if not group_faction_ids:
                await message.answer("❌ В этой группе нет фракций.")
                return
            placeholders = ",".join("?" * len(group_faction_ids))
            rows = conn.execute(
                f"SELECT id FROM leaders WHERE user_id=? AND is_active=1 "
                f"AND faction_id IN ({placeholders})",
                (target_id, *group_faction_ids),
            ).fetchall()

        if not rows:
            await message.answer("ℹ️ У пользователя нет активных должностей в этой группе.")
            return

        ids = [r[0] for r in rows]
        placeholders = ",".join("?" * len(ids))
        conn.execute(
            f"UPDATE leaders SET is_active=0, removed_at=?, removed_reason=?, "
            f"removed_by=?, inactive=0, inactive_until=NULL "
            f"WHERE id IN ({placeholders})",
            (now, reason, message.from_id, *ids),
        )

        # Остались ли у человека ещё должности в этой группе?
        remaining = 0
        if group_faction_ids:
            placeholders = ",".join("?" * len(group_faction_ids))
            remaining = conn.execute(
                f"SELECT COUNT(*) FROM leaders WHERE user_id=? AND is_active=1 "
                f"AND faction_id IN ({placeholders})",
                (target_id, *group_faction_ids),
            ).fetchone()[0]

    name = await get_mention(message, target_id, message.chat_id)
    where = f" (фракция «{faction['name']}»)" if faction else ""
    await message.answer(
        f"✅ {name} снят с должности{where}. Снято позиций: {len(ids)}.\n"
        f"📅 Дата снятия: {now_dt.strftime('%d.%m.%Y')}\n"
        f"📝 Причина: {reason}"
    )

    if remaining > 0:
        await message.answer(
            f"ℹ️ У пользователя остались активные должности в этой группе "
            f"({remaining}) — кик не выполняется."
        )
        return
    if target_id == get_owner_id():
        return

    kicked, failed = await _kick_from_group(message, target_id, group_chat_id)
    report = ""
    if kicked:
        report += "👢 Кикнут из бесед: " + ", ".join(kicked) + "\n"
    if failed:
        report += (
            "⚠️ Не удалось кикнуть из: " + ", ".join(failed)
            + " (бот не админ в беседе или пользователь — создатель беседы)."
        )
    if report:
        await message.answer(report)


@bp.on.message(func=lambda m: command(m, "/dismissall"))
async def dismiss_all(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return

    parts = message.text.split()
    rest = parts[1:]
    faction, used = split_faction_prefix(rest, group_chat_id)
    reason = " ".join(rest[used:]).strip() or "Не указана"
    now_dt = datetime.datetime.now()
    now = now_dt.isoformat()
    group_faction_ids = get_group_faction_ids(group_chat_id)

    with get_db() as conn:
        if faction:
            faction_ids = [faction["id"]]
            place = f"«{faction['name']}»"
        else:
            faction_ids = group_faction_ids
            place = "всем фракциям группы"
        if not faction_ids:
            await message.answer("❌ В этой группе нет фракций.")
            return
        placeholders = ",".join("?" * len(faction_ids))
        rows = conn.execute(
            f"SELECT id, user_id FROM leaders WHERE is_active=1 "
            f"AND faction_id IN ({placeholders})",
            (*faction_ids,),
        ).fetchall()
        skipped_self = any(r[1] == message.from_id for r in rows)
        rows = [r for r in rows if r[1] != message.from_id]
        if not rows:
            if skipped_self:
                await message.answer(
                    "ℹ️ Снять самого себя нельзя, других активных лидеров/замов нет."
                )
            else:
                await message.answer("ℹ️ Нет активных лидеров/замов для снятия.")
            return
        ids = [r[0] for r in rows]
        user_ids = sorted({r[1] for r in rows})
        placeholders = ",".join("?" * len(ids))
        conn.execute(
            f"UPDATE leaders SET is_active=0, removed_at=?, removed_reason=?, "
            f"removed_by=?, inactive=0, inactive_until=NULL "
            f"WHERE id IN ({placeholders})",
            (now, reason, message.from_id, *ids),
        )
        # После снятия проверяем, остались ли у кого-то ещё должности в группе.
        still_active = set()
        if group_faction_ids:
            ph = ",".join("?" * len(group_faction_ids))
            still_active = {
                r[0]
                for r in conn.execute(
                    f"SELECT DISTINCT user_id FROM leaders WHERE is_active=1 "
                    f"AND faction_id IN ({ph})",
                    (*group_faction_ids,),
                ).fetchall()
            }

    owner_id = get_owner_id()
    to_kick = [
        uid for uid in user_ids if uid not in still_active and uid != owner_id
    ]

    await message.answer(
        f"✅ Сняты все должности ({place}). Всего снято: {len(ids)}.\n"
        f"📅 Дата снятия: {now_dt.strftime('%d.%m.%Y')}\n"
        f"📝 Причина: {reason}"
        + ("\nℹ️ Вы сами не сняты: нельзя снять самого себя." if skipped_self else "")
    )

    kicked_total, failed_total = [], []
    for uid in to_kick:
        k, f = await _kick_from_group(message, uid, group_chat_id)
        kicked_total.extend(k)
        failed_total.extend(f)
        await asyncio.sleep(0.4)

    report = ""
    if kicked_total:
        report += "👢 Кикнуты из бесед (успешно).\n"
    if failed_total:
        report += (
            "⚠️ Не удалось кикнуть из части бесед: "
            + ", ".join(sorted(set(failed_total)))
            + " (бот не админ в этих беседах)."
        )
    if report:
        await message.answer(report)


@bp.on.message(func=lambda m: command(m, "/leaders"))
async def list_leaders(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    with get_db() as conn:
        if has_registered_chats():
            rows = conn.execute(
                "SELECT l.user_id, l.rank, f.name, s.name "
                "FROM leaders l JOIN factions f ON f.id=l.faction_id "
                "JOIN servers s ON s.id=f.server_id "
                "WHERE l.is_active=1 AND f.group_chat_id=? "
                "ORDER BY f.id, l.rank",
                (group_chat_id or 0,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT l.user_id, l.rank, f.name, s.name "
                "FROM leaders l JOIN factions f ON f.id=l.faction_id "
                "JOIN servers s ON s.id=f.server_id "
                "WHERE l.is_active=1 AND f.group_chat_id IS NULL "
                "ORDER BY f.id, l.rank"
            ).fetchall()
    if not rows:
        await message.answer("Список лидеров пуст.")
        return
    text = "🅰️ АКТИВНЫЕ ЛИДЕРЫ И ЗАМЫ:\n"
    current = None
    for user_id, rank, fname, sname in rows:
        if current != fname:
            text += f"\n🔹 {fname} ({sname}):\n"
            current = fname
        mention = await get_mention(message, user_id, message.chat_id)
        role_text = "Лидер" if rank == "leader" else "Зам"
        text += f"  • {role_text}: {mention}\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/zams"))
async def list_zams(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    with get_db() as conn:
        if has_registered_chats():
            rows = conn.execute(
                "SELECT l.user_id, f.name, s.name "
                "FROM leaders l JOIN factions f ON f.id=l.faction_id "
                "JOIN servers s ON s.id=f.server_id "
                "WHERE l.is_active=1 AND l.rank='deputy' AND f.group_chat_id=? "
                "ORDER BY f.id",
                (group_chat_id or 0,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT l.user_id, f.name, s.name "
                "FROM leaders l JOIN factions f ON f.id=l.faction_id "
                "JOIN servers s ON s.id=f.server_id "
                "WHERE l.is_active=1 AND l.rank='deputy' "
                "AND f.group_chat_id IS NULL ORDER BY f.id"
            ).fetchall()
    if not rows:
        await message.answer("Список замов пуст.")
        return
    text = "🎖️ АКТИВНЫЕ ЗАМЫ:\n"
    current = None
    for user_id, fname, sname in rows:
        if current != fname:
            text += f"\n🔹 {fname} ({sname}):\n"
            current = fname
        mention = await get_mention(message, user_id, message.chat_id)
        text += f"  • {mention}\n"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/inactive"))
async def inactive_cmd(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return
    parts = message.text.split()
    if len(parts) < 2 or parts[-1].lower() not in ("yes", "no", "да", "нет"):
        await message.answer("Использование: /inactive [@user|ответ] [да|нет]")
        return

    value = 1 if parts[-1].lower() in ("yes", "да") else 0
    tokens = parts[1:-1]
    target_id = await get_id_from_arg(message, tokens[0]) if tokens else 0
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer("❌ Пользователь не найден.")
        return

    faction_ids = get_group_faction_ids(group_chat_id)
    if not faction_ids:
        await message.answer("❌ В этой группе нет фракций.")
        return
    placeholders = ",".join("?" * len(faction_ids))
    with get_db() as conn:
        if value:
            cur = conn.execute(
                f"UPDATE leaders SET inactive=1 WHERE user_id=? AND is_active=1 "
                f"AND faction_id IN ({placeholders})",
                (target_id, *faction_ids),
            )
        else:
            cur = conn.execute(
                f"UPDATE leaders SET inactive=0, inactive_until=NULL "
                f"WHERE user_id=? AND is_active=1 "
                f"AND faction_id IN ({placeholders})",
                (target_id, *faction_ids),
            )
        count = cur.rowcount

    if not count:
        await message.answer("ℹ️ У пользователя нет активных должностей.")
        return
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(
        f"{name}: неактив = {'Да' if value else 'Нет'} (позиций: {count})."
    )


@bp.on.message(func=lambda m: command(m, "/rep"))
async def rep_cmd(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return
    parts = message.text.split()
    if len(parts) < 2:
        await message.answer("Использование: /rep [@user|ответ] [+N|-N]")
        return

    delta_raw = parts[-1]
    try:
        if delta_raw.startswith("+"):
            delta = int(delta_raw[1:])
        elif delta_raw.startswith("-"):
            delta = -int(delta_raw[1:])
        else:
            delta = int(delta_raw)
    except ValueError:
        await message.answer("Укажите число: /rep @user +5 или /rep @user -5")
        return

    tokens = parts[1:-1]
    target_id = await get_id_from_arg(message, tokens[0]) if tokens else 0
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        await message.answer("❌ Пользователь не найден.")
        return
    if target_id == message.from_id:
        await message.answer("❌ Нельзя менять репутацию самому себе.")
        return

    faction_ids = get_group_faction_ids(group_chat_id)
    if not faction_ids:
        await message.answer("❌ В этой группе нет фракций.")
        return
    placeholders = ",".join("?" * len(faction_ids))
    with get_db() as conn:
        conn.execute(
            f"UPDATE leaders SET extra_rep = extra_rep + ? "
            f"WHERE user_id=? AND is_active=1 AND faction_id IN ({placeholders})",
            (delta, target_id, *faction_ids),
        )
        row = conn.execute(
            f"SELECT COALESCE(SUM(extra_rep), 0) FROM leaders "
            f"WHERE user_id=? AND is_active=1 AND faction_id IN ({placeholders})",
            (target_id, *faction_ids),
        ).fetchone()
    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(
        f"{name}: репутация изменена на {delta:+d}. Сумма: {row[0]}."
    )


# ============================================================
#  Карточка лидера
# ============================================================
def _build_card(user_name, faction, leader_row, v_count, p_count, removed_by_name=None):
    now = datetime.datetime.now()
    appointed = datetime.datetime.fromisoformat(leader_row["appointed_at"])
    days_on = max((now - appointed).days, 0)
    removed_at = leader_row["removed_at"]
    is_active = bool(leader_row["is_active"])
    removed_str = (
        datetime.datetime.fromisoformat(removed_at).strftime("%d.%m.%Y")
        if removed_at else "—"
    )
    rank_display = "Лидер" if leader_row["rank"] in ("leader", "лидер") else "Зам"
    inactive_flag = bool(leader_row["inactive"])
    inactive = "Да" if inactive_flag else "Нет"
    try:
        inactive_until = leader_row["inactive_until"]
    except (KeyError, IndexError):
        inactive_until = None
    if inactive_flag and inactive_until:
        try:
            until_dt = datetime.date.fromisoformat(str(inactive_until)[:10])
            delta_days = (until_dt - now.date()).days
            when = f"до {until_dt.strftime('%d.%m.%Y')}"
            if delta_days > 0:
                when += f", вернётся через {delta_days} дн."
            elif delta_days == 0:
                when += ", вернётся сегодня"
            else:
                when += f", срок прошёл ({abs(delta_days)} дн. назад)"
            inactive = f"Да ({when})"
        except ValueError:
            pass
    max_d = faction["max_days"] if faction else 0
    max_str = str(max_d) if max_d else "0"

    if max_d and int(max_d) > 0:
        planned_dt = appointed + datetime.timedelta(days=int(max_d))
        planned_str = planned_dt.strftime("%d.%m.%Y")
        days_left = (planned_dt.date() - now.date()).days
        if not is_active:
            days_left_str = "— (снят)"
        elif days_left > 0:
            days_left_str = f"осталось {days_left} дн."
        elif days_left == 0:
            days_left_str = "срок истекает сегодня"
        else:
            days_left_str = f"просрочено на {abs(days_left)} дн."
    else:
        planned_str = "не ограничена"
        days_left_str = "—" if is_active else "— (снят)"

    status = "Активен" if is_active else "Снят"
    removed_reason = None
    removed_by = None
    try:
        removed_reason = leader_row["removed_reason"]
        removed_by = leader_row["removed_by"]
    except (KeyError, IndexError):
        pass
    removed_extra = ""
    if not is_active:
        removed_extra = (
            f"\n📝 Причина снятия: {removed_reason or 'Не указана'}"
        )
        if removed_by:
            removed_extra += (
                f"\n👤 Снял: {removed_by_name or ('id' + str(removed_by))}"
            )
    return (
        f"🅰️ Лидер фракции\n"
        f"{user_name}\n"
        f"🌍 Сервер: {faction['server'] if faction else '—'}\n"
        f"⭐ Фракция: {faction['name'] if faction else '—'}\n"
        f"🎖️ Должность: {rank_display}\n"
        f"📌 Статус: {status}\n"
        f"🛌 Неактив: {inactive}\n\n"
        f"📅 Дата назначения: {appointed.strftime('%d.%m.%Y')} [{days_on} д.]\n"
        f"📅 Плановая дата снятия: {planned_str}\n"
        f"⌛ До снятия: {days_left_str}\n"
        f"📅 Фактическая дата снятия: {removed_str}"
        f"{removed_extra}\n"
        f"⬆️ Дополнительная репутация: {leader_row['extra_rep']}\n"
        f"⌛ Дни на лидерке: {days_on} из {max_str}\n"
        f"📦 Тип назначения: {leader_row['appoint_type']}\n\n"
        f"‼️ Выговоры: {v_count}\n"
        f"⚠️ Предупреждения: {p_count}"
    )


@bp.on.message(func=lambda m: command(m, "/card"))
async def card_handler(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    parts = message.text.split()
    target_id = await get_id_from_arg(message, parts[1]) if len(parts) > 1 else 0
    if not target_id:
        target_id = resolve_reply_target(message)
    if not target_id:
        target_id = message.from_id
    await _send_card(message, target_id, group_chat_id)


async def _send_card(message: Message, user_id: int, group_chat_id):
    with get_db() as conn:
        if has_registered_chats():
            cond = "f.group_chat_id=?"
            params = (group_chat_id or 0,)
        else:
            cond = "f.group_chat_id IS NULL"
            params = ()
        # Активная должность в приоритете (лидер важнее зама);
        # если активных нет — показываем последнюю снятую.
        leader = conn.execute(
            "SELECT l.* FROM leaders l JOIN factions f ON f.id=l.faction_id "
            f"WHERE l.user_id=? AND {cond} "
            "ORDER BY l.is_active DESC, "
            "CASE WHEN l.rank='leader' THEN 0 ELSE 1 END, l.id DESC LIMIT 1",
            (user_id, *params),
        ).fetchone()
        if not leader:
            await message.answer("ℹ️ У этого пользователя нет должностей в этой группе.")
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
            "SELECT COUNT(*) FROM punishments "
            "WHERE leader_id=? AND ptype='v' AND active=1",
            (leader["id"],),
        ).fetchone()[0]
        p = conn.execute(
            "SELECT COUNT(*) FROM punishments "
            "WHERE leader_id=? AND ptype='p' AND active=1",
            (leader["id"],),
        ).fetchone()[0]

    user_name = await get_display_name(message, user_id, message.chat_id)
    removed_by_name = None
    try:
        removed_by = leader["removed_by"]
    except (KeyError, IndexError):
        removed_by = None
    if removed_by:
        try:
            removed_by_name = await get_mention(
                message, int(removed_by), message.chat_id
            )
        except Exception:
            removed_by_name = f"id{removed_by}"
    text = _build_card(user_name, faction, leader, v, p, removed_by_name)
    await message.answer(text)
