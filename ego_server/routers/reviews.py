"""Staff review of a particular checked submission, with append-only decisions."""

import difflib
import json
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ego_server.accounts import authenticated_user
from ego_server.admin_audit import audit
from ego_server.deps import DbDep, require_role
from ego_server.learning import can_supervise, supervised_ids
from ego_server.review_progress import progress_rows
from ego_server.review_runs import recheck
from ego_server.service_settings import load_settings


router = APIRouter(prefix="/reviews")
Teacher = Annotated[dict, Depends(require_role("admin", "mentor"))]
_ACTIONS = {
    "credit": "Зачтено вручную",
    "return": "Возвращено ученику",
    "redefend": "Назначена повторная защита",
    "undo": "Отменено решение",
}


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["credit", "return", "redefend", "undo"]
    reason: str = Field(min_length=1, max_length=1500)
    expected_event_id: int = Field(ge=0)


def _authorize(db: sqlite3.Connection, teacher: dict, student_id: str) -> None:
    if not can_supervise(db, teacher, student_id):
        raise HTTPException(403, "Этот ученик не назначен наставнику")


def _load(db: sqlite3.Connection, teacher: dict, run_id: str) -> dict:
    row = db.execute(
        """SELECT r.*, s.username, t.title, d.passed_tests, d.total_tests,
                  COALESCE(d.source, CASE WHEN r.files_json IS NOT NULL THEN 'server' ELSE 'legacy' END) AS source,
                  d.tests_digest, a.id AS submission_id, a.understanding, a.evidence_json,
                  COALESCE(d.student_code, a.student_code) AS student_code
           FROM runs r JOIN students s ON s.id=r.student_id
           LEFT JOIN tasks t ON t.id=r.task_id
           LEFT JOIN review_run_details d ON d.run_id=r.id
           LEFT JOIN ai_submissions a ON a.student_id=r.student_id AND a.task_id=r.task_id
               AND a.version=r.version AND a.solution_hash=r.solution_hash
               AND COALESCE(d.source,'legacy')!='push'
           WHERE r.id=?""",
        (run_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Проверка не найдена")
    _authorize(db, teacher, row["student_id"])
    data = dict(row)
    raw_files = data.pop("files_json")
    code = data.pop("student_code")
    data["files"] = json.loads(raw_files) if raw_files else None
    data["code"] = code if data["files"] is None else None
    data["evidence"] = json.loads(data.pop("evidence_json") or "[]")
    data["can_recheck"] = data["tests_digest"] is not None and (
        data["files"] is not None or data["code"] is not None
    )
    return data


def _current(db: sqlite3.Connection, run: dict) -> dict | None:
    rows = progress_rows(db, run["student_id"], run["task_id"])
    return next((row for row in rows if row["effective_version"] and row["run_id"] == run["id"]), None)


@router.get("")
def queue(db: DbDep, teacher: Teacher, response: Response, student_id: str | None = None) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    if student_id is not None:
        _authorize(db, teacher, student_id)
    scope = supervised_ids(db, teacher)
    rows = progress_rows(db, student_id)
    visible = [
        row for row in rows if row["role"] == "student"
        and (scope is None or row["student_id"] in scope)
    ]
    return sorted(visible, key=lambda row: row["last_run_at"] or "", reverse=True)


@router.get("/{run_id}")
def detail(run_id: str, db: DbDep, teacher: Teacher, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    data = _load(db, teacher, run_id)
    data["current"] = _current(db, data)
    data["attempts"] = [dict(row) for row in db.execute(
        """SELECT r.id, r.version, r.created_at, r.status, d.passed_tests, d.total_tests,
                  COALESCE(d.source, CASE WHEN r.files_json IS NOT NULL THEN 'server' ELSE 'legacy' END) AS source
           FROM runs r LEFT JOIN review_run_details d ON d.run_id=r.id
           WHERE student_id=? AND task_id=? ORDER BY r.created_at DESC, r.id DESC""",
        (data["student_id"], data["task_id"]),
    )]
    data["decisions"] = [dict(row) for row in db.execute(
        """SELECT id, actor_id, actor_name, action, reason, created_at, undo_of
           FROM review_decisions WHERE run_id=? ORDER BY id DESC""",
        (run_id,),
    )]
    data["rechecks"] = [dict(row) for row in db.execute(
        "SELECT * FROM review_rechecks WHERE run_id=? ORDER BY id DESC", (run_id,),
    )]
    return data


@router.get("/{run_id}/compare/{older_id}")
def compare(run_id: str, older_id: str, db: DbDep, teacher: Teacher, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    before, after = _load(db, teacher, older_id), _load(db, teacher, run_id)
    if before["task_id"] != after["task_id"] or before["student_id"] != after["student_id"]:
        raise HTTPException(422, "Можно сравнить две попытки одного ученика по одной задаче")

    def sources(item: dict) -> dict[str, str]:
        if item["files"] is not None:
            return item["files"]
        if item["code"] is None:
            raise HTTPException(409, "Для этой попытки исходный код не сохранён")
        return {"solution.py": item["code"]}

    left, right = sources(before), sources(after)
    lines = []
    for path in sorted(left.keys() | right.keys()):
        lines.extend(difflib.unified_diff(
            left.get(path, "").splitlines(), right.get(path, "").splitlines(),
            fromfile=f"{older_id}/{path}", tofile=f"{run_id}/{path}", lineterm="",
        ))
    return {"diff": "\n".join(lines)}


def _reset_defense(db: sqlite3.Connection, run: dict) -> None:
    sid = run["submission_id"]
    if not sid or run["status"] != "passed":
        raise HTTPException(409, "Для повторной защиты нужна успешная серверная сдача с защитой")
    if db.execute(
        "SELECT 1 FROM ai_sessions WHERE submission_id=? AND status='active'", (sid,),
    ).fetchone():
        raise HTTPException(409, "Защита уже идёт")
    db.execute(
        "UPDATE ai_submissions SET understanding='pending', evidence_json='[]' WHERE id=?",
        (sid,),
    )


def _undo_defense(db: sqlite3.Connection, run: dict, previous: sqlite3.Row) -> None:
    # Never discard evidence that the learner has already supplied in a new defense.
    if db.execute(
        "SELECT 1 FROM ai_sessions WHERE submission_id=? AND created_at>=?",
        (run["submission_id"], previous["created_at"]),
    ).fetchone():
        raise HTTPException(409, "Повторная защита уже началась. Новые ответы сохранены.")
    db.execute(
        "UPDATE ai_submissions SET understanding=?, evidence_json=? WHERE id=?",
        (previous["previous_understanding"], previous["previous_evidence"], run["submission_id"]),
    )


@router.post("/{run_id}/decisions")
def decide(run_id: str, body: Decision, db: DbDep, teacher: Teacher) -> dict:
    with db:
        db.execute("BEGIN IMMEDIATE")
        teacher = authenticated_user(db, teacher)
        run = _load(db, teacher, run_id)
        current = _current(db, run)
        if current is None:
            raise HTTPException(409, "Выбери актуальную попытку ученика")
        revision = db.execute(
            "SELECT COALESCE(MAX(id), 0) FROM review_decisions WHERE run_id=?", (run_id,),
        ).fetchone()[0]
        if body.expected_event_id != revision:
            raise HTTPException(409, "Решение уже изменилось. Обнови проверку.")
        undo_of = None
        if body.action == "undo":
            undo_of = current["decision_id"]
            if not undo_of:
                raise HTTPException(409, "Действующее решение не найдено")
            if current["action"] == "redefend":
                previous = db.execute("SELECT * FROM review_decisions WHERE id=?", (undo_of,)).fetchone()
                _undo_defense(db, run, previous)
        elif current["decision_id"] is not None and current["action"] != "redefend":
            raise HTTPException(409, "Сначала отмени действующее решение")
        elif body.action == "redefend":
            if current["decision_id"]:
                raise HTTPException(409, "Повторная защита уже назначена")
            _reset_defense(db, run)
        db.execute(
            """INSERT INTO review_decisions
               (run_id, actor_id, actor_name, action, reason, undo_of, previous_understanding,
                previous_evidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, teacher["sub"], teacher["username"], body.action, body.reason, undo_of,
             run["understanding"], json.dumps(run["evidence"], ensure_ascii=False),
             datetime.now(UTC).isoformat()),
        )
        audit(db, teacher["sub"], _ACTIONS[body.action], "Проверка", run_id, {
            "task_id": run["task_id"], "student_id": run["student_id"], "reason": body.reason,
            "undo_of": undo_of,
        })
    return {"ok": True}


@router.post("/{run_id}/recheck")
async def replay(run_id: str, db: DbDep, teacher: Teacher) -> dict:
    run = _load(db, teacher, run_id)
    snapshot = db.execute(
        "SELECT payload FROM review_test_snapshots WHERE digest=?", (run["tests_digest"],)
    ).fetchone()
    if not run["can_recheck"] or snapshot is None:
        raise HTTPException(409, "Для перепроверки нужны сохранённые исходники и тесты")
    result, log = await run_in_threadpool(
        recheck, snapshot["payload"], run["code"], run["files"], load_settings(db).check_timeout_seconds,
    )
    with db:
        db.execute("BEGIN IMMEDIATE")
        teacher = authenticated_user(db, teacher)
        _authorize(db, teacher, run["student_id"])
        if not db.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone():
            raise HTTPException(409, "Проверка больше недоступна")
        db.execute(
            """INSERT INTO review_rechecks
               (run_id, actor_id, actor_name, status, passed_tests, total_tests, log, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, teacher["sub"], teacher["username"], result.status, result.passed_tests,
             result.total_tests, log[:8192], datetime.now(UTC).isoformat()),
        )
        audit(db, teacher["sub"], "Повторная проверка", "Проверка", run_id, {
            "status": result.status, "task_id": run["task_id"], "student_id": run["student_id"],
        })
    return {"status": result.status}
