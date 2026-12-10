import sqlite3
from contextlib import contextmanager

from config import DB_PATH


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn, table):
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _migrate_servers(conn):
    """Убираем глобальный UNIQUE(name) у серверов и добавляем group_id."""
    cols = _columns(conn, "servers")
    if not cols:
        return
    if "group_id" not in cols:
        conn.execute("ALTER TABLE servers RENAME TO servers_old")
        conn.execute(
            "CREATE TABLE servers ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "name TEXT NOT NULL, "
            "group_id INTEGER)"
        )
        conn.execute(
            "INSERT INTO servers (id, name, group_id) "
            "SELECT id, name, NULL FROM servers_old"
        )
        conn.execute("DROP TABLE servers_old")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_servers_group_name "
            "ON servers(COALESCE(group_id, 0), LOWER(name))"
        )
    except sqlite3.Error:
        pass


def _migrate_chat_targets(conn):
    """Названия бесед уникальны внутри главной группы, а не глобально."""
    cols = _columns(conn, "chat_targets")
    if not cols:
        return
    if "group_id" not in cols:
        conn.execute("ALTER TABLE chat_targets RENAME TO chat_targets_old")
        conn.execute(
            "CREATE TABLE chat_targets ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "name TEXT NOT NULL, "
            "chat_id INTEGER NOT NULL, "
            "group_id INTEGER)"
        )
        conn.execute(
            "INSERT INTO chat_targets (id, name, chat_id, group_id) "
            "SELECT id, name, chat_id, NULL FROM chat_targets_old"
        )
        conn.execute("DROP TABLE chat_targets_old")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_targets_group_name "
            "ON chat_targets(COALESCE(group_id, 0), LOWER(name))"
        )
    except sqlite3.Error:
        pass


def init_db():
    with get_db() as conn:
        c = conn.cursor()

        # ---------- старое (модерация бесед) ----------
        c.execute("""CREATE TABLE IF NOT EXISTS warns
                     (user_id INTEGER, chat_id INTEGER, count INTEGER,
                      PRIMARY KEY (user_id, chat_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS nicks
                     (user_id INTEGER, chat_id INTEGER, nickname TEXT,
                      PRIMARY KEY (user_id, chat_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS roles
                     (user_id INTEGER, chat_id INTEGER, role INTEGER,
                      PRIMARY KEY (user_id, chat_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS bans
                     (user_id INTEGER, chat_id INTEGER, reason TEXT, end_time TEXT,
                      PRIMARY KEY (user_id, chat_id))""")

        # ---------- серверы и фракции ----------
        c.execute("""CREATE TABLE IF NOT EXISTS servers
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT NOT NULL,
                      group_id INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS factions
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      server_id INTEGER NOT NULL,
                      name TEXT NOT NULL,
                      max_days INTEGER DEFAULT 0,
                      group_id INTEGER,
                      UNIQUE(server_id, name))""")

        # ---------- лидеры / наказания / следящие ----------
        c.execute("""CREATE TABLE IF NOT EXISTS leaders
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER NOT NULL,
                      faction_id INTEGER NOT NULL,
                      rank TEXT NOT NULL DEFAULT 'leader',
                      appointed_at TEXT NOT NULL,
                      removed_at TEXT,
                      inactive INTEGER DEFAULT 0,
                      extra_rep INTEGER DEFAULT 0,
                      appoint_type TEXT DEFAULT 'Обзвон',
                      is_active INTEGER DEFAULT 1)""")
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_leaders_active
                     ON leaders(user_id, faction_id) WHERE is_active = 1""")

        c.execute("""CREATE TABLE IF NOT EXISTS punishments
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      leader_id INTEGER NOT NULL,
                      ptype TEXT NOT NULL,
                      reason TEXT,
                      issued_by INTEGER,
                      issued_at TEXT NOT NULL,
                      active INTEGER DEFAULT 1)""")

        c.execute("""CREATE TABLE IF NOT EXISTS watchers
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER NOT NULL,
                      faction_id INTEGER NOT NULL,
                      added_by INTEGER,
                      added_at TEXT,
                      UNIQUE(user_id, faction_id))""")

        # ---------- беседы для инвайтов ----------
        c.execute("""CREATE TABLE IF NOT EXISTS chat_targets
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT NOT NULL,
                      chat_id INTEGER NOT NULL,
                      group_id INTEGER)""")

        # ---------- главные группы и привязки ----------
        c.execute("""CREATE TABLE IF NOT EXISTS chat_groups
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT NOT NULL,
                      main_chat_id INTEGER UNIQUE NOT NULL,
                      created_by INTEGER,
                      created_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS chat_links
                     (chat_id INTEGER PRIMARY KEY,
                      group_id INTEGER NOT NULL,
                      added_by INTEGER,
                      added_at TEXT)""")
        try:
            c.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_groups_name "
                "ON chat_groups(LOWER(name))"
            )
        except sqlite3.Error:
            pass

        # ---------- настройки бота (владелец и т.п.) ----------
        c.execute("""CREATE TABLE IF NOT EXISTS settings
                     (key TEXT PRIMARY KEY,
                      value TEXT)""")

        # ---------- миграции старых баз ----------
        _migrate_servers(conn)
        _migrate_chat_targets(conn)

        if "group_id" not in _columns(conn, "factions"):
            try:
                c.execute("ALTER TABLE factions ADD COLUMN group_id INTEGER")
            except sqlite3.Error:
                pass


def get_setting(key: str, default=None):
    with get_db() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
        return row[0] if row else default


def set_setting(key: str, value):
    with get_db() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
