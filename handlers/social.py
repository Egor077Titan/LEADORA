import datetime
from vkbottle.bot import Blueprint, Message

from config import OWNER_ID
from db import get_db
from handlers.common import (
    get_id_from_arg, get_mention, has_role, resolve_faction,
)

bp = Blueprint("social")


async def _apply_punishment(message: Message, ptype: str, add: bool, cmd: str):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 2:
        await message.answer(f"Usage: {cmd} @user [reason]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    if not target_id:
        await message.answer("User not found.")
        return
    reason = parts[2] if len(parts) > 2 else "Not specified"

    with get_db() as conn:
        leader = conn.execute(
            "SELECT id FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (target_id,),
        ).fetchone()
        if not leader:
            await message.answer("This user has no active leader position.")
            return
        leader_id = leader[0]
        if add:
            conn.execute(
                "INSERT INTO punishments (leader_id, ptype, reason, issued_by, issued_at) "
                "VALUES (?,?,?,?,?)",
                (leader_id, ptype, reason, message.from_id, datetime.datetime.now().isoformat()),
            )
        else:
            row = conn.execute(
                "SELECT id FROM punishments WHERE leader_id=? AND ptype=? AND active=1 "
                "ORDER BY id DESC LIMIT 1",
                (leader_id, ptype),
            ).fetchone()
            if not row:
                await message.answer("Nothing to remove.")
                return
            conn.execute("UPDATE punishments SET active=0 WHERE id=?", (row[0],))
        cnt = conn.execute(
            "SELECT COUNT(*) FROM punishments WHERE leader_id=? AND ptype=? AND active=1",
            (leader_id, ptype),
        ).fetchone()[0]

    name = await get_mention(message, target_id)
    label = {"v": "reprimand", "p": "notice"}[ptype]
    sign = "+" if add else "−"
    await message.answer(
        f"{name}: {sign}1 {label}. Active: {cnt}.\n📝 {reason}"
    )


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/reprimand"))
async def add_v(message: Message):
    await _apply_punishment(message, "v", True, "/reprimand")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/notice"))
async def add_p(message: Message):
    await _apply_punishment(message, "p", True, "/notice")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/unreprimand"))
async def rem_v(message: Message):
    await _apply_punishment(message, "v", False, "/unreprimand")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/unnotice"))
async def rem_p(message: Message):
    await _apply_punishment(message, "p", False, "/unnotice")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/watcher add"))
async def add_watcher(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 4:
        await message.answer("Usage: /watcher add @user [faction]")
        return
    target_id = await get_id_from_arg(message, parts[2])
    faction = resolve_faction(parts[3])
    if not target_id or not faction:
        await message.answer("User or faction not found.")
        return
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO watchers (user_id, faction_id, added_by, added_at) "
                "VALUES (?,?,?,?)",
                (target_id, faction["id"], message.from_id, datetime.datetime.now().isoformat()),
            )
        name = await get_mention(message, target_id)
        await message.answer(f"✅ {name} is now watcher of «{faction['name']}».")
    except Exception:
        await message.answer("Already a watcher of this faction.")


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/watcher remove"))
async def rem_watcher(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 4:
        await message.answer("Usage: /watcher remove @user [faction]")
        return
    target_id = await get_id_from_arg(message, parts[2])
    faction = resolve_faction(parts[3])
    if not target_id or not faction:
        await message.answer("Not found.")
        return
    with get_db() as conn:
        conn.execute("DELETE FROM watchers WHERE user_id=? AND faction_id=?",
                     (target_id, faction["id"]))
    name = await get_mention(message, target_id)
    await message.answer(f"✅ {name} is no longer watcher of «{faction['name']}».")


@bp.on.message(text="/watchers")
async def list_watchers(message: Message):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT w.user_id, f.name, f.id FROM watchers w "
            "JOIN factions f ON f.id = w.faction_id ORDER BY f.id, w.user_id"
        ).fetchall()
    if not rows:
        await message.answer("No watchers.")
        return
    text = "👁️ Watchers:\n\n"
    current = None
    for uid, fname, fid in rows:
        if fid != current:
            text += f"\n🔹 {fname}:\n"
            current = fid
        text += f"  • [id{uid}|id{uid}]\n"
    await message.answer(text)


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/conf add"))
async def add_chat_target(message: Message):
    if not message.chat_id:
        await message.answer("Run this command inside a chat.")
        return
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Usage: /conf add [name]")
        return
    name = parts[2].strip()
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO chat_targets (name, chat_id) VALUES (?,?)",
                (name, message.chat_id),
            )
        await message.answer(f"✅ Chat «{name}» registered (chat_id={message.chat_id}).")
    except Exception as e:
        await message.answer(f"Error: {e}")


@bp.on.message(text="/conf list")
async def list_chat_targets(message: Message):
    with get_db() as conn:
        rows = conn.execute("SELECT name, chat_id FROM chat_targets ORDER BY name").fetchall()
    if not rows:
        await message.answer("No chats registered.")
        return
    text = "📨 Available chats:\n\n" + "\n".join(f"• {n} (chat_id={c})" for n, c in rows)
    await message.answer(text)


@bp.on.message(func=lambda m: m.text and m.text.lower().startswith("/invite"))
async def invite_user(message: Message):
    if message.from_id != OWNER_ID and not await has_role(message, 2):
        await message.answer("No permission.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Usage: /invite @user [conf_name]")
        return
    target_id = await get_id_from_arg(message, parts[1])
    chat_name = " ".join(parts[2:])
    if not target_id:
        await message.answer("User not found.")
        return
    with get_db() as conn:
        row = conn.execute("SELECT chat_id FROM chat_targets WHERE name=?",
                           (chat_name,)).fetchone()
    if not row:
        await message.answer(f"Chat «{chat_name}» not found.")
        return
    chat_id = row[0]
    try:
        await message.ctx_api.messages.add_chat_user(chat_id=chat_id, user_id=target_id)
        name = await get_mention(message, target_id)
        await message.answer(f"✅ {name} added to «{chat_name}».")
    except Exception as e:
        await message.answer(f"Error (is bot admin in that chat?): {e}")
