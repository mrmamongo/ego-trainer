"""Staff decisions never replace a learner's attempts or source snapshots."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ego_server import config, db
from ego_server.auth import create_token
from ego_server.main import app
from ego_server.review_progress import student_summaries
from ego_server.sync import sync_from_path
from tests.conftest import assign_test_mentor
from tests.test_server_ai import CODE, STATEMENT


def _headers(role: str) -> dict:
    token = create_token(user_id=role, username=role, role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def reviews(tmp_path, monkeypatch):
    database = tmp_path / "reviews.db"
    monkeypatch.setattr(config.settings, "db_path", database)
    monkeypatch.setattr(db.settings, "db_path", database)
    path = tmp_path / "task_t1.md"
    path.write_text(STATEMENT, encoding="utf-8")
    connection = db.get_connection()
    try:
        db.init_schema(connection)
        with connection:
            for role in ("student", "mentor", "admin"):
                connection.execute(
                    "INSERT INTO students (id, username, role, password_hash, created_at) "
                    "VALUES (?, ?, ?, '', 'now')", (role, role, role),
                )
            connection.execute(
                """INSERT INTO tasks (id, block, slug, task_id, title, level, version,
                content_hash, md_path, created_at, updated_at) VALUES
                ('T1', 'T', 'test', 'T1', 'Sum', 'easy', '1.0.0', 'hash', ?, 'now', 'now')""",
                (str(path),),
            )
        with TestClient(app) as client:
            yield client, connection
    finally:
        connection.close()


def _check(client, code=CODE):
    r = client.post("/check", json={"task_id": "T1", "student_code": code}, headers=_headers("student"))
    assert r.status_code == 200, r.text
    return client.get("/admin/reviews", headers=_headers("admin")).json()[0]["run_id"]


def test_snapshot_comparison_recheck_and_scope(reviews):
    client, conn = reviews
    first = _check(client, CODE.replace("sum(values)", "0"))
    last = _check(client)
    path = f"/admin/reviews/{last}"
    assert client.get(path, headers=_headers("student")).status_code == 403
    mentor = _headers("mentor")
    assert not client.get("/admin/reviews", headers=mentor).json()
    assert client.get(path, headers=mentor).status_code == 403
    assign_test_mentor("mentor", "student")
    data = client.get(path, headers=mentor).json()
    assert data["source"] == "server" and data["code"] == CODE
    assert "PRIVATE_REFERENCE" not in json.dumps(data)
    assert data["current"]["credited"] and len(data["attempts"]) == 2
    assert "+    return sum" in client.get(f"{path}/compare/{first}", headers=mentor).json()["diff"]
    # The catalog may change after the submission. Only the original checks apply.
    with conn:
        conn.execute("UPDATE tasks SET md_path='/absent'")
    assert client.post(f"{path}/recheck", headers=mentor).json()["status"] == "passed"
    replayed = client.get(path, headers=mentor).json()
    assert replayed["rechecks"][0]["status"] == "passed"
    assert len(replayed["attempts"]) == 2
    assert conn.execute("SELECT COUNT(*) FROM review_test_snapshots").fetchone()[0] == 1


def test_decision_revision_and_current_submission(reviews):
    client, conn = reviews
    first = _check(client, CODE.replace("sum(values)", "0"))
    path = f"/admin/reviews/{first}/decisions"
    admin = _headers("admin")
    decision = {"action": "credit", "reason": "Зачёт на занятии", "expected_event_id": 0}
    assert client.post(path, headers=admin, json={**decision, "reason": "  "}).status_code == 422
    assert client.post(path, headers=admin, json=decision).status_code == 200
    assert client.post(path, headers=admin, json=decision).status_code == 409
    row = client.get("/progress/me", headers=_headers("student")).json()[0]
    assert row["credited"] and row["manual_credit"] and row["status"] != "passed"
    assert student_summaries(conn)["student"]["tasks_passed"] == 1
    undo = {"action": "undo", "reason": "Уточнение", "expected_event_id": 1}
    assert client.post(path, headers=admin, json=undo).status_code == 200
    assert student_summaries(conn)["student"]["tasks_passed"] == 0
    assert conn.execute("SELECT COUNT(*) FROM admin_events WHERE kind='Проверка'").fetchone()[0] == 2
    _check(client)
    assert client.post(path, headers=admin, json={**decision, "expected_event_id": 2}).status_code == 409
    assert student_summaries(conn)["student"]["tasks_passed"] == 1


def test_repeat_defense_and_compatible_versions(reviews):
    client, conn = reviews
    with conn:
        conn.execute("INSERT INTO ai_accounts(student_id,enabled,defense_required) VALUES ('student',1,1)")
    run = _check(client)
    admin = _headers("admin")
    path = f"/admin/reviews/{run}/decisions"
    assert student_summaries(conn)["student"]["tasks_defense"] == 1
    with conn:
        conn.execute("UPDATE ai_submissions SET understanding='confirmed'")
        conn.execute(
            "INSERT INTO task_versions (task_id,version,content_hash,md_path,created_at) "
            "VALUES ('T1','1.0.0','hash','path','now')"
        )
        conn.execute("UPDATE tasks SET version='1.0.1'")
    assert student_summaries(conn)["student"]["tasks_passed"] == 1
    body = {"action": "redefend", "reason": "Повторить трассировку", "expected_event_id": 0}
    assert client.post(path, headers=admin, json=body).status_code == 200
    row = client.get("/progress/me", headers=_headers("student")).json()[0]
    assert not row["credited"] and row["review_comment"] == body["reason"]
    assert row["effective_version"] == "1.0.1" and row["version"] == "1.0.0"
    undo = {"action": "undo", "reason": "Ответ уже получен", "expected_event_id": 1}
    assert client.post(path, headers=admin, json=undo).status_code == 200
    assert student_summaries(conn)["student"]["tasks_passed"] == 1
    _check(client, CODE.replace("sum(values)", "0"))
    summary = student_summaries(conn)["student"]
    assert summary["tasks_total"] == 1 and summary["tasks_passed"] == 0


def test_pushed_results_have_no_server_test_or_code_snapshots(reviews):
    client, conn = reviews
    student = _headers("student")
    with conn:
        conn.execute("INSERT INTO ai_accounts(student_id,enabled,defense_required) VALUES ('student',1,1)")
    body = {"task_id": "T1", "status": "passed", "version": "1.0.0", "solution_hash": "100", "log": "ok"}
    row = client.post("/progress/push", json=body, headers=student).json()
    assert not row["credited"] and row["review_status"] == "needs_review"
    admin = _headers("admin")
    run_id = client.get("/admin/reviews", headers=admin).json()[0]["run_id"]
    path = f"/admin/reviews/{run_id}"
    info = client.get(path, headers=admin).json()
    assert info["source"] == "push" and info["code"] is None and not info["can_recheck"]
    assert client.post(path + "/recheck", headers=admin).status_code == 409
    body = {"action": "return", "reason": "Отправь на сервер", "expected_event_id": 0}
    assert client.post(path + "/decisions", headers=admin, json=body).status_code == 200
    updated = client.get("/progress/me", headers=student).json()[0]
    assert updated["review_status"] == "returned" and updated["review_comment"] == body["reason"]


def test_recheck_challenge_files_and_all_previous_stages(reviews):
    client, conn = reviews
    catalog = Path(__file__).parent / "fixtures" / "challenges_catalog"
    with conn:
        assert not sync_from_path(conn, catalog).errors
    solution = catalog / "projects" / "kv-track" / "folders" / "kv_store" / "solution"
    files = {path.relative_to(solution).as_posix(): path.read_text(encoding="utf-8")
             for path in solution.rglob("*") if path.is_file()}
    checked = client.post("/check", headers=_headers("student"), json={"task_id": "KV02", "files": files})
    assert checked.json()["status"] == "passed"
    admin = _headers("admin")
    run = client.get("/admin/reviews", headers=admin).json()[0]
    path = f"/admin/reviews/{run['run_id']}"
    assert client.get(path, headers=admin).json()["files"] == files
    assert client.post(path + "/recheck", headers=admin).json()["status"] == "passed"
    assert client.get(path, headers=admin).json()["rechecks"][0]["total_tests"] == checked.json()["total_tests"]
