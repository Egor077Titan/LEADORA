import os


def _int_env(name: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default


# Токен сообщества ВК (bothost: переменная VK_TOKEN)
TOKEN = os.environ.get("VK_TOKEN") or os.environ.get("BOT_TOKEN", "")

# ID владельца бота. Можно не задавать — тогда владельца закрепляют командой /claim.
OWNER_ID = _int_env("OWNER_ID", 0)

# ID сообщества (необязательно)
GROUP_ID = _int_env("VK_GROUP_ID", 0)

# Папка/файл базы данных
_data_dir = os.environ.get("DATA_DIR", "")
if _data_dir and os.path.isdir(_data_dir):
    _default_db = os.path.join(_data_dir, "bot_database.db")
else:
    _default_db = "bot_database.db"

DB_PATH = os.environ.get("DB_PATH", _default_db)
