import datetime

from vkbottle.bot import Blueprint, Message

from db import get_db, set_setting
from handlers.common import (
    command,
    can_manage_chat,
    get_chat_title,
    get_group,
    get_group_chat_ids,
    get_group_id_for_chat,
    get_mention,
    get_owner_id,
    has_any_group,
    is_chat_owner,
    send_long,
)

bp = Blueprint("groups")


def _groups_list(conn):
    return conn.execute(
        "SELECT ct.id, ct.name, ct.main_chat_id, ct.created_by, "
        "(SELECT COUNT(*) FROM chat_links cl WHERE cl.group_id=ct.id) "
        "FROM chat_groups ct ORDER BY ct.id"
    ).fetchall()


@bp.on.message(func=lambda m: command(m, "/claim"))
async def claim_owner(message: Message):
    if get_owner_id():
        await message.answer("ℹ️ Владелец бота уже настроен.")
        return
    if not message.chat_id:
        await message.answer("Эту команду нужно выполнять в беседе.")
        return
    if not await is_chat_owner(message):
        await message.answer(
            "❌ Закрепить владельца может только создатель этой беседы."
        )
        return
    set_setting("owner_id", message.from_id)
    name = await get_mention(message, message.from_id, message.chat_id)
    await message.answer(
        f"✅ Владелец бота закреплён: {name}\n"
        "Теперь вам доступны все команды."
    )


@bp.on.message(func=lambda m: command(m, "/main"))
async def make_main_group(message: Message):
    if not message.chat_id:
        await message.answer("Эту команду нужно выполнять в беседе.")
        return

    parts = message.text.split(maxsplit=1)
    new_name = parts[1].strip() if len(parts) > 1 else ""

    existing_id = get_group_id_for_chat(message.chat_id)
    # Если беседа была привязанной — отвязываем.
    with get_db() as conn:
        conn.execute("DELETE FROM chat_links WHERE chat_id=?", (message.chat_id,))
        main_row = conn.execute(
            "SELECT * FROM chat_groups WHERE main_chat_id=?", (message.chat_id,)
        ).fetchone()

    if main_row:
        group = dict(main_row)
        if not new_name:
            linked = get_group_chat_ids(group["id"])
            linked = [c for c in linked if c != message.chat_id]
            await message.answer(
                f"ℹ️ Эта беседа уже является главной группой «{group['name']}».\n"
                f"🆔 ID группы: {group['id']}\n"
                f"🔗 Привязанных бесед: {len(linked)}\n"
                "Сменить название: /main [новое название]"
            )
            return
        if not await can_manage_chat(message, group["id"]):
            await message.answer("❌ У вас нет прав менять главную группу.")
            return
        try:
            with get_db() as conn:
                conn.execute(
                    "UPDATE chat_groups SET name=? WHERE id=?",
                    (new_name, group["id"]),
                )
            await message.answer(f"✅ Название главной группы изменено на «{new_name}».")
        except Exception as e:
            await message.answer(f"❌ Ошибка (возможно, название занято): {e}")
        return

    if not await can_manage_chat(message):
        await message.answer(
            "❌ Создать главную группу может только администратор беседы или владелец бота."
        )
        return

    name = new_name or await get_chat_title(message)
    first_group = not has_any_group()

    try:
        with get_db() as conn:
            cur = conn.execute(
                "INSERT INTO chat_groups (name, main_chat_id, created_by, created_at) "
                "VALUES (?,?,?,?)",
                (
                    name,
                    message.chat_id,
                    message.from_id,
                    datetime.datetime.now().isoformat(),
                ),
            )
            group_id = cur.lastrowid

            # Если это первая главная группа — забираем в неё все старые данные.
            if first_group:
                conn.execute(
                    "UPDATE servers SET group_id=? WHERE group_id IS NULL",
                    (group_id,),
                )
                conn.execute(
                    "UPDATE factions SET group_id=? WHERE group_id IS NULL",
                    (group_id,),
                )
                conn.execute(
                    "UPDATE chat_targets SET group_id=? WHERE group_id IS NULL",
                    (group_id,),
                )
    except Exception as e:
        await message.answer(f"❌ Ошибка (возможно, название занято): {e}")
        return

    extra = ""
    if first_group:
        extra = (
            "\n📦 Все ранее созданные серверы, фракции и беседы перенесены "
            "в эту группу."
        )
    await message.answer(
        f"✅ Главная группа «{name}» создана (ID {group_id}).{extra}\n\n"
        "Теперь в остальных беседах выполните:\n"
        f"/link {name}"
    )


@bp.on.message(func=lambda m: command(m, "/link"))
async def link_chat(message: Message):
    if not message.chat_id:
        await message.answer("Эту команду нужно выполнять в беседе, которую привязываете.")
        return
    if not await can_manage_chat(message):
        await message.answer("❌ Привязать беседу может администратор этой беседы.")
        return

    global main_row
    with get_db() as conn:
        if conn.execute(
            "SELECT 1 FROM chat_groups WHERE main_chat_id=?", (message.chat_id,)
        ).fetchone():
            await message.answer(
                "ℹ️ Эта беседа уже является главной группой. "
                "Привязывать главную группу к другой нельзя."
            )
            return

    parts = message.text.split(maxsplit=1)
    name = parts[1].strip() if len(parts) > 1 else ""

    with get_db() as conn:
        groups = _groups_list(conn)
        if not groups:
            await message.answer(
                "❌ Главных групп ещё нет. Сначала создайте её командой "
                "/main [название] в нужной беседе."
            )
            return
        if not name:
            if len(groups) == 1:
                group_row = groups[0]
            else:
                lines = "\n".join(f"• {g[1]} (ID {g[0]})" for g in groups)
                await message.answer(
                    "Укажите название главной группы:\n"
                    f"/link [название]\n\nДоступные группы:\n{lines}"
                )
                return
        else:
            group_row = conn.execute(
                "SELECT id, name, main_chat_id, created_by, 0 FROM chat_groups "
                "WHERE LOWER(name)=LOWER(?)",
                (name,),
            ).fetchone()
            if not group_row:
                lines = "\n".join(f"• {g[1]}" for g in groups)
                await message.answer(
                    f"❌ Главная группа «{name}» не найдена.\nДоступные:\n{lines}"
                )
                return

        group_id = group_row[0]
        group_name = group_row[1]
        conn.execute(
            "INSERT INTO chat_links (chat_id, group_id, added_by, added_at) "
            "VALUES (?,?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET group_id=excluded.group_id, "
            "added_by=excluded.added_by, added_at=excluded.added_at",
            (
                message.chat_id,
                group_id,
                message.from_id,
                datetime.datetime.now().isoformat(),
            ),
        )

    main_mention = await get_mention(message, group_row[2])
    await message.answer(
        f"✅ Беседа привязана к главной группе «{group_name}».\n"
        f"👑 Главная беседа: {main_mention}\n\n"
        "Теперь здесь работают команды лидеров, следящих и инвайтов этой группы."
    )


@bp.on.message(func=lambda m: command(m, "/unlink"))
async def unlink_chat(message: Message):
    if not message.chat_id:
        await message.answer("Только в беседе.")
        return
    if not await can_manage_chat(message):
        await message.answer("❌ Нужны права администратора беседы.")
        return
    with get_db() as conn:
        row = conn.execute(
            "SELECT group_id FROM chat_links WHERE chat_id=?", (message.chat_id,)
        ).fetchone()
        if not row:
            await message.answer("ℹ️ Эта беседа не привязана ни к одной группе.")
            return
        conn.execute("DELETE FROM chat_links WHERE chat_id=?", (message.chat_id,))
        group = conn.execute(
            "SELECT name FROM chat_groups WHERE id=?", (row[0],)
        ).fetchone()
    group_name = group[0] if group else str(row[0])
    await message.answer(
        f"✅ Беседа отвязана от главной группы «{group_name}».\n"
        "Команды лидеров здесь больше не работают."
    )


@bp.on.message(func=lambda m: command(m, "/groups"))
async def list_groups(message: Message):
    with get_db() as conn:
        rows = _groups_list(conn)
    if not rows:
        await message.answer(
            "Главных групп пока нет.\nСоздайте: /main [название]"
        )
        return
    text = "🔗 ГЛАВНЫЕ ГРУППЫ:\n\n"
    for gid, name, main_chat, created_by, links in rows:
        main_mention = await get_mention(message, main_chat)
        text += (
            f"• «{name}» (ID {gid})\n"
            f"  👑 Главная беседа: {main_mention}\n"
            f"  🔗 Привязано бесед: {links}\n"
        )
    await send_long(message, text)


@bp.on.message(func=lambda m: command(m, "/groupinfo"))
async def group_info(message: Message):
    group_id = get_group_id_for_chat(message.chat_id)
    if not group_id:
        if not has_any_group():
            await message.answer(
                "ℹ️ Главных групп пока нет (режим совместимости).\n"
                "Создайте главную группу: /main [название]"
            )
        else:
            await message.answer(
                "⚠️ Эта беседа не привязана к главной группе.\n"
                "Привяжите: /link [название главной группы]"
            )
        return

    group = get_group(group_id)
    if not group:
        await message.answer("Группа не найдена.")
        return
    linked = get_group_chat_ids(group_id)
    linked = [c for c in linked if c != group["main_chat_id"]]
    created = group.get("created_at") or ""
    try:
        created = datetime.datetime.fromisoformat(created).strftime("%d.%m.%Y %H:%M")
    except Exception:
        pass

    with get_db() as conn:
        servers = conn.execute(
            "SELECT COUNT(*) FROM servers WHERE group_id=?", (group_id,)
        ).fetchone()[0]
        factions = conn.execute(
            "SELECT COUNT(*) FROM factions WHERE group_id=?", (group_id,)
        ).fetchone()[0]
        chats = conn.execute(
            "SELECT COUNT(*) FROM chat_targets WHERE group_id=?", (group_id,)
        ).fetchone()[0]

    main_mention = await get_mention(message, group["main_chat_id"])
    text = (
        f"🔗 ГЛАВНАЯ ГРУППА «{group['name']}»\n"
        f"🆔 ID: {group_id}\n"
        f"👑 Главная беседа: {main_mention}\n"
        f"📅 Создана: {created or '—'}\n\n"
        f"🌍 Серверов: {servers}\n"
        f"⭐ Фракций: {factions}\n"
        f"📨 Зарегистрированных бесед: {chats}\n"
        f"🔗 Привязанных бесед: {len(linked)}\n"
    )
    if linked:
        mentions = []
        for chat_id in linked[:30]:
            mentions.append(f"• chat_id={chat_id}")
        text += "\n" + "\n".join(mentions)
    await send_long(message, text)
