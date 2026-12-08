import os

TOKEN = os.environ.get("VK_TOKEN", "")
GROUP_ID = int(os.environ.get("VK_GROUP_ID", "0"))
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
DB_PATH = os.environ.get("DB_PATH", "bot_database.db")

# Токен для сайта (защита POST-запросов)
WEB_ADMIN_TOKEN = os.environ.get("WEB_ADMIN_TOKEN", "changeme")
