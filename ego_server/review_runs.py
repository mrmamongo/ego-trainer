"""Persist submitted work and the exact checker inputs needed for a replay."""

import hashlib
import json
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Literal

from ego.checker import (
    CheckResult,
    StageTests,
    format_check_result,
    format_stage_check_result,
    run_check,
    run_stage_check,
)
from ego.models import Task


def _snapshot_task(task: Task) -> dict:
    # Store content once per distinct test set. Replays never read the live catalog.
    return {
        "task": task.model_dump(mode="json", exclude={"tests_file", "md_path"}),
        "tests": task.tests_file.read_text(encoding="utf-8") if task.tests_file else None,
    }


def test_snapshot(task: Task, stages: list[StageTests], workspace: dict | None) -> str:
    items = []
    for stage in stages:
        items.append({"number": stage.number, "title": stage.title, **_snapshot_task(stage.task)})
        if stage.task.id == task.id:
            break
    data = {"stages": items, "workspace": workspace} if items else _snapshot_task(task)
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _restore_task(item: dict, directory: Path) -> Task:
    tests_file = None
    if item["tests"] is not None:
        tests_file = directory / f"task_{item.get('number', 0)}.tests.py"
        tests_file.write_text(item["tests"], encoding="utf-8", newline="")
    return Task(**item["task"], tests_file=tests_file, md_path=directory / "task.md")


def recheck(payload: str, code: str | None, files: dict | None, timeout: float) -> tuple[CheckResult, str]:
    data = json.loads(payload)
    with tempfile.TemporaryDirectory(prefix="cogito-recheck-") as tmp:
        root = Path(tmp)
        if files is not None:
            stages = [
                StageTests(_restore_task(item, root), item["number"], item["title"])
                for item in data["stages"]
            ]
            result = run_stage_check(
                stages[-1].task, files, stages=stages, timeout=timeout, workspace=data["workspace"]
            )
            return result, format_stage_check_result(result)
        if code is None:
            raise ValueError("No stored source")
        result = run_check(_restore_task(data, root), code, timeout=timeout)
        return result, format_check_result(result)


def record_attempt(
    db: sqlite3.Connection,
    student_id: str,
    task_id: str,
    version: str,
    status: str,
    passed_tests: int,
    total_tests: int,
    solution_hash: str,
    log: str,
    created_at: str,
    *,
    source: Literal["server", "push"],
    student_code: str | None = None,
    files: dict | None = None,
    snapshot: str | None = None,
) -> None:
    run_id = uuid.uuid4().hex
    digest = None
    with db:
        db.execute(
            """INSERT INTO progress (student_id, task_id, version, status, attempts,
                passed_tests, total_tests, last_run_at) VALUES (?, ?, ?, ?, 1, ?, ?, ?)
               ON CONFLICT(student_id, task_id, version) DO UPDATE SET
                status=excluded.status, attempts=progress.attempts+1,
                passed_tests=excluded.passed_tests, total_tests=excluded.total_tests,
                last_run_at=excluded.last_run_at""",
            (student_id, task_id, version, status, passed_tests, total_tests, created_at),
        )
        db.execute(
            """INSERT INTO runs (id, student_id, task_id, version, solution_hash, status,
               log, files_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, student_id, task_id, version, solution_hash, status, log[:8192],
             json.dumps(files, ensure_ascii=False) if files is not None else None, created_at),
        )
        if snapshot is not None:
            digest = hashlib.sha256(snapshot.encode()).hexdigest()
            db.execute(
                "INSERT OR IGNORE INTO review_test_snapshots (digest, payload) VALUES (?, ?)",
                (digest, snapshot),
            )
        db.execute(
            """INSERT INTO review_run_details
               (run_id, source, student_code, tests_digest, passed_tests, total_tests)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (run_id, source, student_code, digest, passed_tests, total_tests),
        )
