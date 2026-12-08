import os

TOKEN = os.environ.get("VK_TOKEN", "")
GROUP_ID = int(os.environ.get("VK_GROUP_ID", "0"))
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

# Bothost хранит постоянные данные в /app/data (переменная DATA_DIR).
# Локально файл ляжет рядом с кодом.
_data_dir = os.environ.get("DATA_DIR", "")
if _data_dir and os.path.isdir(_data_dir):
    _default_db = os.path.join(_data_dir, "bot_database.db")
else:
    _default_db = "bot_database.db"

DB_PATH = os.environ.get("DB_PATH", _default_db)
