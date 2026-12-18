import re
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
        pass


def _migrate_factions(conn):
    """
    Серверы теперь общие для всех бесед, а фракции остаются привязанными
    к беседе (группе). Пересоздаём таблицу, если в ней осталось старое
    ограничение UNIQUE(server_id, name), иначе одинаковые фракции
    в разных группах на одном сервере не создать.
    """
    cols = _columns(conn, "factions")
    if not cols:
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='factions'"
    ).fetchone()
    table_sql = (row[0] or "") if row else ""
    if re.search(r"UNIQUE\s*\(\s*server_id\s*,\s*name\s*\)", table_sql, re.I):
        conn.execute("DROP TABLE IF EXISTS factions_old")
        conn.execute("ALTER TABLE factions RENAME TO factions_old")
        conn.execute(
            "CREATE TABLE factions ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "server_id INTEGER NOT NULL, "
            "name TEXT NOT NULL, "
            "max_days INTEGER DEFAULT 0, "
            "group_chat_id INTEGER)"
        )
        has_group = "group_chat_id" in cols
        group_expr = "group_chat_id" if has_group else "NULL"
        conn.execute(
            "INSERT INTO factions (id, server_id, name, max_days, group_chat_id) "
            f"SELECT id, server_id, name, COALESCE(max_days, 0), {group_expr} "
            "FROM factions_old"
        )
        conn.execute("DROP TABLE factions_old")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_factions_scope_name "
            "ON factions(server_id, COALESCE(group_chat_id, 0), LOWER(name))"
        )
    except sqlite3.Error:
        pass


def _migrate_chat_links(conn):
    cols = _columns(conn, "chat_links")
    if cols and not {"main_chat_id", "linked_chat_id"}.issubset(cols):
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
    """Старые фракции/беседы без группы привязываем к первой сохранённой беседе."""
    row = conn.execute(
        "SELECT chat_id FROM chat_targets ORDER BY id LIMIT 1"
    ).fetchone()
    if not row:
        return
    chat_id = row[0]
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
                      group_chat_id INTEGER)""")

        # ---------- лидеры / наказания / следящие ----------
        c.execute("""CREATE TABLE IF NOT EXISTS leaders
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER NOT NULL,
                      faction_id INTEGER NOT NULL,
                      rank TEXT NOT NULL DEFAULT 'leader',
                      appointed_at TEXT NOT NULL,
                      removed_at TEXT,
                      removed_reason TEXT,
                      removed_by INTEGER,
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
                      group_chat_id INTEGER,
                      invite_link TEXT)""")

        # ---------- главная беседа -> дочерние ----------
        c.execute("""CREATE TABLE IF NOT EXISTS chat_links
                     (main_chat_id INTEGER NOT NULL,
                      linked_chat_id INTEGER UNIQUE NOT NULL)""")

        # ---------- настройки ----------
        c.execute("""CREATE TABLE IF NOT EXISTS settings
                     (key TEXT PRIMARY KEY,
                      value TEXT)""")

        # ---------- веб-панель ----------
        c.execute("""CREATE TABLE IF NOT EXISTS web_login_codes
                     (code TEXT PRIMARY KEY,
                      user_id INTEGER NOT NULL,
                      group_chat_id INTEGER,
                      created_at TEXT NOT NULL,
                      expires_at TEXT NOT NULL,
                      used INTEGER DEFAULT 0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS web_sessions
                     (token TEXT PRIMARY KEY,
                      user_id INTEGER NOT NULL,
                      csrf TEXT NOT NULL,
                      created_at TEXT NOT NULL,
                      expires_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS panel_roles
                     (user_id INTEGER PRIMARY KEY,
                      role TEXT NOT NULL,
                      granted_by INTEGER,
                      granted_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS group_servers
                     (group_chat_id INTEGER NOT NULL,
                      server_id INTEGER NOT NULL,
                      added_at TEXT,
                      PRIMARY KEY (group_chat_id, server_id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS skins
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER NOT NULL,
                      faction_id INTEGER NOT NULL,
                      group_chat_id INTEGER,
                      filename TEXT NOT NULL,
                      original_name TEXT,
                      status TEXT NOT NULL DEFAULT 'pending',
                      comment TEXT,
                      uploaded_at TEXT NOT NULL,
                      reviewed_by INTEGER,
                      reviewed_at TEXT,
                      rep_awarded INTEGER DEFAULT 0,
                      batch_id TEXT,
                      source_url TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS panel_audit
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      user_id INTEGER,
                      group_chat_id INTEGER,
                      action TEXT NOT NULL,
                      details TEXT,
                      created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS inactive_requests
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      leader_id INTEGER NOT NULL,
                      user_id INTEGER NOT NULL,
                      faction_id INTEGER NOT NULL,
                      group_chat_id INTEGER,
                      requested_by INTEGER,
                      action TEXT NOT NULL DEFAULT 'inactive',
                      until_date TEXT,
                      reason TEXT,
                      status TEXT NOT NULL DEFAULT 'pending',
                      reviewed_by INTEGER,
                      reviewed_at TEXT,
                      review_comment TEXT,
                      created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS vk_names
                     (user_id INTEGER PRIMARY KEY,
                      name TEXT,
                      updated_at TEXT)""")
        try:
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_skins_group_status "
                "ON skins(group_chat_id, status)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_group "
                "ON panel_audit(group_chat_id, id DESC)"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_inactive_req_group "
                "ON inactive_requests(group_chat_id, status)"
            )
        except sqlite3.Error:
            pass

        # ---------- миграции ----------
        _migrate_servers(conn)
        if "group_chat_id" not in _columns(conn, "factions"):
            try:
                c.execute("ALTER TABLE factions ADD COLUMN group_chat_id INTEGER")
            except sqlite3.Error:
                pass
        _migrate_factions(conn)
        _migrate_chat_links(conn)

        ct_cols = _columns(conn, "chat_targets")
        if "group_chat_id" not in ct_cols:
            try:
                c.execute("ALTER TABLE chat_targets ADD COLUMN group_chat_id INTEGER")
            except sqlite3.Error:
                pass
        if "invite_link" not in ct_cols:
            try:
                c.execute("ALTER TABLE chat_targets ADD COLUMN invite_link TEXT")
            except sqlite3.Error:
                pass

        _assign_orphan_data(conn)

        leader_cols = _columns(conn, "leaders")
        if "inactive_until" not in leader_cols:
            try:
                c.execute("ALTER TABLE leaders ADD COLUMN inactive_until TEXT")
            except sqlite3.Error:
                pass
        if "removed_reason" not in leader_cols:
            try:
                c.execute("ALTER TABLE leaders ADD COLUMN removed_reason TEXT")
            except sqlite3.Error:
                pass
        if "removed_by" not in leader_cols:
            try:
                c.execute("ALTER TABLE leaders ADD COLUMN removed_by INTEGER")
            except sqlite3.Error:
                pass

        skin_cols = _columns(conn, "skins")
        if "batch_id" not in skin_cols:
            try:
                c.execute("ALTER TABLE skins ADD COLUMN batch_id TEXT")
            except sqlite3.Error:
                pass
        if "source_url" not in skin_cols:
            try:
                c.execute("ALTER TABLE skins ADD COLUMN source_url TEXT")
            except sqlite3.Error:
                pass
        try:
            c.execute(
                "CREATE INDEX IF NOT EXISTS idx_skins_batch ON skins(batch_id)"
            )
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


def merge_group_data(conn, child_id: int, main_id: int):
    """Переносит данные отдельной группы в главную при /conf_link."""
    if not child_id or not main_id or child_id == main_id:
        return

    factions = conn.execute(
        "SELECT id, server_id, name FROM factions WHERE group_chat_id=?",
        (child_id,),
    ).fetchall()
    for fid, server_id, fname in factions:
        new_name = fname
        suffix = 1
        while conn.execute(
            "SELECT 1 FROM factions WHERE server_id=? AND LOWER(name)=LOWER(?) "
            "AND COALESCE(group_chat_id, 0)=? AND id<>?",
            (server_id, new_name, main_id, fid),
        ).fetchone():
            suffix += 1
            new_name = f"{fname} ({child_id})" if suffix == 2 else f"{fname} ({child_id}-{suffix})"
        conn.execute(
            "UPDATE factions SET name=?, group_chat_id=? WHERE id=?",
            (new_name, main_id, fid),
        )

    conn.execute(
        "UPDATE chat_targets SET group_chat_id=? WHERE group_chat_id=?",
        (main_id, child_id),
    )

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

    conn.execute(
        "INSERT INTO warns (user_id, chat_id, count) "
        "SELECT user_id, ?, count FROM warns WHERE chat_id=? "
        "ON CONFLICT(user_id, chat_id) DO UPDATE "
        "SET count = MIN(3, warns.count + excluded.count)",
        (main_id, child_id),
    )
    conn.execute("DELETE FROM warns WHERE chat_id=?", (child_id,))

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
