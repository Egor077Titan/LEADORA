import os

# Токен сообщества ВК (bothost: переменная VK_TOKEN)
TOKEN = os.environ.get("VK_TOKEN") or os.environ.get("BOT_TOKEN", "")

# ID владельца бота (можно не указывать, тогда владельца можно закрепить командой /claim)
try:
    OWNER_ID = int(os.environ.get("OWNER_ID", "0") or 0)
except ValueError:
    OWNER_ID = 0

# ID сообщества (необязательно)
try:
    GROUP_ID = int(os.environ.get("VK_GROUP_ID", "0") or 0)
except ValueError:
    GROUP_ID = 0

# Папка/файл базы данных
_data_dir = os.environ.get("DATA_DIR", "")
if _data_dir and os.path.isdir(_data_dir):
    _default_db = os.path.join(_data_dir, "bot_database.db")
else:
    _default_db = "bot_database.db"

DB_PATH = os.environ.get("DB_PATH", _default_db)
