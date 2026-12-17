import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from vkbottle.bot import Bot, Message

from config import DB_PATH, PANEL_ENABLED, PORT, TOKEN
from db import get_db, init_db
from handlers import common, leaders, moderation, panel, social
from handlers.common import check_ban, check_mute, get_owner_id


class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("Bot is running".encode("utf-8"))

    def log_message(self, *args, **kwargs):
        pass


def run_health_server():
    HTTPServer(("0.0.0.0", PORT), HealthCheckHandler).serve_forever()


def run_panel():
    import uvicorn
    from webapp.app import app as panel_app

    uvicorn.run(panel_app, host="0.0.0.0", port=PORT, log_level="warning")


print(f"DB path: {DB_PATH}")
init_db()

with get_db() as _conn:
    _chats = _conn.execute("SELECT COUNT(*) FROM chat_targets").fetchone()[0]
print(f"Owner ID: {get_owner_id() or 'not set (/claim)'}")
print(f"Registered chats: {_chats}")

if PANEL_ENABLED:
    threading.Thread(target=run_panel, name="leadora-panel", daemon=True).start()
    print(f"Web panel: listening on 0.0.0.0:{PORT} (HTTP)")
else:
    threading.Thread(target=run_health_server, daemon=True).start()
    print(f"Health server: listening on 0.0.0.0:{PORT}")

bot = Bot(token=TOKEN)

common.bp.load(bot)
moderation.bp.load(bot)
leaders.bp.load(bot)
social.bp.load(bot)
panel.bp.load(bot)


@bot.on.message()
async def global_handler(message: Message):
    if message.from_id <= 0:
        return
    if message.chat_id:
        banned = await check_ban(message.from_id, message.chat_id)
        muted = check_mute(message.from_id, message.chat_id)
        if banned or muted:
            try:
                await message.ctx_api.messages.delete(
                    peer_id=message.peer_id,
                    cmids=[message.conversation_message_id],
                    delete_for_all=True,
                )
            except Exception:
                pass
            if banned:
                try:
                    await message.ctx_api.messages.remove_chat_user(
                        chat_id=message.chat_id, member_id=message.from_id,
                    )
                except Exception:
                    pass


if __name__ == "__main__":
    print("Bot is starting...")
    bot.run_forever()
