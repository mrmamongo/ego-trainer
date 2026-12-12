"""Bind a VS Code PKCE flow to the signed-in browser account."""

from __future__ import annotations

import secrets
import sqlite3
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator

from ego_server import config, forgejo
from ego_server.auth import create_token
from ego_server.deps import CurrentUser, DbDep
from ego_server.models import TokenResponse
from ego_server.routers.forgejo_auth import _VSCODE_CALLBACK
from ego_server.service_settings import load_settings

router = APIRouter(prefix="/editor")
_STATE_PATTERN = r"^[A-Za-z0-9_-]{43}$"
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_COOKIE_PATH = "/auth/editor/complete"


class StartRequest(BaseModel):
    code_challenge: str = Field(pattern=_STATE_PATTERN)
    callback_uri: str = Field(max_length=160)

    @field_validator("callback_uri")
    @classmethod
    def validate_callback(cls, value: str) -> str:
        if not _VSCODE_CALLBACK.fullmatch(value):
            raise ValueError("Callback must target the Ego VS Code extension")
        return value


class CompleteRequest(BaseModel):
    state: str = Field(pattern=_STATE_PATTERN)


class ExchangeRequest(CompleteRequest):
    code_verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$", repr=False)
    ticket: str = Field(default="", pattern=r"^([A-Za-z0-9_-]{43})?$", repr=False)


def _problem(status: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail, headers=_HEADERS)


def _public_origin() -> str:
    if not config.settings.public_url:
        return ""
    try:
        url = httpx.URL(forgejo._base_url(config.settings.public_url))
        if url.port is not None and not 0 < url.port <= 65535:
            raise ValueError("Invalid public port")
        return str(url).rstrip("/")
    except (ValueError, httpx.InvalidURL):
        raise _problem(503, "Editor login public URL is invalid") from None


def _cookie(state: str) -> str:
    return "ego_editor_" + state[:16]


def _flow(db: sqlite3.Connection, state: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM editor_login_flows WHERE state_hash=? AND expires_at>?",
        (forgejo.digest(state), int(time.time())),
    ).fetchone()
    if row is None:
        raise _problem(400, "Login attempt expired or invalid; start again")
    return row


@router.post("/start")
async def start(body: StartRequest, db: DbDep) -> JSONResponse:
    origin = _public_origin()
    state = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute("DELETE FROM editor_login_flows WHERE expires_at<=?", (now,))
    db.execute(
        "INSERT INTO editor_login_flows (state_hash, challenge, callback_uri, expires_at) "
        "VALUES (?,?,?,?)",
        (forgejo.digest(state), body.code_challenge, body.callback_uri, now + forgejo.FLOW_SECONDS),
    )
    db.commit()
    return JSONResponse(
        {
            "state": state,
            "authorization_url": f"{origin}/auth/editor/authorize?{urlencode({'state': state})}",
            "expires_in": forgejo.FLOW_SECONDS,
        },
        headers=_HEADERS,
    )


@router.get("/authorize")
async def authorize(request: Request, db: DbDep, state: str = Query(pattern=_STATE_PATTERN)):
    origin = _public_origin()
    binding = secrets.token_urlsafe(32)
    now = int(time.time())
    row = db.execute(
        "UPDATE editor_login_flows SET browser_hash=?, phase='browser' "
        "WHERE state_hash=? AND phase='pending' AND expires_at>? RETURNING expires_at",
        (forgejo.digest(binding), forgejo.digest(state), now),
    ).fetchone()
    db.commit()
    if row is None:
        raise _problem(400, "Login attempt already opened, expired or invalid; start again")
    response = RedirectResponse(
        f"/student?{urlencode({'editor_login': state})}",
        status_code=302,
        headers=_HEADERS,
    )
    response.set_cookie(
        _cookie(state),
        binding,
        max_age=row["expires_at"] - now,
        httponly=True,
        secure=origin.startswith("https://") or request.url.scheme == "https",
        samesite="lax",
        path=_COOKIE_PATH,
    )
    return response


@router.post("/complete")
async def complete(body: CompleteRequest, request: Request, user: CurrentUser, db: DbDep):
    origin = _public_origin()
    browser_origin = request.headers.get("origin")
    if origin and browser_origin is not None and browser_origin != origin:
        raise _problem(403, "Login must finish on the Cogito origin")
    row = _flow(db, body.state)
    binding = request.cookies.get(_cookie(body.state), "")
    if (
        row["phase"] != "browser"
        or not binding
        or len(binding) > 128
        or not binding.isascii()
        or not row["browser_hash"]
        or not secrets.compare_digest(forgejo.digest(binding), row["browser_hash"])
    ):
        raise _problem(400, "Login browser does not match; start again")

    ticket = secrets.token_urlsafe(32)
    changed = db.execute(
        "UPDATE editor_login_flows SET phase='ready', user_id=?, browser_hash=NULL, ticket_hash=? "
        "WHERE state_hash=? AND phase='browser' AND expires_at>?",
        (user["sub"], forgejo.digest(ticket), row["state_hash"], int(time.time())),
    ).rowcount
    db.commit()
    if changed != 1:
        raise _problem(400, "Login attempt already completed or expired")

    delimiter = "&" if "?" in row["callback_uri"] else "?"
    callback = row["callback_uri"] + delimiter + urlencode({"state": body.state, "ticket": ticket})
    response = JSONResponse({"callback_url": callback}, headers=_HEADERS)
    response.delete_cookie(
        _cookie(body.state),
        path=_COOKIE_PATH,
        httponly=True,
        secure=origin.startswith("https://") or request.url.scheme == "https",
    )
    return response


@router.post("/exchange", response_model=TokenResponse | dict)
async def exchange(body: ExchangeRequest, db: DbDep):
    row = _flow(db, body.state)
    if not secrets.compare_digest(forgejo.challenge(body.code_verifier), row["challenge"]):
        raise _problem(401, "Invalid login verifier")
    if row["phase"] != "ready":
        return JSONResponse({"pending": True}, status_code=202, headers=_HEADERS)
    if not body.ticket or not secrets.compare_digest(
        forgejo.digest(body.ticket), row["ticket_hash"] or ""
    ):
        raise _problem(401, "Login must finish in the originating browser and VS Code")

    consumed = db.execute(
        "DELETE FROM editor_login_flows WHERE state_hash=? AND phase='ready' AND expires_at>? "
        "RETURNING user_id",
        (row["state_hash"], int(time.time())),
    ).fetchone()
    db.commit()
    if consumed is None:
        raise _problem(400, "Login already consumed or expired")
    user = db.execute(
        "SELECT id,username,role FROM students WHERE id=?",
        (consumed["user_id"],),
    ).fetchone()
    if user is None:
        raise _problem(401, "Account no longer exists")
    token = create_token(
        user_id=user["id"],
        username=user["username"],
        role=user["role"],
        expires_in_seconds=load_settings(db).session_minutes * 60,
    )
    return JSONResponse(
        TokenResponse(
            access_token=token,
            user_id=user["id"],
            username=user["username"],
            role=user["role"],
        ).model_dump(),
        headers=_HEADERS,
    )
