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
    """Серверы привязываются к главной беседе; имя уникально внутри группы."""
    cols = _columns(conn, "servers")
    if not cols:
        return
    if "group_chat_id" not in cols:
        # На случай, если прошлая миграция оборвалась на середине.
        conn.execute("DROP TABLE IF EXISTS servers_old")
        conn.execute("ALTER TABLE servers RENAME TO servers_old")
        conn.execute(
            "CREATE TABLE servers ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "name TEXT NOT NULL, "
            "group_chat_id INTEGER)"
        )
        if "id" in cols:
            conn.execute(
                "INSERT INTO servers (id, name, group_chat_id) "
                "SELECT id, name, NULL FROM servers_old"
            )
        else:
            conn.execute(
                "INSERT INTO servers (name, group_chat_id) "
                "SELECT name, NULL FROM servers_old"
            )
        conn.execute("DROP TABLE servers_old")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_servers_group_name "
            "ON servers(COALESCE(group_chat_id, 0), LOWER(name))"
        )
    except sqlite3.Error:
        # В старой базе могли быть дубликаты — не роняем бота из-за индекса.
        pass


def _migrate_chat_links(conn):
    cols = _columns(conn, "chat_links")
    if cols and not {"main_chat_id", "linked_chat_id"}.issubset(cols):
        # Несовместимая старая таблица — пересоздаём пустой.
        conn.execute("DROP TABLE chat_links")
        cols = set()
    if not cols:
        conn.execute(
            "CREATE TABLE chat_links ("
            "main_chat_id INTEGER NOT NULL, "
            "linked_chat_id INTEGER UNIQUE NOT NULL)"
        )
    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_links_main "
            "ON chat_links(main_chat_id)"
        )
    except sqlite3.Error:
        pass


def _assign_orphan_data(conn):
    """Старые серверы/фракции без группы привязываем к первой сохранённой беседе."""
    row = conn.execute(
        "SELECT chat_id FROM chat_targets ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        return
    chat_id = row[0]
    conn.execute(
        "UPDATE servers SET group_chat_id=? WHERE group_chat_id IS NULL",
        (chat_id,),
    )
    conn.execute(
        "UPDATE factions SET group_chat_id=? WHERE group_chat_id IS NULL",
        (chat_id,),
    )
    conn.execute(
        "UPDATE chat_targets SET group_chat_id=? WHERE group_chat_id IS NULL",
        (chat_id,),
    )


def init_db():
    with get_db() as conn:
        c = conn.cursor()

        # ---------- модерация ----------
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
        c.execute("""CREATE TABLE IF NOT EXISTS mutes
                     (user_id INTEGER, chat_id INTEGER, until TEXT, reason TEXT,
                      PRIMARY KEY (user_id, chat_id))""")

        # ---------- серверы и фракции ----------
        c.execute("""CREATE TABLE IF NOT EXISTS servers
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      name TEXT NOT NULL,
                      group_chat_id INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS factions
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      server_id INTEGER NOT NULL,
                      name TEXT NOT NULL,
                      max_days INTEGER DEFAULT 0,
                      group_chat_id INTEGER,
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
                      name TEXT UNIQUE NOT NULL,
                      chat_id INTEGER NOT NULL,
                      group_chat_id INTEGER)""")

        # ---------- главная беседа -> дочерние ----------
        c.execute("""CREATE TABLE IF NOT EXISTS chat_links
                     (main_chat_id INTEGER NOT NULL,
                      linked_chat_id INTEGER UNIQUE NOT NULL)""")

        # ---------- настройки ----------
        c.execute("""CREATE TABLE IF NOT EXISTS settings
                     (key TEXT PRIMARY KEY,
                      value TEXT)""")

        # ---------- миграции ----------
        _migrate_servers(conn)
        _migrate_chat_links(conn)

        if "group_chat_id" not in _columns(conn, "factions"):
            try:
                c.execute("ALTER TABLE factions ADD COLUMN group_chat_id INTEGER")
            except sqlite3.Error:
                pass

        if "group_chat_id" not in _columns(conn, "chat_targets"):
            try:
                c.execute("ALTER TABLE chat_targets ADD COLUMN group_chat_id INTEGER")
            except sqlite3.Error:
                pass

        _assign_orphan_data(conn)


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


def merge_group_data(conn, child_id: int, main_id: int):
    """Переносит данные отдельной группы в главную при /conf_link."""
    if not child_id or not main_id or child_id == main_id:
        return

    # --- сервера ---
    servers = conn.execute(
        "SELECT id, name FROM servers WHERE group_chat_id=?", (child_id,)
    ).fetchall()
    for sid, sname in servers:
        clash = conn.execute(
            "SELECT 1 FROM servers "
            "WHERE COALESCE(group_chat_id, 0)=? AND LOWER(name)=LOWER(?)",
            (main_id, sname),
        ).fetchone()
        if clash:
            conn.execute(
                "UPDATE servers SET name=?, group_chat_id=? WHERE id=?",
                (f"{sname} ({child_id})", main_id, sid),
            )
        else:
            conn.execute(
                "UPDATE servers SET group_chat_id=? WHERE id=?",
                (main_id, sid),
            )

    # --- фракции ---
    factions = conn.execute(
        "SELECT id, server_id, name FROM factions WHERE group_chat_id=?",
        (child_id,),
    ).fetchall()
    for fid, server_id, fname in factions:
        clash = conn.execute(
            "SELECT 1 FROM factions WHERE server_id=? AND LOWER(name)=LOWER(?) AND id<>?",
            (server_id, fname, fid),
        ).fetchone()
        if clash:
            conn.execute(
                "UPDATE factions SET name=?, group_chat_id=? WHERE id=?",
                (f"{fname} ({child_id})", main_id, fid),
            )
        else:
            conn.execute(
                "UPDATE factions SET group_chat_id=? WHERE id=?",
                (main_id, fid),
            )

    # --- вложенные беседы ---
    conn.execute(
        "UPDATE chat_targets SET group_chat_id=? WHERE group_chat_id=?",
        (main_id, child_id),
    )

    # --- роли: при конфликте оставляем старший уровень ---
    roles = conn.execute(
        "SELECT user_id, role FROM roles WHERE chat_id=?", (child_id,)
    ).fetchall()
    for user_id, role in roles:
        existing = conn.execute(
            "SELECT role FROM roles WHERE user_id=? AND chat_id=?",
            (user_id, main_id),
        ).fetchone()
        if existing:
            if role > existing[0]:
                conn.execute(
                    "UPDATE roles SET role=? WHERE user_id=? AND chat_id=?",
                    (role, user_id, main_id),
                )
        else:
            conn.execute(
                "INSERT INTO roles (user_id, chat_id, role) VALUES (?,?,?)",
                (user_id, main_id, role),
            )
    conn.execute("DELETE FROM roles WHERE chat_id=?", (child_id,))

    # --- варны: суммируем (максимум 3) ---
    conn.execute(
        "INSERT INTO warns (user_id, chat_id, count) "
        "SELECT user_id, ?, count FROM warns WHERE chat_id=? "
        "ON CONFLICT(user_id, chat_id) DO UPDATE "
        "SET count = MIN(3, warns.count + excluded.count)",
        (main_id, child_id),
    )
    conn.execute("DELETE FROM warns WHERE chat_id=?", (child_id,))

    # --- ники/баны/муты: главная в приоритете ---
    conn.execute(
        "INSERT OR IGNORE INTO nicks (user_id, chat_id, nickname) "
        "SELECT user_id, ?, nickname FROM nicks WHERE chat_id=?",
        (main_id, child_id),
    )
    conn.execute("DELETE FROM nicks WHERE chat_id=?", (child_id,))

    conn.execute(
        "INSERT OR IGNORE INTO bans (user_id, chat_id, reason, end_time) "
        "SELECT user_id, ?, reason, end_time FROM bans WHERE chat_id=?",
        (main_id, child_id),
    )
    conn.execute("DELETE FROM bans WHERE chat_id=?", (child_id,))

    conn.execute(
        "INSERT OR IGNORE INTO mutes (user_id, chat_id, until, reason) "
        "SELECT user_id, ?, until, reason FROM mutes WHERE chat_id=?",
        (main_id, child_id),
    )
    conn.execute("DELETE FROM mutes WHERE chat_id=?", (child_id,))

