import datetime

from vkbottle.bot import Blueprint, Message

from db import get_db
from handlers.common import (
    command,
    get_group_faction_ids,
    get_mention,
    get_user_name,
    has_role,
    require_group,
    resolve_faction,
    send_long,
    split_faction_prefix,
    split_target,
)

bp = Blueprint("social")


# ============================================================
#  Наказания лидерам
# ============================================================
async def _apply_punishment(message: Message, ptype: str, add: bool, cmd: str):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(f"Использование: {cmd} [@user|ответ] [причина]")
        return
    reason = " ".join(rest).strip() or "Не указана"

    faction_ids = get_group_faction_ids(group_id)
    if not faction_ids:
        await message.answer("❌ В этой группе нет фракций.")
        return
    placeholders = ",".join("?" * len(faction_ids))

    with get_db() as conn:
        leader = conn.execute(
            f"SELECT l.id FROM leaders l "
            f"WHERE l.user_id=? AND l.is_active=1 "
            f"AND l.faction_id IN ({placeholders}) "
            f"ORDER BY l.id DESC LIMIT 1",
            (target_id, *faction_ids),
        ).fetchone()
        if not leader:
            await message.answer("ℹ️ У пользователя нет активной лидерки в этой группе.")
            return
        leader_id = leader[0]

        if add:
            conn.execute(
                "INSERT INTO punishments "
                "(leader_id, ptype, reason, issued_by, issued_at) "
                "VALUES (?,?,?,?,?)",
                (
                    leader_id,
                    ptype,
                    reason,
                    message.from_id,
                    datetime.datetime.now().isoformat(),
                ),
            )
        else:
            row = conn.execute(
                "SELECT id FROM punishments "
                "WHERE leader_id=? AND ptype=? AND active=1 "
                "ORDER BY id DESC LIMIT 1",
                (leader_id, ptype),
            ).fetchone()
            if not row:
                await message.answer("ℹ️ У лидера нет активных наказаний этого типа.")
                return
            conn.execute("UPDATE punishments SET active=0 WHERE id=?", (row[0],))

        count = conn.execute(
            "SELECT COUNT(*) FROM punishments "
            "WHERE leader_id=? AND ptype=? AND active=1",
            (leader_id, ptype),
        ).fetchone()[0]

    name = await get_mention(message, target_id, message.chat_id)
    label = {"v": "выговор", "p": "предупреждение"}[ptype]
    sign = "+" if add else "−"
    await message.answer(
        f"{name}: {sign}1 {label}. Всего активных: {count}.\n📝 Причина: {reason}"
    )


@bp.on.message(func=lambda m: command(m, "/reprimand"))
async def add_reprimand(message: Message):
    await _apply_punishment(message, "v", True, "/reprimand")


@bp.on.message(func=lambda m: command(m, "/notice"))
async def add_notice(message: Message):
    await _apply_punishment(message, "p", True, "/notice")


@bp.on.message(func=lambda m: command(m, "/unreprimand"))
async def remove_reprimand(message: Message):
    await _apply_punishment(message, "v", False, "/unreprimand")


@bp.on.message(func=lambda m: command(m, "/unnotice"))
async def remove_notice(message: Message):
    await _apply_punishment(message, "p", False, "/unnotice")


# ============================================================
#  Следящие
# ============================================================
@bp.on.message(func=lambda m: command(m, "/watcher_add"))
async def add_watcher(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(
            "Использование: /watcher_add [@user|ответ] [фракция]"
        )
        return
    faction, used = split_faction_prefix(rest, group_id)
    if not faction:
        await message.answer(
            "❌ Укажите фракцию. Пример: /watcher_add @user Мэрия"
        )
        return

    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO watchers (user_id, faction_id, added_by, added_at) "
                "VALUES (?,?,?,?)",
                (
                    target_id,
                    faction["id"],
                    message.from_id,
                    datetime.datetime.now().isoformat(),
                ),
            )
        name = await get_mention(message, target_id, message.chat_id)
        await message.answer(
            f"✅ {name} теперь следящий за фракцией «{faction['name']}»."
        )
    except Exception:
        await message.answer("ℹ️ Этот пользователь уже следящий за данной фракцией.")


@bp.on.message(func=lambda m: command(m, "/watcher_remove"))
async def remove_watcher(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(
            "Использование: /watcher_remove [@user|ответ] [фракция]\n"
            "Без фракции снимаются все следящие должности пользователя в группе."
        )
        return

    faction, _used = split_faction_prefix(rest, group_id)
    with get_db() as conn:
        if faction:
            conn.execute(
                "DELETE FROM watchers WHERE user_id=? AND faction_id=?",
                (target_id, faction["id"]),
            )
            where = f" с фракции «{faction['name']}»"
        else:
            faction_ids = get_group_faction_ids(group_id)
            if not faction_ids:
                await message.answer("❌ В этой группе нет фракций.")
                return
            placeholders = ",".join("?" * len(faction_ids))
            conn.execute(
                f"DELETE FROM watchers WHERE user_id=? "
                f"AND faction_id IN ({placeholders})",
                (target_id, *faction_ids),
            )
            where = " со всех фракций группы"

    name = await get_mention(message, target_id, message.chat_id)
    await message.answer(f"✅ {name} снят{where}.")


@bp.on.message(func=lambda m: command(m, "/watchers"))
async def list_watchers(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    with get_db() as conn:
        rows = conn.execute(
            "SELECT w.user_id, f.name, f.id "
            "FROM watchers w JOIN factions f ON f.id = w.faction_id "
            "WHERE COALESCE(f.group_id, 0)=? "
            "ORDER BY f.id, w.user_id",
            (group_id or 0,),
        ).fetchall()
    if not rows:
        await message.answer("Следящих пока нет.")
        return
    text = "👁️ СПИСОК СЛЕДЯЩИХ:\n"
    current = None
    for user_id, fname, fid in rows:
        if fid != current:
            text += f"\n🔹 {fname}:\n"
            current = fid
        mention = await get_mention(message, user_id, message.chat_id)
        text += f"  • {mention}\n"
    await send_long(message, text)


# ============================================================
#  Беседы и инвайты
# ============================================================
async def _get_targets(group_id, names):
    """Возвращает (найденные[(name, chat_id)], ненайденные[names])."""
    found = []
    missing = []
    with get_db() as conn:
        all_mode = any(n.lower() == "all" for n in names)
        if all_mode:
            rows = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE COALESCE(group_id, 0)=? ORDER BY id",
                (group_id or 0,),
            ).fetchall()
            return [(r[0], r[1]) for r in rows], []

        for name in names:
            row = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE LOWER(name)=LOWER(?) AND COALESCE(group_id, 0)=?",
                (name, group_id or 0),
            ).fetchone()
            if row:
                found.append((row[0], row[1]))
            else:
                missing.append(name)
    return found, missing


@bp.on.message(func=lambda m: command(m, "/conf_add"))
async def add_chat_target(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not message.chat_id:
        await message.answer("Эту команду нужно писать прямо в той беседе, которую добавляете.")
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Использование: /conf_add [название]\nПример: /conf_add Main"
        )
        return
    name = parts[1].strip()

    try:
        with get_db() as conn:
            existing = conn.execute(
                "SELECT id, name FROM chat_targets "
                "WHERE chat_id=? AND COALESCE(group_id, 0)=?",
                (message.chat_id, group_id or 0),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE chat_targets SET name=? WHERE id=?",
                    (name, existing[0]),
                )
                await message.answer(
                    f"✅ Беседа переименована: «{existing[1]}» → «{name}» "
                    f"(chat_id={message.chat_id})."
                )
            else:
                conn.execute(
                    "INSERT INTO chat_targets (name, chat_id, group_id) "
                    "VALUES (?,?,?)",
                    (name, message.chat_id, group_id),
                )
                await message.answer(
                    f"✅ Беседа «{name}» зарегистрирована (chat_id={message.chat_id})."
                )
    except Exception as e:
        await message.answer(
            f"❌ Ошибка (возможно, беседа с таким названием уже есть): {e}"
        )


@bp.on.message(func=lambda m: command(m, "/conf_list"))
async def list_chat_targets(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    with get_db() as conn:
        rows = conn.execute(
            "SELECT name, chat_id FROM chat_targets "
            "WHERE COALESCE(group_id, 0)=? ORDER BY name",
            (group_id or 0,),
        ).fetchall()
    if not rows:
        await message.answer(
            "Нет зарегистрированных бесед.\n"
            "Зайдите в нужную беседу и выполните /conf_add [название]."
        )
        return
    text = "📨 БЕСЕДЫ ТЕКУЩЕЙ ГРУППЫ:\n\n"
    for name, chat_id in rows:
        text += f"• {name} (chat_id={chat_id})\n"
    text += "\nИнвайт: /invite @user Название1 Название2"
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/conf_del"))
async def delete_chat_target(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: /conf_del [название]")
        return
    name = parts[1].strip()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM chat_targets "
            "WHERE LOWER(name)=LOWER(?) AND COALESCE(group_id, 0)=?",
            (name, group_id or 0),
        ).fetchone()
        if not row:
            await message.answer(f"❌ Беседа «{name}» не найдена.")
            return
        conn.execute("DELETE FROM chat_targets WHERE id=?", (row[0],))
    await message.answer(f"✅ Беседа «{name}» удалена из списка инвайтов.")


@bp.on.message(func=lambda m: command(m, "/invite"))
async def invite_user(message: Message):
    group_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(
            "Использование: /invite [@user|ответ|пересылка] [беседа1] [беседа2] ...\n"
            "Пример: /invite @user Main Recruit\n"
            "Во все беседы группы: /invite @user all"
        )
        return

    names = []
    for token in rest:
        for piece in token.split(","):
            piece = piece.strip()
            if piece:
                names.append(piece)
    if not names:
        await message.answer(
            "❌ Укажите беседы. Посмотрите список: /conf_list\n"
            "Или добавьте all — приглашение во все беседы группы."
        )
        return

    targets, missing = await _get_targets(group_id, names)
    if not targets:
        await message.answer(
            "❌ Не найдено ни одной беседы из списка. Проверьте /conf_list"
        )
        return

    name = await get_mention(message, target_id, message.chat_id)
    added, failed = [], []
    for chat_name, chat_id in targets:
        real_chat_id = chat_id
        if real_chat_id >= 2000000000:
            real_chat_id = real_chat_id - 2000000000
        try:
            await message.ctx_api.messages.add_chat_user(
                chat_id=real_chat_id, user_id=target_id
            )
            added.append(chat_name)
        except Exception as e:
            failed.append(f"{chat_name}: {e}")

    text = f"📨 Инвайт для {name}\n\n"
    if added:
        text += "✅ Добавлен в беседы:\n" + "\n".join(f"• {x}" for x in added) + "\n"
    if failed:
        text += "\n❌ Не удалось:\n" + "\n".join(f"• {x}" for x in failed) + "\n"
    if missing:
        text += "\n⚠️ Беседы не найдены:\n" + ", ".join(missing) + "\n"
    text += "\n💡 Бот должен быть администратором в целевых беседах."
    await send_long(message, text)
