import asyncio
import datetime
import time

from vkbottle.bot import Blueprint, Message

from db import get_db, merge_group_data
from handlers.common import (
    command,
    get_chat_title,
    get_effective_chat_id,
    get_group_faction_ids,
    get_mention,
    has_registered_chats,
    has_role,
    is_owner,
    require_group,
    send_long,
    split_faction_prefix,
    split_target,
)

bp = Blueprint("social")


# ============================================================
#  Наказания лидерам
# ============================================================
async def _apply_punishment(message: Message, ptype: str, add: bool, cmd: str):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(
            f"Использование: {cmd} [@user|ответ|пересылка] [фракция] [причина]"
        )
        return

    faction, used = split_faction_prefix(rest, group_chat_id)
    reason = " ".join(rest[used:]).strip() or "Не указана"

    with get_db() as conn:
        if faction:
            leader = conn.execute(
                "SELECT id FROM leaders WHERE user_id=? AND faction_id=? AND is_active=1 "
                "ORDER BY id DESC LIMIT 1",
                (target_id, faction["id"]),
            ).fetchone()
        else:
            faction_ids = get_group_faction_ids(group_chat_id)
            if not faction_ids:
                await message.answer("❌ В этой группе нет фракций.")
                return
            placeholders = ",".join("?" * len(faction_ids))
            leader = conn.execute(
                f"SELECT id FROM leaders WHERE user_id=? AND is_active=1 "
                f"AND faction_id IN ({placeholders}) ORDER BY id DESC LIMIT 1",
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
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 2):
        await message.answer("❌ У вас нет прав (нужен уровень 2+).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer("Использование: /watcher_add [@user|ответ] [фракция]")
        return
    faction, _used = split_faction_prefix(rest, group_chat_id)
    if not faction:
        await message.answer("❌ Укажите фракцию. Пример: /watcher_add @user Мэрия")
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
    group_chat_id, ok = await require_group(message)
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

    faction, _used = split_faction_prefix(rest, group_chat_id)
    with get_db() as conn:
        if faction:
            conn.execute(
                "DELETE FROM watchers WHERE user_id=? AND faction_id=?",
                (target_id, faction["id"]),
            )
            where = f" с фракции «{faction['name']}»"
        else:
            faction_ids = get_group_faction_ids(group_chat_id)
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
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    with get_db() as conn:
        if has_registered_chats():
            rows = conn.execute(
                "SELECT w.user_id, f.name, f.id "
                "FROM watchers w JOIN factions f ON f.id = w.faction_id "
                "WHERE COALESCE(f.group_chat_id, 0)=? OR COALESCE(f.group_chat_id, 0)=0 "
                "ORDER BY f.id, w.user_id",
                (group_chat_id or 0,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT w.user_id, f.name, f.id "
                "FROM watchers w JOIN factions f ON f.id = w.faction_id "
                "ORDER BY f.id, w.user_id"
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
#  Главная беседа и привязки (только владелец)
# ============================================================
@bp.on.message(func=lambda m: command(m, "/conf_add"))
async def add_chat_target(message: Message):
    if not message.chat_id:
        await message.answer("❌ Эту команду нужно писать в самой беседе, а не в ЛС.")
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    if get_effective_chat_id(message.chat_id) != message.chat_id:
        await message.answer(
            "⚠️ Эта беседа уже привязана к другой как дочерняя.\n"
            "Сначала /conf_unlink, потом /conf_add."
        )
        return

    parts = message.text.split(maxsplit=1)
    name = parts[1].strip() if len(parts) > 1 else ""
    if not name:
        name = await get_chat_title(message)

    try:
        with get_db() as conn:
            existing = conn.execute(
                "SELECT id, name, COALESCE(group_chat_id, chat_id) FROM chat_targets WHERE chat_id=?",
                (message.chat_id,),
            ).fetchone()
            if existing:
                old_gid = existing[2]
                conn.execute(
                    "UPDATE chat_targets SET name=?, group_chat_id=? WHERE id=?",
                    (name, message.chat_id, existing[0]),
                )
                if old_gid != message.chat_id:
                    conn.execute(
                        "UPDATE servers SET group_chat_id=? WHERE COALESCE(group_chat_id, 0)=?",
                        (message.chat_id, old_gid),
                    )
                    conn.execute(
                        "UPDATE factions SET group_chat_id=? WHERE COALESCE(group_chat_id, 0)=?",
                        (message.chat_id, old_gid),
                    )
                    conn.execute(
                        "UPDATE chat_targets SET group_chat_id=? WHERE COALESCE(group_chat_id, chat_id)=? AND chat_id<>?",
                        (message.chat_id, old_gid, message.chat_id),
                    )
                await message.answer(f"✅ Беседа зарегистрирована как главная: «{name}».")
                return

            was_empty = conn.execute(
                "SELECT COUNT(*) FROM chat_targets"
            ).fetchone()[0] == 0
            conn.execute(
                "INSERT INTO chat_targets (name, chat_id, group_chat_id) "
                "VALUES (?,?,?)",
                (name, message.chat_id, message.chat_id),
            )
            if was_empty:
                conn.execute(
                    "UPDATE servers SET group_chat_id=? WHERE group_chat_id IS NULL",
                    (message.chat_id,),
                )
                conn.execute(
                    "UPDATE factions SET group_chat_id=? WHERE group_chat_id IS NULL",
                    (message.chat_id,),
                )
    except Exception as e:
        await message.answer(
            f"❌ Ошибка (возможно, беседа с таким названием уже есть): {e}"
        )
        return

    await message.answer(
        f"✅ Беседа «{name}» сохранена как главная.\n"
        "Теперь в остальных беседах выполните: /conf_link " + name
    )


@bp.on.message(func=lambda m: command(m, "/conf_setlink"))
async def set_chat_invite_link(message: Message):
    """Сохраняет готовую ссылку-приглашение для беседы в БД."""
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return

    parts = message.text.split(maxsplit=2)
    link = ""
    target_name = None

    if len(parts) == 2 and parts[1].strip().startswith(("http://", "https://", "vk.me/", "vk.com/")):
        # /conf_setlink https://vk.me/join/... (для текущей беседы)
        if not message.chat_id:
            await message.answer("Использование в ЛС: /conf_setlink [название_беседы] [ссылка]")
            return
        link = parts[1].strip()
    elif len(parts) >= 3:
        # /conf_setlink Название https://vk.me/join/...
        target_name = parts[1].strip()
        link = parts[2].strip()
    else:
        await message.answer(
            "Использование:\n"
            "• Внутри нужной беседы: /conf_setlink [ссылка]\n"
            "• Из любого места: /conf_setlink [название_беседы] [ссылка]"
        )
        return

    if not link.startswith(("http://", "https://")):
        link = "https://" + link

    with get_db() as conn:
        if target_name:
            row = conn.execute(
                "SELECT id, name FROM chat_targets WHERE LOWER(name)=LOWER(?)",
                (target_name,),
            ).fetchone()
            if not row:
                await message.answer(
                    f"❌ Беседа «{target_name}» не найдена. Проверьте /conf_list"
                )
                return
        else:
            row = conn.execute(
                "SELECT id, name FROM chat_targets WHERE chat_id=?",
                (message.chat_id,),
            ).fetchone()
            if not row:
                await message.answer(
                    "❌ Эта беседа ещё не добавлена в список.\n"
                    "Сначала выполните /conf_add [название] или /conf_link [главная]."
                )
                return

        conn.execute(
            "UPDATE chat_targets SET invite_link=? WHERE id=?",
            (link, row[0]),
        )

    await message.answer(
        f"✅ Ссылка для беседы «{row[1]}» сохранена!\n"
        "Теперь при /invite бот будет выдавать её автоматически."
    )


@bp.on.message(func=lambda m: command(m, "/conf_rename"))
async def rename_chat_target(message: Message):
    if not message.chat_id:
        await message.answer("❌ Только в беседе.")
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Использование: /conf_rename [новое название]")
        return
    new_name = parts[1].strip()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM chat_targets WHERE chat_id=?", (message.chat_id,)
        ).fetchone()
        if not row:
            await message.answer(
                "❌ Эта беседа ещё не добавлена. Сначала /conf_add [название]."
            )
            return
        try:
            conn.execute(
                "UPDATE chat_targets SET name=? WHERE id=?", (new_name, row[0])
            )
        except Exception as e:
            await message.answer(f"❌ Ошибка (возможно, имя занято): {e}")
            return
    await message.answer(f"✅ Название беседы изменено на «{new_name}».")


@bp.on.message(func=lambda m: command(m, "/conf_remove"))
async def remove_chat_target(message: Message):
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Использование: /conf_remove [название]")
        return
    name = parts[1].strip()

    with get_db() as conn:
        row = conn.execute(
            "SELECT chat_id FROM chat_targets WHERE LOWER(name)=LOWER(?)",
            (name,),
        ).fetchone()
        if not row:
            await message.answer(f"❌ Беседа «{name}» не найдена.")
            return
        chat_id = row[0]
        conn.execute("DELETE FROM chat_targets WHERE chat_id=?", (chat_id,))
        conn.execute(
            "DELETE FROM chat_links WHERE main_chat_id=? OR linked_chat_id=?",
            (chat_id, chat_id),
        )
        conn.execute(
            "UPDATE chat_targets SET group_chat_id=chat_id "
            "WHERE group_chat_id=? AND chat_id<>?",
            (chat_id, chat_id),
        )
    await message.answer(
        f"✅ Беседа «{name}» удалена из списка. Фракции и лидеры сохранены."
    )


@bp.on.message(func=lambda m: command(m, "/conf_link"))
async def link_chat(message: Message):
    if not message.chat_id:
        await message.answer("❌ Эту команду нужно писать в дочерней беседе.")
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        with get_db() as conn:
            rows = conn.execute(
                "SELECT name FROM chat_targets ORDER BY name"
            ).fetchall()
        names = ", ".join(r[0] for r in rows) or "пока нет"
        await message.answer(
            "Использование: /conf_link [название главной беседы]\n"
            f"Доступные названия: {names}"
        )
        return
    main_name = parts[1].strip()
    title = await get_chat_title(message)

    with get_db() as conn:
        row = conn.execute(
            "SELECT chat_id, name, COALESCE(group_chat_id, chat_id) "
            "FROM chat_targets WHERE LOWER(name)=LOWER(?)",
            (main_name,),
        ).fetchone()
        if not row:
            await message.answer(
                f"❌ Главная беседа «{main_name}» не найдена.\n"
                "Сначала напишите /conf_add [название] в главной беседе."
            )
            return
        main_chat_id = row[0]
        real_name = row[1]
        if main_chat_id == message.chat_id:
            await message.answer("❌ Нельзя привязать беседу к самой себе.")
            return
        if get_effective_chat_id(main_chat_id) != main_chat_id:
            await message.answer(
                "❌ Эта беседа сама является дочерней. Привязываться можно только к главной."
            )
            return
        if conn.execute(
            "SELECT 1 FROM chat_links WHERE main_chat_id=? LIMIT 1",
            (message.chat_id,),
        ).fetchone():
            await message.answer(
                "❌ У этой беседы есть свои дочерние беседы.\n"
                "Сначала отвяжите их (/conf_unlink в них), потом привязывайте эту."
            )
            return

        already = conn.execute(
            "SELECT main_chat_id FROM chat_links WHERE linked_chat_id=?",
            (message.chat_id,),
        ).fetchone()
        if already and already[0] != main_chat_id:
            await message.answer(
                "❌ Эта беседа уже привязана к другой главной.\n"
                "Сначала выполните /conf_unlink, затем привязывайте заново."
            )
            return

        child = conn.execute(
            "SELECT id, name FROM chat_targets WHERE chat_id=?",
            (message.chat_id,),
        ).fetchone()
        if not child:
            base = title
            idx = 1
            while conn.execute(
                "SELECT 1 FROM chat_targets WHERE LOWER(name)=LOWER(?)",
                (base,),
            ).fetchone():
                idx += 1
                base = f"{title} [{message.chat_id}]" if idx == 2 else f"{title} [{idx}]"
            conn.execute(
                "INSERT INTO chat_targets (name, chat_id, group_chat_id) VALUES (?,?,?)",
                (base, message.chat_id, main_chat_id),
            )
        else:
            conn.execute(
                "UPDATE chat_targets SET group_chat_id=? WHERE id=?",
                (main_chat_id, child[0]),
            )

        conn.execute(
            "INSERT OR REPLACE INTO chat_links (main_chat_id, linked_chat_id) "
            "VALUES (?,?)",
            (main_chat_id, message.chat_id),
        )
        merge_group_data(conn, message.chat_id, main_chat_id)

    await message.answer(
        f"✅ Беседа привязана к главной «{real_name}».\n"
        "Теперь здесь работают команды лидеров, следящих и инвайтов этой группы.\n"
        "💡 Не забудьте привязать ссылку-приглашение командой: /conf_setlink [ссылка]"
    )


@bp.on.message(func=lambda m: command(m, "/conf_unlink"))
async def unlink_chat(message: Message):
    if not message.chat_id:
        await message.answer("❌ Только в беседе.")
        return
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    with get_db() as conn:
        row = conn.execute(
            "SELECT main_chat_id FROM chat_links WHERE linked_chat_id=?",
            (message.chat_id,),
        ).fetchone()
        if not row:
            await message.answer("ℹ️ Эта беседа не привязана ни к какой главной.")
            return
        conn.execute(
            "DELETE FROM chat_links WHERE linked_chat_id=?", (message.chat_id,)
        )
        conn.execute(
            "UPDATE chat_targets SET group_chat_id=chat_id WHERE chat_id=?",
            (message.chat_id,),
        )
    await message.answer(
        "✅ Беседа отвязана от главной.\n"
        "Данные (серверы, фракции, лидеры) остались в главной группе."
    )


@bp.on.message(func=lambda m: command(m, "/conf_list"))
async def list_chat_targets(message: Message):
    if not is_owner(message):
        await message.answer("❌ Эта команда доступна только владельцу бота.")
        return
    with get_db() as conn:
        targets = conn.execute(
            "SELECT chat_id, name, COALESCE(group_chat_id, chat_id) AS gid, invite_link "
            "FROM chat_targets ORDER BY name"
        ).fetchall()
        links = conn.execute(
            "SELECT main_chat_id, linked_chat_id FROM chat_links"
        ).fetchall()
    if not targets:
        await message.answer(
            "В базе нет сохранённых бесед.\n"
            "Зайдите в главную беседу и выполните /conf_add [название]."
        )
        return

    names = {r[0]: r[1] for r in targets}
    link_status = {r[0]: ("🔗+" if r[3] else "🔗❌") for r in targets}
    child_to_main = {r[1]: r[0] for r in links}
    main_to_children = {}
    for main, child in links:
        main_to_children.setdefault(main, []).append(child)

    text = "📨 СПИСОК БЕСЕД (🔗+ ссылка задана / 🔗❌ нет ссылки):\n\n"
    shown = set()
    for chat_id, name, gid, _inv in targets:
        st = link_status.get(chat_id, "")
        if chat_id in child_to_main:
            main = child_to_main[chat_id]
            main_name = names.get(main, f"chat_id={main}")
            text += f"{st} {name} (ID: {chat_id}) → привязана к «{main_name}»\n"
            shown.add(chat_id)
        elif chat_id in main_to_children or gid == chat_id:
            text += f"👑 {name} [{st}] (ID: {chat_id}) — ГЛАВНАЯ\n"
            for child in main_to_children.get(chat_id, []):
                child_name = names.get(child, f"chat_id={child}")
                cst = link_status.get(child, "")
                text += f"    └ {cst} {child_name} (ID: {child})\n"
                shown.add(child)
            shown.add(chat_id)
        else:
            text += f"⚪ {name} [{st}] (ID: {chat_id}) — независимая\n"
            shown.add(chat_id)

    for main, children in main_to_children.items():
        if main not in shown:
            text += f"👑 chat_id={main} — ГЛАВНАЯ\n"
            for child in children:
                text += f"    └ 🔗 {names.get(child, 'chat_id=' + str(child))}\n"
    await send_long(message, text)


# ============================================================
#  Инвайты
# ============================================================
def _short_chat_id(chat_id: int) -> int:
    return chat_id - 2000000000 if chat_id >= 2000000000 else chat_id


async def _get_invite_link(message: Message, chat_id: int):
    # 1. Сначала берём вручную сохранённую ссылку из БД
    with get_db() as conn:
        row = conn.execute(
            "SELECT invite_link FROM chat_targets WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
        if row and row[0]:
            return row[0]

    # 2. Если вручную не задана — пробуем через API ВК (работает для бесед сообщества)
    real_id = _short_chat_id(chat_id)
    peer_id = 2000000000 + real_id
    for reset_val in (0, 1):
        try:
            res = await message.ctx_api.request(
                "messages.getInviteLink", {"peer_id": peer_id, "reset": reset_val}
            )
            link = res.get("link") if isinstance(res, dict) else getattr(res, "link", None)
            if link:
                return link
        except Exception:
            continue
    return None


async def _invite_to_chat(message: Message, chat_id: int, user_id: int, chat_name: str):
    link = await _get_invite_link(message, chat_id)
    if not link:
        return "failed", "ссылка не задана (укажите через /conf_setlink)", None
    try:
        await message.ctx_api.messages.send(
            user_id=user_id,
            message=(
                f"Вас приглашают в беседу «{chat_name}».\n"
                f"🔗 Ссылка: {link}"
            ),
            random_id=int(time.time() * 1000) % 2_000_000_000,
        )
        return "link", "", link
    except Exception:
        return "link_failed", "", link


@bp.on.message(func=lambda m: command(m, "/invite"))
async def invite_user(message: Message):
    group_chat_id, ok = await require_group(message)
    if not ok:
        return
    if not await has_role(message, 1):
        await message.answer("❌ У вас нет прав (нужен уровень 1+ / следящий).")
        return

    target_id, rest = await split_target(message, message.text.split()[1:])
    if not target_id:
        await message.answer(
            "❌ Вы не указали пользователя.\n"
            "Ответьте на сообщение, перешлите его или напишите:\n"
            "/invite @id123 Название1 Название2"
        )
        return

    names = []
    for token in rest:
        for piece in token.split(","):
            piece = piece.strip()
            if piece:
                names.append(piece)

    with get_db() as conn:
        if has_registered_chats():
            targets = conn.execute(
                "SELECT name, chat_id FROM chat_targets "
                "WHERE COALESCE(group_chat_id, chat_id)=? OR chat_id=? ORDER BY name",
                (group_chat_id, group_chat_id),
            ).fetchall()
        else:
            targets = conn.execute(
                "SELECT name, chat_id FROM chat_targets ORDER BY name"
            ).fetchall()

    if not targets:
        await message.answer(
            "❌ В этой группе нет зарегистрированных бесед.\n"
            "Зайдите в нужную беседу и выполните /conf_add [название]."
        )
        return

    available = {row[0].lower(): (row[0], row[1]) for row in targets}

    if not names:
        current = None
        for row in targets:
            if row[1] == message.chat_id:
                current = (row[0], row[1])
                break
        if current:
            names = [current[0]]
        else:
            listing = ", ".join(row[0] for row in targets)
            await message.answer(
                "❌ Укажите беседы через пробел или запятую.\n"
                f"Доступные: {listing}\n"
                "По умолчанию: /invite @user — приглашение в текущую беседу\n"
                "Во все сразу: /invite @user all"
            )
            return

    selected = []
    missing = []
    use_all = any(n.lower() == "all" for n in names)
    if use_all:
        selected = [(row[0], row[1]) for row in targets]
    else:
        for name in names:
            found = available.get(name.lower())
            if found:
                if found not in selected:
                    selected.append(found)
            else:
                missing.append(name)

    if not selected:
        await message.answer(
            "❌ Не найдено ни одной беседы из списка.\n"
            "Проверьте названия командой /conf_list"
        )
        return

    name = await get_mention(message, target_id, message.chat_id)
    via_link, failed = [], []
    links = []

    for idx, (chat_name, chat_id) in enumerate(selected):
        status, error, link = await _invite_to_chat(
            message, chat_id, target_id, chat_name
        )
        if status in ("link", "link_failed"):
            via_link.append(chat_name)
            if link:
                links.append(f"• {chat_name}: {link}")
        else:
            failed.append(f"{chat_name} ({error})")
        if idx + 1 < len(selected):
            await asyncio.sleep(0.4)

    text = f"📨 Инвайт для {name}\n\n"
    if via_link:
        text += (
            "🔗 Ссылки-приглашения:\n"
            + "\n".join(links)
            + "\n"
        )
    if failed:
        text += "\n❌ Не удалось:\n" + "\n".join(f"• {x}" for x in failed) + "\n"
    if missing:
        text += "\n⚠️ Беседы не найдены: " + ", ".join(missing) + "\n"
    await send_long(message, text)
