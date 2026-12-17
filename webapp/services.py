import datetime
import os
import sqlite3
import uuid

from config import SKIN_DIR, SKIN_MAX_FILES, SKIN_REP_REWARD
from db import get_db
from webapp.auth import get_owner_id, now_iso
from webapp.vk import kick_from_group

ALLOWED_SKIN_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _rows(rows):
    return [dict(r) for r in rows]


def log_action(conn, user_id, group_chat_id, action: str, details: str = ""):
    conn.execute(
        "INSERT INTO panel_audit "
        "(user_id, group_chat_id, action, details, created_at) VALUES (?,?,?,?,?)",
        (user_id, group_chat_id, action, details, now_iso()),
    )


# ============================================================
#  Лидеры и замы
# ============================================================
def _group_sql(group_chat_id, alias="f"):
    if group_chat_id:
        return f"{alias}.group_chat_id=?", (int(group_chat_id),)
    return f"{alias}.group_chat_id IS NULL", ()


def list_leaders(group_chat_id, rank=None, faction_id=None):
    cond, params = _group_sql(group_chat_id, "f")
    sql = (
        "SELECT l.id, l.user_id, l.faction_id, l.rank, l.appointed_at, "
        "l.removed_at, l.inactive, l.inactive_until, l.extra_rep, "
        "l.appoint_type, l.is_active, "
        "f.name AS faction_name, f.max_days, f.server_id, "
        "s.name AS server_name, f.group_chat_id, "
        "(SELECT COUNT(*) FROM punishments p WHERE p.leader_id=l.id "
        " AND p.ptype='v' AND p.active=1) AS v_count, "
        "(SELECT COUNT(*) FROM punishments p WHERE p.leader_id=l.id "
        " AND p.ptype='p' AND p.active=1) AS p_count "
        "FROM leaders l JOIN factions f ON f.id=l.faction_id "
        "JOIN servers s ON s.id=f.server_id "
        f"WHERE l.is_active=1 AND {cond}"
    )
    args = list(params)
    if rank == "leader":
        sql += " AND LOWER(l.rank) IN ('leader', 'лидер')"
    elif rank == "deputy":
        sql += " AND LOWER(l.rank)='deputy'"
    if faction_id:
        sql += " AND l.faction_id=?"
        args.append(int(faction_id))
    sql += (
        " ORDER BY f.name COLLATE NOCASE, "
        "CASE WHEN LOWER(l.rank) IN ('leader', 'лидер') THEN 0 ELSE 1 END, l.id"
    )
    now = datetime.datetime.now()
    with get_db() as conn:
        rows = _rows(conn.execute(sql, args).fetchall())
    for row in rows:
        if row["inactive_until"]:
            try:
                until = datetime.date.fromisoformat(row["inactive_until"][:10])
                row["days_to_return"] = (until - now.date()).days
            except ValueError:
                row["days_to_return"] = None
        else:
            row["days_to_return"] = None
        try:
            appointed = datetime.datetime.fromisoformat(row["appointed_at"])
            row["days_on"] = max((now - appointed).days, 0)
            max_days = int(row["max_days"] or 0)
            if max_days > 0:
                planned = appointed + datetime.timedelta(days=max_days)
                row["planned_date"] = planned.strftime("%d.%m.%Y")
                row["days_left"] = (planned.date() - now.date()).days
            else:
                row["planned_date"] = "не ограничена"
                row["days_left"] = None
            row["appointed_str"] = appointed.strftime("%d.%m.%Y")
        except (TypeError, ValueError):
            row["days_on"] = 0
            row["planned_date"] = "—"
            row["days_left"] = None
            row["appointed_str"] = "—"
    return rows


def get_record(record_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT l.*, f.name AS faction_name, f.group_chat_id, "
            "f.max_days, f.server_id, s.name AS server_name "
            "FROM leaders l JOIN factions f ON f.id=l.faction_id "
            "JOIN servers s ON s.id=f.server_id WHERE l.id=?",
            (record_id,),
        ).fetchone()
    return dict(row) if row else None


async def dismiss_record(record_id: int, reason: str, actor_id: int):
    record = get_record(record_id)
    if not record:
        raise ValueError("Запись о должности не найдена.")
    if not record["is_active"]:
        raise ValueError("Эта должность уже снята.")
    if record["user_id"] == actor_id:
        raise ValueError("Нельзя снять с должности самого себя.")
    reason = (reason or "").strip() or "Не указана"
    now = now_iso()
    group_chat_id = record["group_chat_id"] or 0
    with get_db() as conn:
        conn.execute(
            "UPDATE leaders SET is_active=0, removed_at=?, inactive=0, "
            "inactive_until=NULL WHERE id=?",
            (now, record_id),
        )
        cond, params = _group_sql(group_chat_id, "f")
        remaining = conn.execute(
            "SELECT COUNT(*) FROM leaders l JOIN factions f ON f.id=l.faction_id "
            f"WHERE l.user_id=? AND l.is_active=1 AND {cond}",
            (record["user_id"], *params),
        ).fetchone()[0]
        log_action(
            conn,
            actor_id,
            group_chat_id,
            "Снятие с должности",
            f"Пользователь id{record['user_id']}, фракция «{record['faction_name']}», "
            f"должность {record['rank']}, причина: {reason}",
        )
    kicked, failed = [], []
    if remaining == 0 and record["user_id"] != get_owner_id():
        kicked, failed = await kick_from_group(group_chat_id, record["user_id"])
    return {
        "record": record,
        "remaining": remaining,
        "kicked": kicked,
        "failed": failed,
    }


def set_inactive(record_id: int, until_date: str, actor_id: int):
    record = get_record(record_id)
    if not record:
        raise ValueError("Запись о должности не найдена.")
    if not record["is_active"]:
        raise ValueError("Нельзя менять неактив у снятой должности.")
    until_date = (until_date or "").strip()
    if until_date:
        try:
            parsed = datetime.date.fromisoformat(until_date)
        except ValueError:
            raise ValueError("Дата возврата указана неверно.")
        if parsed < datetime.date.today():
            raise ValueError("Дата возврата не может быть в прошлом.")
        inactive, stored = 1, parsed.isoformat()
        details = (
            f"Пользователь id{record['user_id']}, фракция «{record['faction_name']}»: "
            f"неактив до {parsed.strftime('%d.%m.%Y')}"
        )
    else:
        inactive, stored = 0, None
        details = (
            f"Пользователь id{record['user_id']}, фракция «{record['faction_name']}»: "
            "возврат в актив"
        )
    with get_db() as conn:
        conn.execute(
            "UPDATE leaders SET inactive=?, inactive_until=? WHERE id=?",
            (inactive, stored, record_id),
        )
        log_action(
            conn, actor_id, record["group_chat_id"] or 0, "Неактив", details
        )


def adjust_rep(record_id: int, delta: int, actor_id: int):
    record = get_record(record_id)
    if not record:
        raise ValueError("Запись о должности не найдена.")
    if not record["is_active"]:
        raise ValueError("Нельзя менять репутацию у снятой должности.")
    if record["user_id"] == actor_id:
        raise ValueError("Нельзя менять репутацию самому себе.")
    if delta == 0:
        raise ValueError("Укажите изменение репутации (например, +5 или -3).")
    with get_db() as conn:
        conn.execute(
            "UPDATE leaders SET extra_rep = COALESCE(extra_rep, 0) + ? WHERE id=?",
            (delta, record_id),
        )
        new_value = conn.execute(
            "SELECT extra_rep FROM leaders WHERE id=?", (record_id,)
        ).fetchone()[0]
        log_action(
            conn,
            actor_id,
            record["group_chat_id"] or 0,
            "Репутация",
            f"Пользователь id{record['user_id']}, фракция «{record['faction_name']}»: "
            f"{delta:+d} (итого {new_value})",
        )
    return new_value


def process_expired_inactivity():
    """Возвращает в актив тех, у кого наступила дата возврата."""
    today = datetime.date.today().isoformat()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT l.id, l.user_id, f.group_chat_id, f.name AS faction_name "
            "FROM leaders l JOIN factions f ON f.id=l.faction_id "
            "WHERE l.is_active=1 AND l.inactive=1 "
            "AND l.inactive_until IS NOT NULL AND substr(l.inactive_until, 1, 10) <= ?",
            (today,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE leaders SET inactive=0, inactive_until=NULL WHERE id=?",
                (row["id"],),
            )
            log_action(
                conn,
                None,
                row["group_chat_id"] or 0,
                "Автовозврат из неактива",
                f"Пользователь id{row['user_id']}, фракция «{row['faction_name']}»",
            )
    return len(rows)


# ============================================================
#  Следящие
# ============================================================
def list_watchers(group_chat_id):
    cond, params = _group_sql(group_chat_id, "f")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT w.id, w.user_id, w.faction_id, w.added_by, w.added_at, "
            "f.name AS faction_name, s.name AS server_name "
            "FROM watchers w JOIN factions f ON f.id=w.faction_id "
            "JOIN servers s ON s.id=f.server_id "
            f"WHERE {cond} ORDER BY f.name COLLATE NOCASE, w.id",
            params,
        ).fetchall()
    return _rows(rows)


def add_watcher(group_chat_id, user_id: int, faction_id: int, actor_id: int):
    if not user_id or user_id <= 0:
        raise ValueError("Укажите пользователя ВКонтакте.")
    faction = get_faction(faction_id)
    if not faction or (faction["group_chat_id"] or 0) != int(group_chat_id or 0):
        raise ValueError("Фракция не найдена в этой группе.")
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO watchers (user_id, faction_id, added_by, added_at) "
                "VALUES (?,?,?,?)",
                (user_id, faction_id, actor_id, now_iso()),
            )
            log_action(
                conn,
                actor_id,
                group_chat_id,
                "Добавлен следящий",
                f"id{user_id} → фракция «{faction['name']}»",
            )
    except sqlite3.IntegrityError:
        raise ValueError("Этот пользователь уже следит за данной фракцией.")


def remove_watcher(watcher_id: int, group_chat_id, actor_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT w.id, w.user_id, w.faction_id, f.name AS faction_name, "
            "f.group_chat_id FROM watchers w JOIN factions f ON f.id=w.faction_id "
            "WHERE w.id=?",
            (watcher_id,),
        ).fetchone()
        if not row or (row["group_chat_id"] or 0) != int(group_chat_id or 0):
            raise ValueError("Следящий не найден.")
        conn.execute("DELETE FROM watchers WHERE id=?", (watcher_id,))
        log_action(
            conn,
            actor_id,
            group_chat_id,
            "Удалён следящий",
            f"id{row['user_id']} — фракция «{row['faction_name']}»",
        )


# ============================================================
#  Серверы
# ============================================================
def list_servers(group_chat_id):
    cond, params = _group_sql(group_chat_id, "f")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT s.id, s.name, "
            "(SELECT COUNT(*) FROM factions fx WHERE fx.server_id=s.id) AS factions_total, "
            f"(SELECT COUNT(*) FROM factions f WHERE f.server_id=s.id AND {cond}) "
            "AS factions_group, "
            "(SELECT COUNT(*) FROM group_servers gs WHERE gs.server_id=s.id "
            " AND gs.group_chat_id=?) AS mapped "
            "FROM servers s ORDER BY s.name COLLATE NOCASE, s.id",
            (*params, int(group_chat_id or 0)),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["linked"] = bool(item["mapped"]) or item["factions_group"] > 0
        result.append(item)
    return result


def create_server(name: str):
    name = (name or "").strip()
    if not name:
        raise ValueError("Укажите название сервера.")
    if len(name) > 100:
        raise ValueError("Слишком длинное название сервера.")
    try:
        with get_db() as conn:
            if conn.execute(
                "SELECT 1 FROM servers WHERE LOWER(name)=LOWER(?)", (name,)
            ).fetchone():
                raise ValueError(f"Сервер «{name}» уже есть в базе.")
            cur = conn.execute("INSERT INTO servers (name) VALUES (?)", (name,))
            return cur.lastrowid
    except sqlite3.IntegrityError:
        raise ValueError(f"Сервер «{name}» уже есть в базе.")


def link_server(group_chat_id, server_id: int, actor_id: int):
    with get_db() as conn:
        server = conn.execute(
            "SELECT id, name FROM servers WHERE id=?", (server_id,)
        ).fetchone()
        if not server:
            raise ValueError("Сервер не найден.")
        conn.execute(
            "INSERT OR IGNORE INTO group_servers (group_chat_id, server_id, added_at) "
            "VALUES (?,?,?)",
            (int(group_chat_id or 0), server_id, now_iso()),
        )
        log_action(
            conn,
            actor_id,
            group_chat_id,
            "Сервер привязан",
            f"Сервер «{server['name']}» (#{server_id})",
        )


def unlink_server(group_chat_id, server_id: int, actor_id: int):
    group_chat_id = int(group_chat_id or 0)
    cond, params = _group_sql(group_chat_id, "f")
    with get_db() as conn:
        server = conn.execute(
            "SELECT id, name FROM servers WHERE id=?", (server_id,)
        ).fetchone()
        if not server:
            raise ValueError("Сервер не найден.")
        used = conn.execute(
            f"SELECT COUNT(*) FROM factions f WHERE f.server_id=? AND {cond}",
            (server_id, *params),
        ).fetchone()[0]
        if used:
            raise ValueError(
                "На сервере ещё есть фракции этой группы — сначала удалите их."
            )
        conn.execute(
            "DELETE FROM group_servers WHERE group_chat_id=? AND server_id=?",
            (group_chat_id, server_id),
        )
        log_action(
            conn,
            actor_id,
            group_chat_id,
            "Сервер отвязан",
            f"Сервер «{server['name']}» (#{server_id})",
        )


# ============================================================
#  Фракции
# ============================================================
def list_factions(group_chat_id):
    cond, params = _group_sql(group_chat_id, "f")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT f.id, f.name, f.server_id, f.max_days, f.group_chat_id, "
            "s.name AS server_name, "
            "(SELECT COUNT(*) FROM leaders l WHERE l.faction_id=f.id "
            " AND l.is_active=1 AND LOWER(l.rank) IN ('leader', 'лидер')) AS leaders_count, "
            "(SELECT COUNT(*) FROM leaders l WHERE l.faction_id=f.id "
            " AND l.is_active=1 AND LOWER(l.rank)='deputy') AS deputies_count, "
            "(SELECT COUNT(*) FROM skins sk WHERE sk.faction_id=f.id "
            " AND sk.status='pending') AS pending_skins "
            "FROM factions f JOIN servers s ON s.id=f.server_id "
            f"WHERE {cond} ORDER BY f.name COLLATE NOCASE, f.id",
            params,
        ).fetchall()
    return _rows(rows)


def get_faction(faction_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT f.*, s.name AS server_name FROM factions f "
            "JOIN servers s ON s.id=f.server_id WHERE f.id=?",
            (faction_id,),
        ).fetchone()
    return dict(row) if row else None


def create_faction(group_chat_id, server_id: int, name: str, max_days: int):
    name = (name or "").strip()
    if not name:
        raise ValueError("Укажите название фракции.")
    if len(name) > 100:
        raise ValueError("Слишком длинное название фракции.")
    try:
        max_days = int(max_days or 0)
    except (TypeError, ValueError):
        raise ValueError("Максимальный срок должен быть числом дней.")
    if max_days < 0:
        raise ValueError("Максимальный срок не может быть отрицательным.")
    group_chat_id = int(group_chat_id or 0)
    with get_db() as conn:
        server = conn.execute(
            "SELECT id, name FROM servers WHERE id=?", (server_id,)
        ).fetchone()
        if not server:
            raise ValueError("Сначала выберите сервер.")
        if conn.execute(
            f"SELECT 1 FROM factions f WHERE f.server_id=? AND {_group_sql(group_chat_id, 'f')[0]} "
            "AND LOWER(f.name)=LOWER(?)",
            (server_id, *_group_sql(group_chat_id, "f")[1], name),
        ).fetchone():
            raise ValueError(
                f"Фракция «{name}» уже есть на сервере «{server['name']}» в этой группе."
            )
        cur = conn.execute(
            "INSERT INTO factions (server_id, name, max_days, group_chat_id) "
            "VALUES (?,?,?,?)",
            (server_id, name, max_days, group_chat_id or None),
        )
        conn.execute(
            "INSERT OR IGNORE INTO group_servers (group_chat_id, server_id, added_at) "
            "VALUES (?,?,?)",
            (group_chat_id, server_id, now_iso()),
        )
        return cur.lastrowid


def update_faction_max_days(faction_id: int, group_chat_id, max_days: int):
    try:
        max_days = int(max_days or 0)
    except (TypeError, ValueError):
        raise ValueError("Максимальный срок должен быть числом дней.")
    if max_days < 0:
        raise ValueError("Максимальный срок не может быть отрицательным.")
    faction = get_faction(faction_id)
    if not faction or (faction["group_chat_id"] or 0) != int(group_chat_id or 0):
        raise ValueError("Фракция не найдена в этой группе.")
    with get_db() as conn:
        conn.execute(
            "UPDATE factions SET max_days=? WHERE id=?", (max_days, faction_id)
        )


def delete_faction(faction_id: int, group_chat_id, actor_id: int):
    faction = get_faction(faction_id)
    if not faction or (faction["group_chat_id"] or 0) != int(group_chat_id or 0):
        raise ValueError("Фракция не найдена в этой группе.")
    files = []
    with get_db() as conn:
        files = [
            r[0]
            for r in conn.execute(
                "SELECT filename FROM skins WHERE faction_id=?", (faction_id,)
            ).fetchall()
        ]
        conn.execute(
            "DELETE FROM punishments WHERE leader_id IN "
            "(SELECT id FROM leaders WHERE faction_id=?)",
            (faction_id,),
        )
        conn.execute("DELETE FROM leaders WHERE faction_id=?", (faction_id,))
        conn.execute("DELETE FROM watchers WHERE faction_id=?", (faction_id,))
        conn.execute("DELETE FROM skins WHERE faction_id=?", (faction_id,))
        conn.execute("DELETE FROM factions WHERE id=?", (faction_id,))
        log_action(
            conn,
            actor_id,
            group_chat_id,
            "Удаление фракции",
            f"«{faction['name']}» ({faction['server_name']})",
        )
    for filename in files:
        try:
            os.remove(os.path.join(SKIN_DIR, filename))
        except OSError:
            pass


# ============================================================
#  Скины и репутация
# ============================================================
def list_skins(group_chat_id, faction_ids=None, status=None):
    cond, params = _group_sql(group_chat_id, "f")
    sql = (
        "SELECT sk.id, sk.user_id, sk.faction_id, sk.filename, sk.original_name, "
        "sk.status, sk.comment, sk.uploaded_at, sk.reviewed_by, sk.reviewed_at, "
        "sk.rep_awarded, sk.batch_id, f.name AS faction_name, s.name AS server_name "
        "FROM skins sk JOIN factions f ON f.id=sk.faction_id "
        "JOIN servers s ON s.id=f.server_id "
        f"WHERE {cond}"
    )
    args = list(params)
    if faction_ids is not None:
        faction_ids = [int(x) for x in faction_ids]
        if not faction_ids:
            return []
        sql += f" AND f.id IN ({','.join('?' * len(faction_ids))})"
        args.extend(faction_ids)
    if status in ("pending", "approved", "rejected"):
        sql += " AND sk.status=?"
        args.append(status)
    sql += (
        " ORDER BY CASE sk.status WHEN 'pending' THEN 0 ELSE 1 END, sk.id DESC"
    )
    with get_db() as conn:
        rows = conn.execute(sql, args).fetchall()
    result = []
    for row in _rows(rows):
        try:
            dt = datetime.datetime.fromisoformat(row["uploaded_at"])
            row["uploaded_str"] = dt.strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            row["uploaded_str"] = "—"
        result.append(row)
    return result


def get_skin(skin_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT sk.id, sk.user_id, sk.faction_id, sk.filename, "
            "sk.original_name, sk.status, sk.comment, sk.uploaded_at, "
            "sk.reviewed_by, sk.reviewed_at, sk.rep_awarded, sk.batch_id, "
            "f.name AS faction_name, COALESCE(f.group_chat_id, 0) AS group_chat_id "
            "FROM skins sk JOIN factions f ON f.id=sk.faction_id WHERE sk.id=?",
            (skin_id,),
        ).fetchone()
    return dict(row) if row else None


def save_skins_upload(user_id: int, faction_id: int, files):
    """Сохраняет одну заявку из одного или нескольких файлов.

    files — список кортежей (original_name, data). Все файлы заявки получают
    общий batch_id, проверяются и одобряются вместе; репутация начисляется
    один раз за заявку.
    """
    faction = get_faction(faction_id)
    if not faction:
        raise ValueError("Фракция не найдена.")
    files = list(files or [])
    if not files:
        raise ValueError("Выберите файл скина.")
    if len(files) > SKIN_MAX_FILES:
        raise ValueError(
            f"За один раз можно загрузить не более {SKIN_MAX_FILES} файлов."
        )
    for original_name, data in files:
        name = (original_name or "").strip() or "файл"
        ext = os.path.splitext(original_name or "")[1].lower()
        if ext not in ALLOWED_SKIN_EXT:
            raise ValueError(
                f"Файл «{name}»: можно загрузить только PNG, JPG или WEBP."
            )
        if not data:
            raise ValueError(f"Файл «{name}» пустой.")

    batch_id = uuid.uuid4().hex
    os.makedirs(SKIN_DIR, exist_ok=True)
    saved = []
    try:
        for original_name, data in files:
            ext = os.path.splitext(original_name or "")[1].lower()
            filename = f"{uuid.uuid4().hex}{ext}"
            path = os.path.join(SKIN_DIR, filename)
            with open(path, "wb") as fh:
                fh.write(data)
            saved.append((filename, (original_name or "")[:255], path))
        with get_db() as conn:
            uploaded_at = now_iso()
            ids = []
            for filename, original_name, _path in saved:
                cur = conn.execute(
                    "INSERT INTO skins "
                    "(user_id, faction_id, group_chat_id, filename, original_name, "
                    "status, uploaded_at, batch_id) "
                    "VALUES (?,?,?,?,?,'pending',?,?)",
                    (
                        user_id,
                        faction_id,
                        faction["group_chat_id"],
                        filename,
                        original_name,
                        uploaded_at,
                        batch_id,
                    ),
                )
                ids.append(cur.lastrowid)
        return {"batch_id": batch_id, "ids": ids}
    except Exception:
        for _filename, _original_name, path in saved:
            try:
                os.remove(path)
            except OSError:
                pass
        raise


def save_skin_upload(user_id: int, faction_id: int, original_name: str, data: bytes):
    """Совместимость: загрузка одного файла (создаёт заявку из одного файла)."""
    result = save_skins_upload(user_id, faction_id, [(original_name, data)])
    return result["ids"][0]


def review_skin(skin_id: int, approve: bool, comment: str, reviewer_id: int):
    skin = get_skin(skin_id)
    if not skin:
        raise ValueError("Скин не найден.")
    comment = (comment or "").strip()[:500]
    if not approve and not comment:
        raise ValueError("Укажите причину отклонения.")
    group_chat_id = skin["group_chat_id"] or 0
    awarded = 0
    reviewed_at = now_iso()
    with get_db() as conn:
        if skin["batch_id"]:
            rows = conn.execute(
                "SELECT id, status FROM skins WHERE batch_id=? ORDER BY id",
                (skin["batch_id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, status FROM skins WHERE id=?", (skin_id,)
            ).fetchall()
        pending_ids = [r["id"] for r in rows if r["status"] == "pending"]
        if not pending_ids:
            raise ValueError("Этот скин уже проверен.")
        primary_id = pending_ids[0]
        files_note = f", файлов: {len(pending_ids)}" if len(pending_ids) > 1 else ""
        if approve:
            leader = conn.execute(
                "SELECT id FROM leaders WHERE user_id=? AND faction_id=? "
                "AND is_active=1 ORDER BY "
                "CASE WHEN LOWER(rank) IN ('leader', 'лидер') THEN 0 ELSE 1 END, "
                "id DESC LIMIT 1",
                (skin["user_id"], skin["faction_id"]),
            ).fetchone()
            if leader:
                awarded = int(SKIN_REP_REWARD or 0)
                conn.execute(
                    "UPDATE leaders SET extra_rep = COALESCE(extra_rep, 0) + ? "
                    "WHERE id=?",
                    (awarded, leader["id"]),
                )
            for sid in pending_ids:
                conn.execute(
                    "UPDATE skins SET status='approved', comment=?, reviewed_by=?, "
                    "reviewed_at=?, rep_awarded=? WHERE id=?",
                    (
                        comment or None,
                        reviewer_id,
                        reviewed_at,
                        awarded if sid == primary_id else 0,
                        sid,
                    ),
                )
            details = (
                f"Скин #{primary_id} (id{skin['user_id']}, «{skin['faction_name']}»"
                f"{files_note}) одобрен, репутация +{awarded}"
            )
            action = "Скин одобрен"
        else:
            placeholders = ",".join("?" * len(pending_ids))
            conn.execute(
                "UPDATE skins SET status='rejected', comment=?, reviewed_by=?, "
                f"reviewed_at=?, rep_awarded=0 WHERE id IN ({placeholders})",
                (comment, reviewer_id, reviewed_at, *pending_ids),
            )
            details = (
                f"Скин #{primary_id} (id{skin['user_id']}, «{skin['faction_name']}»"
                f"{files_note}) отклонён: {comment}"
            )
            action = "Скин отклонён"
        log_action(conn, reviewer_id, group_chat_id, action, details)
    return {"skin": skin, "awarded": awarded, "files": len(pending_ids)}


# ============================================================
#  Доступ к панели
# ============================================================
def list_panel_roles():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id, role, granted_by, granted_at FROM panel_roles "
            "ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, user_id"
        ).fetchall()
    return _rows(rows)


def grant_panel_role(user_id: int, role: str, actor_id: int):
    if role not in ("admin", "supervisor"):
        raise ValueError("Неизвестная роль. Доступны: администратор или следящий.")
    if not user_id or user_id <= 0:
        raise ValueError("Укажите пользователя ВКонтакте.")
    with get_db() as conn:
        conn.execute(
            "INSERT INTO panel_roles (user_id, role, granted_by, granted_at) "
            "VALUES (?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "role=excluded.role, granted_by=excluded.granted_by, "
            "granted_at=excluded.granted_at",
            (user_id, role, actor_id, now_iso()),
        )
        log_action(
            conn,
            actor_id,
            None,
            "Выдан доступ к панели",
            f"id{user_id}: роль {role}",
        )


def revoke_panel_role(user_id: int, actor_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT role FROM panel_roles WHERE user_id=?", (user_id,)
        ).fetchone()
        if not row:
            raise ValueError("У пользователя нет назначенной роли в панели.")
        conn.execute("DELETE FROM panel_roles WHERE user_id=?", (user_id,))
        log_action(
            conn,
            actor_id,
            None,
            "Отозван доступ к панели",
            f"id{user_id}: была роль {row['role']}",
        )


# ============================================================
#  Журнал и статистика
# ============================================================
def list_audit(group_chat_id=None, limit: int = 100):
    sql = (
        "SELECT id, user_id, group_chat_id, action, details, created_at "
        "FROM panel_audit"
    )
    args = []
    if group_chat_id is not None:
        sql += " WHERE group_chat_id=?"
        args.append(int(group_chat_id or 0))
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    with get_db() as conn:
        rows = conn.execute(sql, args).fetchall()
    result = []
    for row in _rows(rows):
        try:
            dt = datetime.datetime.fromisoformat(row["created_at"])
            row["created_str"] = dt.strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            row["created_str"] = "—"
        result.append(row)
    return result


def group_stats(group_chat_id):
    cond, params = _group_sql(group_chat_id, "f")
    with get_db() as conn:
        stats = {
            "leaders": conn.execute(
                f"SELECT COUNT(*) FROM leaders l JOIN factions f ON f.id=l.faction_id "
                f"WHERE l.is_active=1 AND LOWER(l.rank) IN ('leader', 'лидер') AND {cond}",
                params,
            ).fetchone()[0],
            "deputies": conn.execute(
                f"SELECT COUNT(*) FROM leaders l JOIN factions f ON f.id=l.faction_id "
                f"WHERE l.is_active=1 AND LOWER(l.rank)='deputy' AND {cond}",
                params,
            ).fetchone()[0],
            "watchers": conn.execute(
                f"SELECT COUNT(*) FROM watchers w JOIN factions f ON f.id=w.faction_id "
                f"WHERE {cond}",
                params,
            ).fetchone()[0],
            "factions": conn.execute(
                f"SELECT COUNT(*) FROM factions f WHERE {cond}", params
            ).fetchone()[0],
            "servers": conn.execute(
                "SELECT COUNT(*) FROM servers"
            ).fetchone()[0],
            "pending_skins": conn.execute(
                f"SELECT COUNT(*) FROM skins sk JOIN factions f ON f.id=sk.faction_id "
                f"WHERE sk.status='pending' AND {cond}",
                params,
            ).fetchone()[0],
            "inactive": conn.execute(
                f"SELECT COUNT(*) FROM leaders l JOIN factions f ON f.id=l.faction_id "
                f"WHERE l.is_active=1 AND l.inactive=1 AND {cond}",
                params,
            ).fetchone()[0],
        }
    return stats
