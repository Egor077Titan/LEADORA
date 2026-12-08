import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from vkbottle.bot import Bot, Message

from config import TOKEN, DB_PATH
from db import init_db, get_db
from handlers import common, moderation, leaders, social
from handlers.common import check_ban


# ---------- Healthcheck для Render/Bothost ----------
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running")

    def log_message(self, *args, **kwargs):
        pass


def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), HealthCheckHandler).serve_forever()


threading.Thread(target=run_health_server, daemon=True).start()


# ---------- Инициализация ----------
init_db()
bot = Bot(token=TOKEN)

# Порядок важен: специфичные команды грузим раньше
common.bp.load(bot)
moderation.bp.load(bot)
leaders.bp.load(bot)
social.bp.load(bot)


# ---------- Глобальный обработчик (anti-ban fallback) ----------
@bot.on.message()
async def global_handler(message: Message):
    if message.from_id <= 0:
        return
    if message.chat_id:
        if await check_ban(message.from_id, message.chat_id):
            try:
                await message.ctx_api.messages.delete(
                    peer_id=message.peer_id,
                    cmids=[message.conversation_message_id],
                    delete_for_all=True,
                )
            except Exception:
                pass
            try:
                await message.ctx_api.messages.remove_chat_user(
                    chat_id=message.chat_id, member_id=message.from_id,
                )
            except Exception:
                pass


if __name__ == "__main__":
    print("🤖 Бот запускается...")
    bot.run_forever()
