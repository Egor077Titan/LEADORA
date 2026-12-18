import datetime
import secrets
from dataclasses import dataclass, field

from config import (
    OWNER_ID,
    PANEL_ADMIN_IDS,
    SESSION_TTL_DAYS,
)
from db import get_db, get_setting


def now_iso() -> str:
    return datetime.datetime.now().isoformat()


def get_owner_id() -> int:
    if OWNER_ID:
        return OWNER_ID
    value = get_setting("owner_id")
    try:
        return int(value) if value else 0
    except (TypeError, ValueError):
        return 0


def is_owner(user_id: int) -> bool:
    owner = get_owner_id()
    return bool(owner and user_id == owner)


def get_explicit_role(user_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT role FROM panel_roles WHERE user_id=?", (user_id,)
        ).fetchone()
        return row[0] if row else None


def is_admin_user(user_id: int) -> bool:
    if is_owner(user_id) or user_id in PANEL_ADMIN_IDS:
        return True
    return get_explicit_role(user_id) == "admin"


# ============================================================
#  Сессии
# ============================================================
def create_session(user_id: int) -> dict:
    now = datetime.datetime.now()
    expires = now + datetime.timedelta(days=SESSION_TTL_DAYS)
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    with get_db() as conn:
        conn.execute(
            "DELETE FROM web_sessions WHERE expires_at<?", (now.isoformat(),)
        )
        conn.execute(
            "INSERT INTO web_sessions (token, user_id, csrf, created_at, expires_at) "
            "VALUES (?,?,?,?,?)",
            (token, user_id, csrf, now.isoformat(), expires.isoformat()),
        )
    return {"token": token, "user_id": user_id, "csrf": csrf}


def get_session(token: str):
    if not token:
        return None
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT token, user_id, csrf, created_at, expires_at "
                "FROM web_sessions WHERE token=?",
                (token,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now_iso():
                conn.execute("DELETE FROM web_sessions WHERE token=?", (token,))
                return None
            return dict(row)
    except Exception:
        return None


def delete_session(token: str):
    if not token:
        return
    with get_db() as conn:
        conn.execute("DELETE FROM web_sessions WHERE token=?", (token,))


def redeem_login_code(code: str, expected_group=None):
    """
    Проверяет одноразовый код из бота и возвращает (user_id, group_chat_id)
    либо (None, None).
    """
    code = (code or "").strip().replace(" ", "").replace("-", "")
    if not code:
        return None, None
    now = now_iso()
    with get_db() as conn:
        row = conn.execute(
            "SELECT user_id, group_chat_id FROM web_login_codes "
            "WHERE code=? AND used=0 AND expires_at>=?",
            (code, now),
        ).fetchone()
        if not row:
            return None, None
        conn.execute(
            "UPDATE web_login_codes SET used=1 WHERE code=?", (code,)
        )
    return int(row["user_id"]), row["group_chat_id"]


# ============================================================
#  Группы (главные беседы)
# ============================================================
def _all_group_ids(conn):
    ids = set()
    for row in conn.execute(
        "SELECT DISTINCT COALESCE(group_chat_id, chat_id) FROM chat_targets"
    ).fetchall():
        if row[0] is not None:
            ids.add(int(row[0]))
    for row in conn.execute(
        "SELECT DISTINCT group_chat_id FROM factions WHERE group_chat_id IS NOT NULL"
    ).fetchall():
        ids.add(int(row[0]))
    for row in conn.execute(
        "SELECT DISTINCT main_chat_id FROM chat_links"
    ).fetchall():
        ids.add(int(row[0]))
    if conn.execute(
        "SELECT 1 FROM factions WHERE group_chat_id IS NULL LIMIT 1"
    ).fetchone():
        ids.add(0)
    return ids


def get_group_name(group_chat_id: int) -> str:
    if not group_chat_id:
        return "Без группы"
    with get_db() as conn:
        row = conn.execute(
            "SELECT name FROM chat_targets WHERE chat_id=? "
            "OR COALESCE(group_chat_id, chat_id)=? ORDER BY id LIMIT 1",
            (group_chat_id, group_chat_id),
        ).fetchone()
        if row and row[0]:
            return row[0]
    return f"Беседа {group_chat_id - 2000000000 if group_chat_id >= 2000000000 else group_chat_id}"


def accessible_groups(user_id: int):
    admin = is_admin_user(user_id)
    explicit_role = get_explicit_role(user_id)
    with get_db() as conn:
        if admin or explicit_role == "supervisor":
            gids = _all_group_ids(conn)
        else:
            gids = set()
            for row in conn.execute(
                "SELECT DISTINCT f.group_chat_id FROM leaders l "
                "JOIN factions f ON f.id=l.faction_id "
                "WHERE l.user_id=? AND l.is_active=1",
                (user_id,),
            ).fetchall():
                gids.add(int(row[0] or 0))
            for row in conn.execute(
                "SELECT DISTINCT f.group_chat_id FROM watchers w "
                "JOIN factions f ON f.id=w.faction_id WHERE w.user_id=?",
                (user_id,),
            ).fetchall():
                gids.add(int(row[0] or 0))
            for row in conn.execute(
                "SELECT DISTINCT chat_id FROM roles WHERE user_id=? AND role > 0",
                (user_id,),
            ).fetchall():
                gids.add(int(row[0] or 0))
        # Привязанные (дочерние) беседы показываем в переключателе рядом
        # с их главной беседой, чтобы можно было переключаться между ними.
        links_by_main = {}
        for row in conn.execute(
            "SELECT main_chat_id, linked_chat_id FROM chat_links ORDER BY linked_chat_id"
        ).fetchall():
            links_by_main.setdefault(int(row[0]), []).append(int(row[1]))
        linked_names = {}
        for row in conn.execute(
            "SELECT chat_id, name FROM chat_targets"
        ).fetchall():
            linked_names[int(row[0])] = row[1]
    ordered = sorted(gids, key=lambda g: (g == 0, g))
    result = []
    for gid in ordered:
        name = get_group_name(gid)
        result.append({
            "id": gid,
            "name": name,
            "kind": "main",
            "main_id": gid,
            "main_name": name,
        })
        for linked_id in links_by_main.get(gid, []):
            linked_name = linked_names.get(linked_id) or (
                f"Беседа {linked_id - 2000000000 if linked_id >= 2000000000 else linked_id}"
            )
            result.append({
                "id": linked_id,
                "name": linked_name,
                "kind": "linked",
                "main_id": gid,
                "main_name": name,
            })
    return result


def _main_group_ids(gids):
    """Возвращает только главные беседы (без дочерних) для выбора группы."""
    with get_db() as conn:
        linked = {
            int(r[0])
            for r in conn.execute("SELECT linked_chat_id FROM chat_links").fetchall()
        }
    return [g for g in gids if int(g) not in linked]


def user_can_open_panel(user_id: int) -> bool:
    """Доступ к панели только у администраторов, лидеров, замов и следящих."""
    if is_admin_user(user_id) or get_explicit_role(user_id) == "supervisor":
        return True
    with get_db() as conn:
        if conn.execute(
            "SELECT 1 FROM leaders WHERE user_id=? AND is_active=1 LIMIT 1",
            (user_id,),
        ).fetchone():
            return True
        if conn.execute(
            "SELECT 1 FROM watchers WHERE user_id=? LIMIT 1",
            (user_id,),
        ).fetchone():
            return True
        if conn.execute(
            "SELECT 1 FROM roles WHERE user_id=? AND role > 0 LIMIT 1",
            (user_id,),
        ).fetchone():
            return True
    return False


def _is_leader_rank(rank) -> bool:
    return (rank or "").lower() in ("leader", "лидер")


@dataclass
class Access:
    user_id: int
    group_chat_id: int
    role: str = "viewer"  # admin | supervisor | leader | deputy | viewer
    faction_ids: set = field(default_factory=set)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_supervisor(self) -> bool:
        return self.role == "supervisor"

    @property
    def is_leader(self) -> bool:
        return self.role in ("leader", "deputy")

    def manage_faction(self, faction_id: int) -> bool:
        return faction_id in self.faction_ids

    def can_dismiss(self, record) -> bool:
        if record["user_id"] == self.user_id:
            return False
        if self.is_admin or self.is_supervisor:
            return True
        if not self.manage_faction(record["faction_id"]):
            return False
        if self.role == "deputy" and _is_leader_rank(record["rank"]):
            return False
        return True

    def can_manage_member(self, record) -> bool:
        """Неактив, репутация и прочие действия над записью лидера/зама."""
        if self.is_admin or self.is_supervisor:
            return True
        if not self.manage_faction(record["faction_id"]):
            return False
        if self.role == "deputy" and _is_leader_rank(record["rank"]):
            return False
        return True

    def can_adjust_rep(self) -> bool:
        return self.is_admin or self.is_supervisor

    def can_adjust_rep_for(self, record) -> bool:
        """Репутацию можно менять только другим пользователям, не себе."""
        if record["user_id"] == self.user_id:
            return False
        return self.can_adjust_rep()

    def can_upload_skin(self, faction_id: int) -> bool:
        return (
            self.is_admin or self.is_supervisor or self.is_leader
        ) and self.manage_faction(faction_id)

    def can_approve_skins(self) -> bool:
        return self.is_admin or self.is_supervisor

    def can_manage_watchers(self) -> bool:
        return self.is_admin or self.is_supervisor


def resolve_access(user_id: int, group_chat_id: int) -> Access:
    """Определяет роль пользователя в конкретной группе."""
    group_chat_id = int(group_chat_id or 0)
    access = Access(user_id=user_id, group_chat_id=group_chat_id)
    owner = is_owner(user_id)
    explicit_role = get_explicit_role(user_id)

    with get_db() as conn:
        if group_chat_id:
            fcond = "f.group_chat_id=?"
            fparams = (group_chat_id,)
        else:
            fcond = "f.group_chat_id IS NULL"
            fparams = ()

        faction_ids = {
            int(r[0])
            for r in conn.execute(
                f"SELECT f.id FROM factions f WHERE {fcond}", fparams
            ).fetchall()
        }

        if owner or user_id in PANEL_ADMIN_IDS or explicit_role == "admin":
            access.role = "admin"
            access.faction_ids = faction_ids
            return access

        bot_role = 0
        if group_chat_id:
            row = conn.execute(
                "SELECT MAX(role) FROM roles WHERE user_id=? AND chat_id=?",
                (user_id, group_chat_id),
            ).fetchone()
            bot_role = int(row[0] or 0) if row else 0
            if not bot_role:
                row = conn.execute(
                    "SELECT r.role FROM roles r "
                    "JOIN chat_targets ct ON ct.chat_id=r.chat_id "
                    "WHERE r.user_id=? AND COALESCE(ct.group_chat_id, ct.chat_id)=? "
                    "ORDER BY r.role DESC LIMIT 1",
                    (user_id, group_chat_id),
                ).fetchone()
                bot_role = int(row[0] or 0) if row else 0

        watcher = conn.execute(
            f"SELECT 1 FROM watchers w JOIN factions f ON f.id=w.faction_id "
            f"WHERE w.user_id=? AND {fcond} LIMIT 1",
            (user_id, *fparams),
        ).fetchone() is not None

        if explicit_role == "supervisor" or bot_role >= 2 or bot_role == 1 or watcher:
            access.role = "supervisor"
            access.faction_ids = faction_ids
            return access

        leader_rows = conn.execute(
            f"SELECT l.rank, l.faction_id FROM leaders l "
            f"JOIN factions f ON f.id=l.faction_id "
            f"WHERE l.user_id=? AND l.is_active=1 AND {fcond}",
            (user_id, *fparams),
        ).fetchall()
        if leader_rows:
            access.faction_ids = {int(r["faction_id"]) for r in leader_rows}
            access.role = (
                "leader"
                if any(_is_leader_rank(r["rank"]) for r in leader_rows)
                else "deputy"
            )
            return access

    return access
