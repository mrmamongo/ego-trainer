"""Progress router — POST /progress/push (bmh.4) and GET /progress/<student> (bmh.5).

POST /progress/push:
  - Student sends their check result (task_id, version, status, tests, log).
  - Server validates: task exists, student exists, hash present.
  - Upserts into progress table (student_id, task_id, version).
  - Inserts into runs table (full log).
  - Returns the stored ProgressRow.

GET /progress/<student_id>:
  - Mentor/admin can list any student's progress.
  - Students can list their own progress (used by the VSCode extension).
  - Implemented in bmh.5.

GET /progress/me/activity:
  - The caller's saved checks grouped by UTC date for the last 365 days.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated


from fastapi import APIRouter, HTTPException, Query, Response, status

from ego_server.deps import CurrentUser, DbDep
from ego_server.models import (
    BreakdownDTO,
    ProgressActivity,
    ProgressActivityDay,
    ProgressPush,
    ProgressRow,
)
from ego_server.recommendations import breakdown


router = APIRouter()


@router.post("/push", response_model=ProgressRow)
async def push_progress(body: ProgressPush, db: DbDep, user: CurrentUser) -> ProgressRow:
    """Receive a check result from a student, store progress + run log.

    The student's JWT identifies them (user["sub"] = student_id).
    Validates that the task exists in the DB before storing.
    """
    student_id = user["sub"]

    # Validate task exists.
    task_row = db.execute("SELECT id FROM tasks WHERE id = ?", (body.task_id,)).fetchone()
    if task_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task '{body.task_id}' not found",
        )

    # Validate solution_hash is non-empty.
    if not body.solution_hash:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="solution_hash is required",
        )

    now = datetime.now(timezone.utc).isoformat()

    # Upsert progress (student_id, task_id, version).
    existing = db.execute(
        "SELECT attempts FROM progress WHERE student_id = ? AND task_id = ? AND version = ?",
        (student_id, body.task_id, body.version),
    ).fetchone()

    if existing is None:
        attempts = 1
        db.execute(
            """INSERT INTO progress
            (student_id, task_id, version, status, attempts,
             passed_tests, total_tests, last_run_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                student_id,
                body.task_id,
                body.version,
                body.status,
                attempts,
                body.passed_tests,
                body.total_tests,
                now,
            ),
        )
    else:
        attempts = existing["attempts"] + 1
        db.execute(
            """UPDATE progress SET
            status = ?, attempts = ?, passed_tests = ?,
            total_tests = ?, last_run_at = ?
            WHERE student_id = ? AND task_id = ? AND version = ?""",
            (
                body.status,
                attempts,
                body.passed_tests,
                body.total_tests,
                now,
                student_id,
                body.task_id,
                body.version,
            ),
        )

    # Insert run log.
    import uuid

    run_id = uuid.uuid4().hex[:12]
    db.execute(
        """INSERT INTO runs
        (id, student_id, task_id, version, solution_hash, status, log, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id,
            student_id,
            body.task_id,
            body.version,
            body.solution_hash,
            body.status,
            body.log[:8192],  # truncate to 8KB
            now,
        ),
    )

    db.commit()

    return ProgressRow(
        student_id=student_id,
        solution_hash=body.solution_hash,
        task_id=body.task_id,
        version=body.version,
        status=body.status,
        attempts=attempts,
        passed_tests=body.passed_tests,
        total_tests=body.total_tests,
        last_run_at=now,
    )


@router.get("/me", response_model=list[ProgressRow])
async def get_my_progress(db: DbDep, user: CurrentUser) -> list[ProgressRow]:
    return await get_progress(user["sub"], db, user)


@router.get("/me/activity", response_model=ProgressActivity)
async def get_my_activity(db: DbDep, user: CurrentUser, response: Response) -> ProgressActivity:
    """Count the caller's recorded checks per UTC day for the last 365 days."""
    end_date = datetime.now(timezone.utc).date()
    start_date = end_date - timedelta(days=364)
    next_date = end_date + timedelta(days=1)
    # Both run writers store UTC ISO timestamps, so the date prefix is UTC.
    rows = db.execute(
        """SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS checks
           FROM runs
           WHERE student_id = ? AND created_at >= ? AND created_at < ?
           GROUP BY day
           ORDER BY day""",
        (user["sub"], start_date.isoformat(), next_date.isoformat()),
    ).fetchall()
    response.headers["Cache-Control"] = "no-store"
    return ProgressActivity(
        start_date=start_date,
        end_date=end_date,
        days=[ProgressActivityDay(date=row["day"], checks=row["checks"]) for row in rows],
    )


@router.get("/me/understanding")
async def get_my_understanding(db: DbDep, user: CurrentUser) -> list[dict]:
    return await get_understanding(user["sub"], db, user)


@router.get("/me/breakdown", response_model=BreakdownDTO)
async def get_my_breakdown(
    db: DbDep,
    user: CurrentUser,
    project: Annotated[str | None, Query(description="Project id, e.g. xl-a")] = None,
) -> BreakdownDTO:
    """Passed/total per tag (``bug``/``modify``/``new`` + others) for the caller."""
    return BreakdownDTO(**breakdown(db, user["sub"], project))


@router.get("/{student_id}", response_model=list[ProgressRow])
async def get_progress(
    student_id: str,
    db: DbDep,
    user: CurrentUser,
) -> list[ProgressRow]:
    """List all progress entries for a student.

    Mentors/admins can view any student's progress; a student may also view
    their own progress (needed by the VSCode extension dashboard).
    """
    if user["role"] not in ("mentor", "admin") and user["sub"] != student_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requires role: mentor, admin",
        )
    rows = db.execute(
        """SELECT student_id, task_id, version, status, attempts,
                  passed_tests, total_tests, last_run_at,
                  (SELECT solution_hash FROM runs WHERE runs.student_id = progress.student_id
                   AND runs.task_id = progress.task_id AND runs.version = progress.version
                   AND runs.created_at = progress.last_run_at ORDER BY id DESC LIMIT 1) AS solution_hash
           FROM progress WHERE student_id = ?
           ORDER BY task_id, version""",
        (student_id,),
    ).fetchall()
    return [
        ProgressRow(
            student_id=r["student_id"],
            task_id=r["task_id"],
            version=r["version"],
            status=r["status"],
            attempts=r["attempts"],
            passed_tests=r["passed_tests"],
            total_tests=r["total_tests"],
            last_run_at=r["last_run_at"],
            solution_hash=r["solution_hash"],
        )
        for r in rows
    ]


@router.get("/{student_id}/understanding")
async def get_understanding(student_id: str, db: DbDep, user: CurrentUser) -> list[dict]:
    """Teachers can read evidence; students can read only their own results."""
    if user["role"] not in ("mentor", "admin") and user["sub"] != student_id:
        raise HTTPException(403, "Requires role: mentor, admin")
    from ego_server.ai import submission_views

    return submission_views(db, student_id)


@router.get("/{student_id}/breakdown", response_model=BreakdownDTO)
async def get_breakdown(
    student_id: str,
    db: DbDep,
    user: CurrentUser,
    project: Annotated[str | None, Query(description="Project id, e.g. xl-a")] = None,
) -> BreakdownDTO:
    """Per-tag breakdown for a student. Mentors/admins only (same as /understanding)."""
    if user["role"] not in ("mentor", "admin"):
        raise HTTPException(403, "Requires role: mentor, admin")
    return BreakdownDTO(**breakdown(db, student_id, project))
