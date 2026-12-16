"""Access to assigned courses and challenge folders."""

import sqlite3
from datetime import UTC, datetime

from fastapi import HTTPException


def supervised_ids(db: sqlite3.Connection, actor: dict) -> set[str] | None:
    if actor["role"] == "admin":
        return None
    if actor["role"] != "mentor":
        return set()
    rows = db.execute(
        """SELECT m.student_id FROM study_members m
           JOIN study_groups g ON g.id=m.group_id
           JOIN students s ON s.id=m.student_id
           WHERE g.mentor_id=? AND g.archived=0 AND s.role='student'""",
        (actor["sub"],),
    )
    return {row[0] for row in rows}


def can_supervise(db: sqlite3.Connection, actor: dict, student_id: str) -> bool:
    scope = supervised_ids(db, actor)
    return scope is None or student_id in scope


def task_filter(db: sqlite3.Connection, user: dict, alias: str = "tasks") -> tuple[str, list]:
    """Only explicit restrictions narrow the legacy shared catalog."""
    if user["role"] != "student":
        return "1", []
    if not alias.isidentifier():
        raise ValueError("Invalid catalog alias")
    project = "p.id" if alias == "p" else f"{alias}.project_id"
    if alias == "p":
        folder_match = """EXISTS (SELECT 1 FROM folders f WHERE f.project_id=p.id
                                  AND f.id=cg.folder_id AND f.kind='challenge')"""
    else:
        folder_match = "cg.folder_id=f.id" if alias == "f" else f"cg.folder_id={alias}.folder_id"
    today = datetime.now(UTC).date().isoformat()
    where = f"""EXISTS (
        SELECT 1 FROM courses c
        WHERE c.id=COALESCE((SELECT course_id FROM course_projects cp
                             WHERE cp.project_id={project}),'manual')
          AND c.archived=0 AND (c.restricted=0 OR EXISTS (
              SELECT 1 FROM course_grants cg
              WHERE cg.course_id=c.id AND cg.revoked=0
                AND (cg.starts IS NULL OR cg.starts<=?)
                AND (cg.ends IS NULL OR cg.ends>=?)
                AND (cg.folder_id IS NULL OR
                     (cg.project_id={project} AND {folder_match}))
                AND (cg.student_id=? OR cg.group_id IN (
                    SELECT m.group_id FROM study_members m
                    JOIN study_groups g ON g.id=m.group_id
                    WHERE m.student_id=? AND g.archived=0
                ))
          ))
    )"""
    return where, [today, today, user["sub"], user["sub"]]


def require_task_access(db: sqlite3.Connection, user: dict, task_id: str) -> None:
    clause, params = task_filter(db, user)
    if db.execute(
        f"SELECT 1 FROM tasks WHERE tasks.id=? AND NOT ({clause})", (task_id, *params)
    ).fetchone():
        raise HTTPException(404, "Задача недоступна")
