"""A shared judgement for the learner dashboard, teacher reviews and analytics."""

import sqlite3


def _semver(version: str) -> tuple[int, ...] | None:
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() and len(p) <= 12 for p in parts):
        return None
    return tuple(map(int, parts))


def _compatible(row: dict) -> bool:
    if row["status"] == "stale" or row["archived"]:
        return False
    if row["version"] == row["current_version"]:
        return True
    old, new = _semver(row["version"]), _semver(row["current_version"])
    return bool(
        row["known_version"] and old and new and old[0] == new[0] and old < new
        and not row["breaking"] and (row["status"] == "passed" or row["action"] == "credit")
    )


def _judge(row: dict) -> None:
    """Keep the original test status, evidence and the teacher's decision separate."""
    row["manual_credit"] = row["action"] == "credit"
    required = bool(row["defense_required"] or row["action"] == "redefend")
    row["defense_required"] = required
    if row["manual_credit"]:
        status = "credited"
    elif row["action"] == "return":
        status = "returned"
    elif row["status"] != "passed":
        status = row["status"] if row["status"] in ("partial", "failed", "error", "timeout") else "new"
    elif not required or row["understanding"] == "confirmed":
        status = "credited"
    elif row["understanding"] == "pending":
        status = "defense"
    else:
        # An offline pass has no verified submission to defend.
        status = "needs_review"
    row["credited"] = status == "credited"
    row["review_status"] = status


def progress_rows(
    db: sqlite3.Connection, student_id: str | None = None, task_id: str | None = None,
) -> list[dict]:
    """One effective row per student/task, with all earlier attempts still queryable."""
    conditions, params = [], []
    if student_id is not None:
        conditions.append("p.student_id = ?")
        params.append(student_id)
    if task_id is not None:
        conditions.append("p.task_id = ?")
        params.append(task_id)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    # Older databases can contain progress imported before the task catalog.
    # A missing task preserves historical counts but cannot produce a new action.
    rows = db.execute(
        """SELECT p.*, COALESCE(t.version, p.version) AS current_version,
                  (COALESCE(t.archived, 0) OR COALESCE(project.archived, 0)) AS archived,
                  t.breaking, t.title, t.project_id, t.folder_id, s.username, s.role,
                  r.id AS run_id, r.solution_hash, a.id AS submission_id, a.understanding,
                  d.id AS decision_id, d.action, d.reason, d.created_at AS decision_at,
                  COALESCE(ac.enabled AND ac.defense_required, 0) AS defense_required,
                  EXISTS (SELECT 1 FROM task_versions v
                          WHERE v.task_id=p.task_id AND v.version=p.version) AS known_version
           FROM progress p
           LEFT JOIN tasks t ON t.id=p.task_id
           LEFT JOIN projects project ON project.id=t.project_id
           LEFT JOIN students s ON s.id=p.student_id
           LEFT JOIN ai_accounts ac ON ac.student_id=p.student_id
           LEFT JOIN runs r ON r.id=(
               SELECT id FROM runs WHERE student_id=p.student_id AND task_id=p.task_id
               AND version=p.version AND created_at=p.last_run_at ORDER BY rowid DESC LIMIT 1
           )
           LEFT JOIN review_run_details detail ON detail.run_id=r.id
           LEFT JOIN ai_submissions a ON a.student_id=p.student_id AND a.task_id=p.task_id
                AND a.version=p.version AND a.solution_hash=r.solution_hash
                AND COALESCE(detail.source, 'legacy') != 'push'
           LEFT JOIN review_decisions d ON d.id=(
               SELECT event.id FROM review_decisions event
               WHERE event.run_id=r.id AND event.undo_of IS NULL
                 AND NOT EXISTS (SELECT 1 FROM review_decisions undo WHERE undo.undo_of=event.id)
               ORDER BY event.id DESC LIMIT 1
           )""" + where + " ORDER BY p.student_id, p.task_id, p.version",
        params,
    )
    result = []
    chosen: dict[tuple[str, str], dict] = {}
    for sql_row in rows:
        row = dict(sql_row)
        row.update(credited=False, manual_credit=False, review_status="superseded", effective_version=None)
        result.append(row)
        if not _compatible(row):
            continue
        key = (row["student_id"], row["task_id"])
        previous = chosen.get(key)
        if previous is None or row["version"] == row["current_version"] or (
            previous["version"] != row["current_version"]
            and _semver(previous["version"]) < _semver(row["version"])
        ):
            chosen[key] = row
    for winner in chosen.values():
        winner["effective_version"] = winner["current_version"]
        _judge(winner)
        if winner["action"] in ("return", "redefend"):
            winner["review_comment"] = winner["reason"]
    return result


def student_summaries(db: sqlite3.Connection) -> dict[str, dict]:
    result = {}
    for row in progress_rows(db):
        if row["archived"]:
            continue
        summary = result.setdefault(row["student_id"], {
            "tasks_total": 0, "tasks_passed": 0, "tasks_failed": 0,
            "tasks_partial": 0, "tasks_defense": 0, "last_activity": None,
        })
        if row["last_run_at"] and row["last_run_at"] > (summary["last_activity"] or ""):
            summary["last_activity"] = row["last_run_at"]
        if row["effective_version"] is None:
            continue
        summary["tasks_total"] += 1
        if row["credited"]:
            summary["tasks_passed"] += 1
        elif row["review_status"] in ("defense", "needs_review"):
            summary["tasks_defense"] += 1
        elif row["review_status"] == "partial":
            summary["tasks_partial"] += 1
        elif row["review_status"] in ("failed", "error", "timeout", "returned"):
            summary["tasks_failed"] += 1
    return result
