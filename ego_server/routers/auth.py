"""Auth router: login, register, me.

Per ADR-0001 D8: JWT + roles (student/mentor/admin).
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Response, status

from ego_server import config, forgejo
from ego_server.accounts import issue_session
from ego_server.auth import generate_user_id, hash_password, verify_password
from ego_server.deps import DbDep, TokenDep
from ego_server.models import LoginRequest, MeResponse, RegisterRequest, TokenResponse
from ego_server.service_settings import load_settings

router = APIRouter()


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: DbDep) -> TokenResponse:
    """Login with username/password, receive a JWT."""
    if not config.settings.local_auth_enabled:
        raise HTTPException(status_code=403, detail="Use Forgejo to sign in")
    row = db.execute(
        "SELECT id, username, role, password_hash FROM students WHERE username = ?",
        (body.username,),
    ).fetchone()
    if not row or not row["password_hash"] or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    with db:
        db.execute("BEGIN IMMEDIATE")
        # A concurrent reset must invalidate the previous password during bcrypt verification.
        row = db.execute(
            "SELECT id, username, role FROM students WHERE id=? AND password_hash=?",
            (row["id"], row["password_hash"]),
        ).fetchone()
        if row is None:
            raise HTTPException(401, "Invalid username or password")
        token = issue_session(db, row["id"], "password")
    return TokenResponse(
        access_token=token,
        role=row["role"],
        username=row["username"],
        user_id=row["id"],
    )


@router.post("/register", response_model=TokenResponse)
async def register(body: RegisterRequest, db: DbDep) -> TokenResponse:
    """Register a new user. Returns a token immediately (no email verification in MVP).

    The public registration endpoint ALWAYS creates a student, regardless of any
    role supplied by the client. The ``role`` field is kept on the request DTO
    for backward compatibility but is intentionally ignored here — mentor/admin
    accounts must be provisioned through a privileged admin flow, not via the
    public API. This prevents privilege escalation through self-registration.
    """
    if not config.settings.local_auth_enabled:
        raise HTTPException(status_code=403, detail="Use Forgejo to sign in")
    service_config = load_settings(db)
    if not service_config.registration_enabled:
        raise HTTPException(
            status_code=403, detail="Registration is disabled; contact an administrator"
        )
    existing = db.execute("SELECT id FROM students WHERE username = ?", (body.username,)).fetchone()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already taken",
        )
    role = "student"
    user_id = generate_user_id()
    pwd_hash = hash_password(body.password)
    db.execute(
        "INSERT INTO students (id, username, role, password_hash, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, body.username, role, pwd_hash, _now_iso()),
    )
    token = issue_session(db, user_id, "password")
    db.commit()
    return TokenResponse(
        access_token=token,
        role=role,
        username=body.username,
        user_id=user_id,
    )


@router.get("/me", response_model=MeResponse)
async def me(token: TokenDep) -> MeResponse:
    """Return the current user parsed from the JWT."""
    return MeResponse(
        user_id=token["sub"],
        username=token["username"],
        role=token["role"],
    )


@router.get("/panel-session", response_model=MeResponse)
async def panel_session(token: TokenDep, db: DbDep, response: Response) -> MeResponse:
    """Verify the current cabinet's Forgejo administrator before reuse."""
    if token["role"] != "admin":
        raise HTTPException(403, "Требуется роль администратора")
    method = token.get("auth_method")
    if method != "forgejo" and (method is not None or config.settings.local_auth_enabled):
        raise HTTPException(403, "Войди в кабинет через Forgejo")

    # Existing tokens have no auth_method. Accept those only on Forgejo-only
    # deployments, and require the account's current link to the configured issuer.
    issuer, _, _ = forgejo.provider_config()
    identity = db.execute(
        "SELECT 1 FROM external_identities WHERE issuer=? AND user_id=?",
        (issuer, token["sub"]),
    ).fetchone()
    if identity is None:
        raise HTTPException(403, "Учётная запись не связана с Forgejo")
    response.headers["Cache-Control"] = "no-store"
    return await me(token)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()
