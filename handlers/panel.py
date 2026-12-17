import datetime
import random
import secrets

from vkbottle.bot import Blueprint, Message

from config import (
    GROUP_ID,
    LOGIN_CODE_TTL_MIN,
    PANEL_CODE_IN_CHAT,
    PANEL_URL,
)
from db import get_db
from handlers.common import command, get_effective_chat_id

bp = Blueprint("panel")


def _new_code(user_id: int, group_chat_id=None) -> str:
    now = datetime.datetime.now()
    expires = now + datetime.timedelta(minutes=LOGIN_CODE_TTL_MIN)
    with get_db() as conn:
        # Чистим старые коды этого пользователя и просроченные коды вообще
        conn.execute(
            "DELETE FROM web_login_codes WHERE user_id=? OR expires_at<?",
            (user_id, now.isoformat()),
        )
        code = ""
        for _ in range(20):
            code = f"{secrets.randbelow(900000) + 100000}"
            exists = conn.execute(
                "SELECT 1 FROM web_login_codes WHERE code=?", (code,)
            ).fetchone()
            if not exists:
                break
        conn.execute(
            "INSERT INTO web_login_codes "
            "(code, user_id, group_chat_id, created_at, expires_at, used) "
            "VALUES (?,?,?,?,?,0)",
            (
                code,
                user_id,
                group_chat_id,
                now.isoformat(),
                expires.isoformat(),
            ),
        )
    return code


def _panel_text(code: str) -> str:
    return (
        "🖥 Панель управления LEADORA\n\n"
        f"Ссылка: {PANEL_URL}\n"
        f"Код входа: {code}\n\n"
        f"Код действует {LOGIN_CODE_TTL_MIN} минут и работает один раз."
    )


def _dm_link(message: Message) -> str:
    """Прямая ссылка на диалог с сообществом-ботом."""
    group_id = getattr(message, "group_id", 0) or GROUP_ID
    if group_id:
        return f"https://vk.com/im?sel=-{int(group_id)}"
    return ""


def _dm_failed_text(message: Message, code: str) -> str:
    if PANEL_CODE_IN_CHAT:
        return (
            "⚠️ ВК не разрешил отправить код в личные сообщения.\n"
            "Код ниже виден участникам беседы — войдите сразу и удалите сообщение.\n\n"
            + _panel_text(code)
        )
    link = _dm_link(message)
    where = f"\n\nОткрыть диалог с ботом: {link}" if link else ""
    return (
        "⚠️ ВК не разрешает сообществу писать вам первым, поэтому код не ушёл в ЛС."
        f"{where}\n\n"
        "Напишите боту /panel в личные сообщения — код придёт там."
    )


@bp.on.message(func=lambda m: command(m, "/panel") or command(m, "/weblogin"))
async def panel_login(message: Message):
    group_chat_id = (
        get_effective_chat_id(message.chat_id) if message.chat_id else None
    )
    code = _new_code(message.from_id, group_chat_id)

    # В беседе код отправляем в личку, чтобы его не увидели другие участники.
    if message.chat_id:
        try:
            await message.ctx_api.messages.send(
                user_id=message.from_id,
                message=_panel_text(code),
                random_id=random.randint(1, 2**31 - 1),
            )
            await message.answer(
                "✅ Ссылка и код входа отправлены вам в личные сообщения."
            )
            return
        except Exception:
            await message.answer(_dm_failed_text(message, code))
            return

    await message.answer(_panel_text(code))
