"""Administrative diagnostics, audit and import preview."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ego_server import config
from ego_server.deps import DbDep, require_role
from ego_server.extension_dist import contained_file, extension_dir, parse_version, read_latest
from ego_server.review_progress import progress_rows
from ego_server.service_settings import (
    SettingsConflict,
    SettingsUpdate,
    load_settings,
    save_settings,
)
from ego_server.sync import sync_from_path
from ego_server.vibe_gateway import management_status


router = APIRouter()
Admin = Annotated[dict, Depends(require_role("admin"))]


@router.get("/events")
def events(db: DbDep, user: Admin, entity_id: str = "", q: str = "", before: int | None = None):
    rows = db.execute(
        """SELECT e.*, s.username AS actor FROM admin_events e
           LEFT JOIN students s ON s.id=e.actor_id
           WHERE (?='' OR e.entity_id=? OR json_extract(e.details,'$.student_id')=?)
             AND (? IS NULL OR e.id<?)
             AND (instr(e.action,?) OR instr(e.kind,?) OR instr(e.entity_id,?)
                  OR instr(s.username,?))
           ORDER BY e.id DESC LIMIT 101""",
        (entity_id, entity_id, entity_id, before, before, q, q, q, q),
    ).fetchall()
    return {
        "events": [dict(row, details=json.loads(row["details"])) for row in rows[:100]],
        "more": len(rows) > 100,
    }


@router.post("/events/{event_id}/restore")
def restore_settings(event_id: int, db: DbDep, user: Admin, revision: int = Query(ge=0)):
    row = db.execute(
        "SELECT details FROM admin_events WHERE id=? AND kind='Сервис' AND entity_id='settings'",
        (event_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Версия настроек не найдена")
    changes = json.loads(row["details"])
    current = load_settings(db).model_dump()
    if not changes.get("before") or any(current.get(k) != v for k, v in changes["after"].items()):
        raise HTTPException(409, "Параметры уже изменены, проверь актуальные значения")
    try:
        update = SettingsUpdate(expected_revision=revision, config={**current, **changes["before"]})
        return save_settings(db, update, user["sub"])
    except (SettingsConflict, ValueError):
        raise HTTPException(409, "Обнови настройки и проверь доступность источника") from None


@router.get("/operations")
def diagnostics(db: DbDep, user: Admin, response: Response):
    response.headers["Cache-Control"] = "no-store"
    directory = extension_dir(config.settings)
    versions = sorted(
        [
            file.stem[7:]
            for file in directory.glob("cogito-*.vsix")
            if file.is_file() and not file.is_symlink() and parse_version(file.stem[7:])
        ],
        key=parse_version,
        reverse=True,
    )
    release = None
    valid = False
    try:
        release = read_latest(directory)
        if release:
            path = contained_file(directory, release.file)
            if path and path.is_file() and path.stat().st_size == release.size:
                with path.open("rb") as stream:
                    valid = hashlib.file_digest(stream, "sha256").hexdigest() == release.sha256
    except (ValueError, OSError):
        valid = False
    queue = sum(
        row["review_status"] in ("needs_review", "defense")
        for row in progress_rows(db)
        if row["effective_version"] and row["role"] == "student"
    )
    revocations = [
        dict(row)
        for row in db.execute(
            """SELECT r.status,r.user_id,s.username,s.role FROM account_key_revocations r
           JOIN students s ON s.id=r.user_id WHERE r.status IN ('pending','failed','unconfigured')"""
        )
    ]
    return {
        "image": os.environ.get("COGITO_IMAGE"),
        "versions": versions,
        "releases": [
            dict(row, projects=json.loads(row["projects"]))
            for row in db.execute("SELECT * FROM deployment_events ORDER BY id DESC LIMIT 50")
        ],
        "extension": {
            "version": release.version,
            "sha256": release.sha256,
            "published_at": release.published_at,
        }
        if release
        else None,
        "valid": valid,
        "supports_policy": bool(release and parse_version(release.version)[:3] >= (0, 2, 18)),
        "revocations": revocations,
        "waiting": queue,
        "gateway": bool(config.settings.vibe),
        "gateway_status": management_status(config.settings.vibe),
        "collab": config.settings.collab_enabled,
        "last_inference": db.execute(
            "SELECT MAX(created_at) FROM ai_usage WHERE outcome='delivered'"
        ).fetchone()[0],
        "revision": (
            db.execute("SELECT revision FROM service_settings WHERE id=1").fetchone() or [0]
        )[0],
    }


def catalog_digest(db: sqlite3.Connection, source: str) -> str:
    """Include the logical catalog, ignoring the timestamps which sync always updates."""
    digest = hashlib.sha256(source.encode())
    for table in ("projects", "folders", "lessons", "tasks"):
        order = "project_id,id" if table == "folders" else "id"
        digest.update(table.encode())
        for row in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            record = {k: row[k] for k in row.keys() if k not in ("created_at", "updated_at")}
            digest.update(json.dumps(record, sort_keys=True, ensure_ascii=False).encode())
    return digest.hexdigest()


def stale_count(db: sqlite3.Connection) -> int:
    return db.execute("SELECT COUNT(*) FROM progress WHERE status='stale'").fetchone()[0]


def sync_plan(db: sqlite3.Connection, source: str, initial: str, stale_delta: int) -> str:
    payload = f"{initial}:{catalog_digest(db, source)}:{stale_delta}"
    return hashlib.sha256(payload.encode()).hexdigest()


@router.post("/sync/preview")
def preview_sync(db: DbDep, user: Admin):
    from ego_server.routers.admin import _resolve_path, _to_dto

    source = load_settings(db).content_path
    if not source or not _resolve_path(source).is_dir():
        raise HTTPException(422, "Проверь сохранённый путь к материалам")
    with closing(sqlite3.connect(":memory:")) as preview:
        preview.row_factory = sqlite3.Row
        db.backup(preview)
        initial = catalog_digest(preview, source)
        stale_before = stale_count(preview)
        previous = dict(preview.execute("SELECT id,version FROM tasks"))
        result = sync_from_path(preview, _resolve_path(source), repo_url=source)
        stale_delta = stale_count(preview) - stale_before
        changed = [
            dict(row)
            for row in preview.execute("SELECT id,version FROM tasks")
            if previous.get(row["id"]) != row["version"]
        ]
        missing = [
            row["id"]
            for row in preview.execute("SELECT id,md_path FROM tasks WHERE archived=0")
            if row["md_path"] and not Path(row["md_path"]).is_file()
        ]
        return {
            "sync": _to_dto(result, repo_url=source),
            "changed": changed,
            "missing": missing,
            "stale_delta": stale_delta,
            "plan_id": sync_plan(preview, source, initial, stale_delta),
        }
