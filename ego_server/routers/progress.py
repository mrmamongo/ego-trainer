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
from ego_server.learning import can_supervise, require_task_access
from ego_server.review_progress import progress_rows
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
    require_task_access(db, user, body.task_id)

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

    from ego_server.review_runs import record_attempt

    record_attempt(
        db, student_id, body.task_id, body.version, body.status, body.passed_tests,
        body.total_tests, body.solution_hash, body.log, now, source="push",
    )
    rows = progress_rows(db, student_id, body.task_id)
    return ProgressRow(**next(r for r in rows if r["version"] == body.version))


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

    Teachers are scoped to their assigned learners. Students may view their own results.
    """
    if user["sub"] != student_id and not can_supervise(db, user, student_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requires role: mentor, admin",
        )
    return [ProgressRow(**row) for row in progress_rows(db, student_id)]


@router.get("/{student_id}/understanding")
async def get_understanding(student_id: str, db: DbDep, user: CurrentUser) -> list[dict]:
    """Teachers can read evidence; students can read only their own results."""
    if user["sub"] != student_id and not can_supervise(db, user, student_id):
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
    if not can_supervise(db, user, student_id):
        raise HTTPException(403, "Requires role: mentor, admin")
    return BreakdownDTO(**breakdown(db, student_id, project))
