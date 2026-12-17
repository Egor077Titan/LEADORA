import os


def _int_env(name: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on", "да")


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

# Папка для загруженных скинов (рядом с базой, если DATA_DIR не задан)
_storage_root = _data_dir if (_data_dir and os.path.isdir(_data_dir)) else (
    os.path.dirname(os.path.abspath(DB_PATH)) or os.getcwd()
)
SKIN_DIR = os.environ.get("SKIN_DIR", os.path.join(_storage_root, "skins"))

# Адрес панели (для команды /panel в боте)
PANEL_URL = os.environ.get(
    "PANEL_URL", "https://bot-1796744336-8487-glowing-gryphon1.bothost.tech"
).rstrip("/")

# Порт панели. Bothost передаёт его в PORT.
PORT = _int_env("PORT", 3000)

# Включить веб-панель (1/0)
PANEL_ENABLED = _bool_env("PANEL_ENABLED", True)

# Дополнительные администраторы панели (VK ID через запятую)
PANEL_ADMIN_IDS = {
    int(part)
    for part in (os.environ.get("PANEL_ADMIN_IDS") or "").replace(";", ",").split(",")
    if part.strip().isdigit()
}

# Время жизни сессии и кода входа
SESSION_TTL_DAYS = _int_env("SESSION_TTL_DAYS", 7)
LOGIN_CODE_TTL_MIN = _int_env("LOGIN_CODE_TTL_MIN", 10)

# Если ВК не даёт боту написать пользователю первым, можно показать код прямо
# в беседе (менее безопасно: код увидят участники). По умолчанию выключено.
PANEL_CODE_IN_CHAT = _bool_env("PANEL_CODE_IN_CHAT", False)

# Репутация за одобренный скин и лимит размера файла
SKIN_REP_REWARD = _int_env("SKIN_REP_REWARD", 5)
SKIN_MAX_MB = _int_env("SKIN_MAX_MB", 10)

# Cookie только по HTTPS. По умолчанию включается для https-адреса панели.
COOKIE_SECURE = _bool_env("COOKIE_SECURE", PANEL_URL.lower().startswith("https"))
