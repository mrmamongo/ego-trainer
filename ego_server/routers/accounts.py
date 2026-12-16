"""Admin-only account details and lifecycle actions."""

import sqlite3
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ego_server import accounts, config, forgejo
from ego_server.admin_audit import audit
from ego_server.deps import DbDep, require_role


router = APIRouter()
Admin = Annotated[dict, Depends(require_role("admin"))]


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=500)


class StatusChange(Reason):
    status: Literal["active", "blocked", "archived"]


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    username: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")


class ForgejoLink(Reason):
    username: str = Field(pattern=r"^[!-~]{1,255}$")


@router.get("/users")
def all_users(db: DbDep, user: Admin, response: Response) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    return accounts.user_summaries(db, user, students_only=False)


@router.get("/users/{user_id}/account")
def account(user_id: str, db: DbDep, user: Admin, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    profile = db.execute(
        """SELECT s.id,s.username,s.role,s.created_at,s.last_login_at,
                  COALESCE(a.status,'active') AS status,a.reason,a.updated_at,
                  k.status AS key_status,k.updated_at AS key_updated_at,
                  s.password_hash<>'' AS has_password
           FROM students s LEFT JOIN account_state a ON s.id=a.user_id
           LEFT JOIN account_key_revocations k ON s.id=k.user_id WHERE s.id=?""",
        (user_id,),
    ).fetchone()
    if profile is None:
        raise HTTPException(404, "Пользователь не найден")
    current_time = int(time.time())
    sessions = db.execute(
        "SELECT id,method,created_at,expires_at FROM account_sessions "
        "WHERE user_id=? AND expires_at>? AND revoked_at IS NULL ORDER BY created_at DESC,id",
        (user_id, current_time),
    ).fetchall()
    identity = pending = None
    if config.settings.forgejo_enabled:
        issuer, _, _ = forgejo.provider_config()
        identity = db.execute(
            "SELECT issuer,subject,remote_username,created_at FROM external_identities "
            "WHERE user_id=? AND issuer=?",
            (user_id, issuer),
        ).fetchone()
        pending = db.execute(
            "SELECT id,username,expires_at FROM forgejo_link_approvals "
            "WHERE user_id=? AND issuer=? AND status='pending' AND expires_at>?",
            (user_id, issuer, current_time),
        ).fetchone()
    return {
        **dict(profile),
        "local_enabled": config.settings.local_auth_enabled,
        "forgejo_enabled": config.settings.forgejo_enabled,
        "identity": dict(identity) if identity else None,
        "approval": dict(pending) if pending else None,
        "sessions": [{**dict(row), "current": row["id"] == user.get("sid")} for row in sessions],
    }


@router.put("/users/{user_id}/username")
def rename(user_id: str, body: Rename, db: DbDep, user: Admin) -> dict:
    with db:
        profile = accounts.lock_account(db, user, user_id)
        if profile["username"] != body.username:
            try:
                db.execute("UPDATE students SET username=? WHERE id=?", (body.username, user_id))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Логин уже занят") from None
            audit(db, user["sub"], "Смена логина", "Пользователь", user_id,
                  {"before": profile["username"], "after": body.username})
    return {"id": user_id, "username": body.username}


@router.put("/users/{user_id}/status")
def update_status(user_id: str, body: StatusChange, db: DbDep, user: Admin) -> dict:
    return accounts.set_status(db, user, user_id, body.status, body.reason)


@router.post("/users/{user_id}/sessions/revoke")
def revoke_all(user_id: str, body: Reason, db: DbDep, user: Admin) -> dict:
    with db:
        accounts.lock_account(db, user, user_id)
        accounts.revoke_sessions(db, user_id, user["sub"])
        audit(db, user["sub"], "Завершение всех сеансов", "Пользователь", user_id, body.model_dump())
    return {"revoked": True}


@router.post("/users/{user_id}/sessions/{session_id}/revoke")
def revoke_one(user_id: str, session_id: str, body: Reason, db: DbDep, user: Admin) -> dict:
    with db:
        accounts.lock_account(db, user, user_id)
        changed = db.execute(
            "UPDATE account_sessions SET revoked_at=? WHERE user_id=? AND id=? AND revoked_at IS NULL",
            (int(time.time()), user_id, session_id),
        ).rowcount
        if not changed:
            raise HTTPException(404, "Действующий сеанс не найден")
        # A browser session may already have approved an editor handoff.
        db.execute("DELETE FROM editor_login_flows WHERE user_id=?", (user_id,))
        audit(db, user["sub"], "Завершение сеанса", "Пользователь", user_id,
              {"session": session_id, "reason": body.reason})
    return {"revoked": True}


@router.post("/users/{user_id}/key/revoke")
def revoke_key(user_id: str, body: Reason, db: DbDep, user: Admin) -> dict:
    with db:
        accounts.lock_account(db, user, user_id)
        accounts.suspend_key(db, user_id)
        audit(db, user["sub"], "Запрошен отзыв ключа Pi", "Пользователь", user_id, body.model_dump())
    return {"key_status": accounts.finish_revocation(db, user_id, user["sub"])}


@router.post("/users/{user_id}/forgejo")
def approve_link(user_id: str, body: ForgejoLink, db: DbDep, user: Admin) -> dict:
    issuer, _, _ = forgejo.provider_config()
    timestamp = int(time.time())
    expires = timestamp + 15 * 60
    with db:
        profile = accounts.lock_account(db, user, user_id)
        if profile["status"] != "active":
            raise HTTPException(409, "Сначала восстанови учётную запись")
        db.execute(
            "UPDATE forgejo_link_approvals SET status='expired' "
            "WHERE status='pending' AND expires_at<=?",
            (timestamp,),
        )
        if db.execute(
            "SELECT 1 FROM external_identities WHERE issuer=? AND remote_username=?",
            (issuer, body.username),
        ).fetchone():
            raise HTTPException(409, "Этот логин Forgejo уже привязан")
        try:
            approval_id = db.execute(
                "INSERT INTO forgejo_link_approvals(issuer,username,user_id,created_at,expires_at) "
                "VALUES (?,?,?,?,?)",
                (issuer, body.username, user_id, accounts.now(), expires),
            ).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Для этой учётной записи или логина уже ожидается привязка") from None
        old = db.execute(
            "SELECT subject FROM external_identities WHERE issuer=? AND user_id=?", (issuer, user_id)
        ).fetchone()
        db.execute(
            "INSERT INTO account_forgejo_requests(approval_id,previous_subject,approved_by) "
            "VALUES (?,?,?)", (approval_id, old["subject"] if old else None, user["sub"]),
        )
        audit(db, user["sub"], "Разрешение привязки Forgejo", "Пользователь", user_id,
              {**body.model_dump(), "expires_at": expires})
    return {"expires_at": expires, "id": approval_id}


@router.delete("/users/{user_id}/forgejo/approvals/{approval_id}", status_code=204)
def cancel_link(user_id: str, approval_id: int, db: DbDep, user: Admin) -> None:
    with db:
        accounts.lock_account(db, user, user_id)
        changed = db.execute(
            "UPDATE forgejo_link_approvals SET status='expired' "
            "WHERE id=? AND user_id=? AND status='pending'",
            (approval_id, user_id),
        ).rowcount
        if not changed:
            raise HTTPException(409, "Разрешение уже использовано или отменено")
        audit(db, user["sub"], "Отмена привязки Forgejo", "Пользователь", user_id)


@router.post("/users/{user_id}/forgejo/unlink")
def unlink(user_id: str, body: Reason, db: DbDep, user: Admin) -> dict:
    issuer, _, _ = forgejo.provider_config()
    with db:
        accounts.lock_account(db, user, user_id)
        if not config.settings.local_auth_enabled or not db.execute(
            "SELECT 1 FROM students WHERE id=? AND password_hash<>''", (user_id,)
        ).fetchone():
            raise HTTPException(409, "Нужен другой способ входа. Привяжи новый логин Forgejo.")
        changed = db.execute(
            "DELETE FROM external_identities WHERE issuer=? AND user_id=?", (issuer, user_id)
        ).rowcount
        if not changed:
            raise HTTPException(409, "У пользователя нет привязки Forgejo")
        accounts.cancel_approvals(db, user_id)
        accounts.revoke_sessions(db, user_id, user["sub"])
        accounts.suspend_key(db, user_id)
        audit(db, user["sub"], "Отвязка Forgejo", "Пользователь", user_id, body.model_dump())
    return {"key_status": accounts.finish_revocation(db, user_id, user["sub"])}
