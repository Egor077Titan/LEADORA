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


def init_db():
    with get_db() as conn:
        c = conn.cursor()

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

        c.execute("""CREATE TABLE IF NOT EXISTS servers
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT UNIQUE NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS factions
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      server_id INTEGER NOT NULL,
                      name TEXT NOT NULL,
                      max_days INTEGER DEFAULT 0,
                      UNIQUE(server_id, name))""")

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

        c.execute("""CREATE TABLE IF NOT EXISTS chat_targets
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT UNIQUE NOT NULL,
                      chat_id INTEGER NOT NULL)""")
        
        # Удаляем старую таблицу связей, если она была создана с другими колонками
        c.execute("DROP TABLE IF EXISTS chat_links")

        # Создаем новую правильную таблицу
        c.execute("""CREATE TABLE IF NOT EXISTS chat_links
                     (main_chat_id INTEGER NOT NULL,
                      linked_chat_id INTEGER UNIQUE NOT NULL)""")
