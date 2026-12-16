"""Account status, durable key revocations and revocable Cogito sessions."""

import secrets
import sqlite3
import time
from datetime import UTC, datetime

from fastapi import HTTPException

from ego_server import config, vibe_gateway
from ego_server.admin_audit import audit
from ego_server.auth import create_token
from ego_server.service_settings import load_settings


def now() -> str:
    return datetime.now(UTC).isoformat()


def lock_account(db: sqlite3.Connection, actor: dict, user_id: str) -> sqlite3.Row:
    """Re-check the actor and target under the same lock as the write."""
    db.execute("BEGIN IMMEDIATE")
    if authenticated_user(db, actor)["role"] != "admin":
        raise HTTPException(403, "Требуется роль администратора")
    row = db.execute(
        """SELECT s.id, s.username, s.role, COALESCE(a.status, 'active') AS status
           FROM students s LEFT JOIN account_state a ON s.id=a.user_id WHERE s.id=?""",
        (user_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Пользователь не найден")
    return row


def keep_active_admin(db: sqlite3.Connection, user: sqlite3.Row) -> None:
    if user["role"] != "admin" or user["status"] != "active":
        return
    other_admin = db.execute(
        """SELECT 1 FROM students s LEFT JOIN account_state a ON a.user_id=s.id
           WHERE s.role='admin' AND COALESCE(a.status, 'active')='active' AND s.id<>? LIMIT 1""",
        (user["id"],),
    ).fetchone()
    if not other_admin:
        raise HTTPException(409, "Сначала назначь другого активного администратора")


def cancel_approvals(db: sqlite3.Connection, user_id: str) -> None:
    db.execute(
        "UPDATE forgejo_link_approvals SET status='expired' WHERE status='pending' "
        "AND (user_id=? OR id IN (SELECT approval_id FROM account_forgejo_requests WHERE approved_by=?))",
        (user_id, user_id),
    )


def user_summaries(db: sqlite3.Connection, actor: dict, *, students_only: bool) -> list[dict]:
    from ego_server.learning import supervised_ids
    from ego_server.review_progress import student_summaries

    scope = supervised_ids(db, actor)
    if scope is not None and not scope:
        return []
    stats = student_summaries(db)
    rows = db.execute(
        """SELECT s.id, s.username, s.role, s.last_login_at,
                  COALESCE(a.status, 'active') AS status, k.status AS key_status
           FROM students s
           LEFT JOIN account_state a ON s.id=a.user_id
           LEFT JOIN account_key_revocations k ON s.id=k.user_id
           WHERE (?=0 OR s.role='student')
           ORDER BY s.username COLLATE NOCASE, s.id""",
        (int(students_only),),
    )
    entries = []
    for row in rows:
        if scope is not None and row["id"] not in scope:
            continue
        summary = stats.get(row["id"], {})
        entries.append({
            "student_id": row["id"], "username": row["username"], "role": row["role"],
            "status": row["status"], "last_login_at": row["last_login_at"],
            "key_status": row["key_status"], "last_activity": summary.get("last_activity"),
            **{name: summary.get(name, 0) for name in (
                "tasks_total", "tasks_passed", "tasks_partial", "tasks_failed", "tasks_defense",
            )},
        })
    return entries


def ensure_active(db: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = db.execute(
        """SELECT s.id, s.username, s.role, COALESCE(a.status, 'active') AS status,
                  COALESCE(a.session_version, 0) AS session_version
           FROM students s LEFT JOIN account_state a ON s.id=a.user_id WHERE s.id=?""",
        (user_id,),
    ).fetchone()
    if row is None or row["status"] != "active":
        raise HTTPException(401, "Учётная запись недоступна")
    return row


def authenticated_user(db: sqlite3.Connection, claims: dict) -> dict:
    row = ensure_active(db, claims.get("sub"))
    if claims.get("session_version", 0) != row["session_version"]:
        raise HTTPException(401, "Сеанс завершён")
    if "sid" in claims:
        active = db.execute(
            "SELECT 1 FROM account_sessions WHERE id=? AND user_id=? "
            "AND revoked_at IS NULL AND expires_at>?",
            (claims["sid"], row["id"], int(time.time())),
        ).fetchone()
        if not active:
            raise HTTPException(401, "Сеанс завершён")
    return {**claims, "username": row["username"], "role": row["role"]}


def issue_session(db: sqlite3.Connection, user_id: str, method: str) -> str:
    """Issue a single revocable token in the current login transaction."""
    user = ensure_active(db, user_id)
    sid = secrets.token_hex(16)
    created = int(time.time())
    lifetime = load_settings(db).session_minutes * 60
    db.execute("DELETE FROM account_sessions WHERE user_id=? AND expires_at<=?", (user_id, created))
    db.execute(
        "INSERT INTO account_sessions(id,user_id,method,created_at,expires_at) VALUES (?,?,?,?,?)",
        (sid, user_id, method, created, created + lifetime),
    )
    db.execute("UPDATE students SET last_login_at=? WHERE id=?", (now(), user_id))
    return create_token(
        user_id=user_id, username=user["username"], role=user["role"],
        auth_method=method, session_version=user["session_version"], session_id=sid,
        expires_in_seconds=lifetime,
    )


def revoke_sessions(db: sqlite3.Connection, user_id: str, actor: str) -> None:
    db.execute(
        """INSERT INTO account_state(user_id, session_version, updated_at, updated_by)
           VALUES (?, 1, ?, ?) ON CONFLICT(user_id) DO UPDATE SET
           session_version = account_state.session_version + 1""",
        (user_id, now(), actor),
    )
    db.execute(
        "UPDATE account_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
        (int(time.time()), user_id),
    )
    db.execute("DELETE FROM oauth_flows WHERE user_id=?", (user_id,))
    db.execute("DELETE FROM editor_login_flows WHERE user_id=?", (user_id,))


def key_access_suspended(db: sqlite3.Connection, user_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM account_key_revocations WHERE user_id=?", (user_id,)
    ).fetchone() is not None


def clear_key_suspension(db: sqlite3.Connection, user_id: str) -> None:
    db.execute("DELETE FROM account_key_revocations WHERE user_id=?", (user_id,))


def suspend_key(db: sqlite3.Connection, user_id: str, status: str = "pending") -> None:
    db.execute(
        """INSERT INTO account_key_revocations(user_id,status,updated_at) VALUES (?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at""",
        (user_id, status, now()),
    )


def finish_revocation(db: sqlite3.Connection, user_id: str, actor: str) -> str | None:
    """Local suspension was committed first. Serialize retries with explicit grants."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not key_access_suspended(db, user_id):
            return None
        pilot = config.settings.vibe
        if pilot is None:
            status = "unconfigured"
        else:
            try:
                vibe_gateway.revoke_student_key(pilot, user_id)
            except vibe_gateway.GatewayError:
                status = "failed"
            else:
                status = "revoked"
        suspend_key(db, user_id, status)
        audit(db, actor, "Отзыв ключа Pi", "Пользователь", user_id, {"status": status})
    return status


def set_status(db: sqlite3.Connection, actor: dict, user_id: str, status: str, reason: str) -> dict:
    with db:
        user = lock_account(db, actor, user_id)
        if user["status"] == status:
            return {"status": status}
        if status != "active":
            keep_active_admin(db, user)
            revoke_sessions(db, user_id, actor["sub"])
            cancel_approvals(db, user_id)
            suspend_key(db, user_id)
        db.execute(
            """UPDATE account_state SET status=?,reason=?,updated_at=?,updated_by=?
               WHERE user_id=?""",
            (status, reason, now(), actor["sub"], user_id),
        )
        audit(db, actor["sub"], "Смена статуса", "Пользователь", user_id,
              {"before": user["status"], "after": status, "reason": reason})
    if status != "active":
        finish_revocation(db, user_id, actor["sub"])
    return {"status": status}
