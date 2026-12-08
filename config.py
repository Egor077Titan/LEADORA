import os

TOKEN = os.environ.get("VK_TOKEN") or os.environ.get("BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

_data_dir = os.environ.get("DATA_DIR", "")
if _data_dir and os.path.isdir(_data_dir):
    _default_db = os.path.join(_data_dir, "bot_database.db")
else:
    _default_db = "bot_database.db"

DB_PATH = os.environ.get("DB_PATH", _default_db)
