import os

# Берем токен из стандартного поля или переменной
TOKEN = os.environ.get("VK_TOKEN") or os.environ.get("BOT_TOKEN", "")

# Если клиент захочет назначить главного админа вручную, он добавит это.
# Если нет — будет 0, и права будут работать только у админов беседы.
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

# Умный путь к БД для Bothost (чтобы база не стиралась)
_data_dir = os.environ.get("DATA_DIR", "")
if _data_dir and os.path.isdir(_data_dir):
    _default_db = os.path.join(_data_dir, "bot_database.db")
else:
    _default_db = "bot_database.db"

DB_PATH = os.environ.get("DB_PATH", _default_db)
