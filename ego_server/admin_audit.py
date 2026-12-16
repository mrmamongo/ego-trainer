"""Administrative events are part of the caller's transaction."""

import json
import re
import sqlite3
from datetime import UTC, datetime


_PRIVATE = re.compile(
    r"password|secret|credential|api_key|authorization|^token$|^value$|^jwt$", re.I
)


def _sanitize(value):
    if isinstance(value, dict):
        return {k: _sanitize(v) for k, v in value.items() if not _PRIVATE.search(k)}
    if isinstance(value, (tuple, list)):
        return [_sanitize(item) for item in value]
    return value


def audit(
    db: sqlite3.Connection,
    actor_id: str,
    action: str,
    kind: str,
    entity_id: str,
    details: dict | None = None,
) -> None:
    db.execute(
        "INSERT INTO admin_events(actor_id,action,kind,entity_id,details,created_at) "
        "VALUES (?,?,?,?,?,?)",
        (
            actor_id,
            action,
            kind,
            entity_id,
            json.dumps(_sanitize(details or {}), ensure_ascii=False, default=str),
            datetime.now(UTC).isoformat(),
        ),
    )
