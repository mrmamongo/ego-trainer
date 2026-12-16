"""Staff scope, assignments and account-level controls through the regular HTTP API."""

import csv
import io
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ego_server import auth, config, db, main
from ego_server.sync import sync_from_path


@pytest.fixture
def academy(tmp_path, monkeypatch):
    settings = config.Settings(_env_file=None, environment="test", db_path=tmp_path / "school.db")
    for module in (config, db, auth, main):
        monkeypatch.setattr(module, "settings", settings)
    with TestClient(main.app) as client, closing(db.get_connection()) as conn:
        catalog = Path(__file__).resolve().parents[1] / "docs/agent-projects/catalog"
        assert sync_from_path(conn, catalog).errors == 0
        for user, role in (("teacher", "mentor"), ("learner", "student"), ("owner", "admin")):
            conn.execute(
                "INSERT INTO students (id, username, role, password_hash, created_at) "
                "VALUES (?,?,?,'','today')",
                (user, user, role),
            )
        conn.commit()
        yield client


def _as(name="owner"):
    token = auth.create_token(user_id=name, username=name, role="student")
    return {"Authorization": f"Bearer {token}"}


def _change(client, resource, **data):
    response = client.put("/admin/learning/" + resource, headers=_as(), json=data)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_grants_limit_the_real_catalog_and_direct_access(academy):
    learner = _as("learner")
    route = "/admin/learning"
    assert academy.get(route, headers=learner).status_code == 403
    assert len(academy.get("/tasks", headers=learner).json()) == 6
    assert academy.get("/projects", headers=learner).json()[0]["course_id"] == "vibe"
    _change(academy, "courses", id="vibe", name="Вайбкодинг", revision=1, restricted=True)
    assert academy.get("/tasks", headers=learner).json() == []
    assert academy.get("/projects", headers=learner).json() == []
    assert not academy.get("/progress/me/breakdown", headers=learner).json()["tags"]
    for path in ("/tasks/CHAT01", "/tasks/CHAT01/hints", "/challenges/tcp_chat"):
        assert academy.get(path, headers=learner).status_code == 404
    assert (
        academy.post(
            "/check",
            headers=learner,
            json={
                "task_id": "CHAT01",
                "files": {"server.py": "pass"},
            },
        ).status_code
        == 404
    )
    group = _change(academy, "groups", name="Поток", mentor_id="teacher", members=["learner"])
    _change(
        academy,
        "grants",
        group_id=group,
        course_id="vibe",
        project_id="agent-network",
        folder_id="tcp_chat",
    )
    assert {row["id"] for row in academy.get("/tasks", headers=learner).json()} == {
        "CHAT01",
        "CHAT02",
        "CHAT03",
    }
    assert academy.get("/challenges/tcp_chat", headers=learner).status_code == 200
    assert academy.get("/projects", headers=learner).json()[0]["course_id"] == "vibe"
    assert academy.get("/challenges/reverse_tunnel", headers=learner).status_code == 404
    direct = _change(academy, "grants", student_id="learner", course_id="vibe", ends="2000-01-01")
    assert len(academy.get("/tasks", headers=learner).json()) == 3
    _change(academy, "grants", id=direct, revision=1, student_id="learner", course_id="vibe")
    _change(
        academy, "groups", id=group, revision=1, name="Поток", archived=True, members=["learner"]
    )
    assert len(academy.get("/tasks", headers=learner).json()) == 6
    _change(
        academy,
        "grants",
        id=direct,
        revision=2,
        student_id="learner",
        course_id="vibe",
        revoked=True,
    )
    assert academy.get("/tasks", headers=learner).json() == []
    assert (
        academy.put(
            route + "/courses",
            headers=_as(),
            json={
                "id": "vibe",
                "revision": 1,
                "name": "Старая правка",
            },
        ).status_code
        == 409
    )
    assert len(academy.get("/tasks", headers=_as()).json()) == 6


def test_group_policy_precedence_and_mentor_scope(academy):
    policy_path = "/admin/learning/students/learner/policy"
    assert not academy.get("/admin/students", headers=_as("teacher")).json()
    profile = _change(academy, "profiles", name="Чтение", policy={"allow_edits": False})
    group = _change(
        academy, "groups", name="Чат", profile_id=profile, members=["learner"], mentor_id="teacher"
    )
    assert len(academy.get("/admin/students", headers=_as("teacher")).json()) == 1
    assert not academy.get(policy_path, headers=_as()).json()["policy"]["allow_edits"]
    response = academy.put(
        "/admin/vibe/students/learner/behavior", headers=_as(), json={"allow_edits": True}
    )
    assert response.status_code == 200
    assert academy.get(policy_path, headers=_as()).json()["personal"]
    assert not academy.delete(policy_path, headers=_as()).json()["policy"]["allow_edits"]
    _change(academy, "groups", name="Новая", members=["learner"], transfer_from=group)
    assert not academy.get("/admin/students", headers=_as("teacher")).json()
    assert academy.get(policy_path, headers=_as()).json()["policy"]["allow_edits"]
    extra = _change(academy, "courses", name="Сети", restricted=True)
    _change(
        academy, "placement", project_id="agent-network", previous_course_id="vibe", course_id=extra
    )
    assert not academy.get("/tasks", headers=_as("learner")).json()
    assert academy.get("/admin/events", headers=_as("teacher")).status_code == 403
    assert (
        academy.get("/admin/events", headers=_as()).json()["events"][0]["entity_id"]
        == "agent-network"
    )


def test_ledger_adjustments_are_idempotent_and_inspectable(academy):
    path = "/admin/ai/students/learner/adjustments"
    adjustment = {"request_id": "r1", "reason": "Возврат", "amount_usd": "1.250000"}
    for _ in range(2):
        value = academy.post(path, headers=_as(), json=adjustment)
        assert value.status_code == 200, value.text
    assert float(value.json()["balance_usd"]) == 1.25
    assert (
        academy.post(path, headers=_as(), json={**adjustment, "amount_usd": -2}).status_code == 409
    )
    assert (
        academy.post(
            path,
            headers=_as(),
            json={
                **adjustment,
                "request_id": "r2",
                "amount_usd": -2,
            },
        ).status_code
        == 409
    )
    assert academy.post(path, headers=_as("teacher"), json=adjustment).status_code == 403
    ledger = academy.get("/admin/ai/ledger?student_id=learner", headers=_as()).json()
    assert len(ledger["rows"]) == 1
    assert ledger["rows"][0]["reason"] == "Возврат"
    assert academy.get("/admin/operations", headers=_as()).status_code == 200


def test_csv_exports_all_filtered_rows_and_escapes_cells(academy):
    with closing(db.get_connection()) as conn, conn:
        conn.executemany(
            "INSERT INTO ai_adjustments VALUES ('learner',?,1,'owner',?,'2026-01-02')",
            [(str(index), "=A2") for index in range(501)],
        )
        conn.execute("INSERT INTO ai_adjustments VALUES ('learner','old',1,'owner','x','2025-01-01')")
    url = "/admin/ai/ledger?student_id=learner&start=2026-01-01"
    page = academy.get(url, headers=_as()).json()
    assert len(page["rows"]) == 500 and page["more"]
    export = url + "&export_csv=true"
    assert academy.get(export, headers=_as("teacher")).status_code == 403
    result = academy.get(export, headers=_as())
    assert result.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(result.content.decode("utf-8-sig"))))
    assert len(rows) == 502 and all(row[8] == "'=A2" for row in rows[1:])


def test_admin_settings_restore_does_not_log_secrets(academy):
    path = "/admin/settings"
    snapshot = academy.get(path, headers=_as()).json()
    body = {
        "config": {**snapshot["config"], "service_name": "Новая школа"},
        "expected_revision": snapshot["revision"],
        "api_key": "never-in-history",
    }
    saved = academy.put(path, headers=_as(), json=body)
    assert saved.status_code == 200, saved.text
    history = academy.get("/admin/events?entity_id=settings", headers=_as())
    assert "never-in-history" not in history.text
    event = history.json()["events"][0]["id"]
    restored = academy.post(f"/admin/events/{event}/restore?revision=1", headers=_as())
    assert restored.status_code == 200, restored.text
    assert restored.json()["config"]["service_name"] == snapshot["config"]["service_name"]
    assert (
        academy.post(f"/admin/events/{event}/restore?revision=1", headers=_as()).status_code == 409
    )


def test_preview_rolls_back_if_the_catalog_changed(academy):
    source = str(Path(__file__).resolve().parents[1] / "docs/agent-projects/catalog")
    current = academy.get("/admin/settings", headers=_as()).json()
    saved = academy.put(
        "/admin/settings",
        headers=_as(),
        json={
            "config": {**current["config"], "content_path": source},
            "expected_revision": current["revision"],
        },
    )
    assert saved.status_code == 200, saved.text
    preview = academy.post("/admin/sync/preview", headers=_as()).json()
    body = {"path": source, "expected_plan": preview["plan_id"]}
    with closing(db.get_connection()) as conn, conn:
        conn.execute("UPDATE projects SET name='Правка' WHERE id='agent-network'")
        original_log_count = conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0]
    stale = academy.post("/admin/sync-tasks", headers=_as(), json=body)
    assert stale.status_code == 409
    with closing(db.get_connection()) as conn:
        assert conn.execute("SELECT name FROM projects").fetchone()[0] == "Правка"
        assert conn.execute("SELECT COUNT(*) FROM sync_log").fetchone()[0] == original_log_count
    body["expected_plan"] = academy.post("/admin/sync/preview", headers=_as()).json()["plan_id"]
    result = academy.post("/admin/sync-tasks", headers=_as(), json=body)
    assert result.status_code == 200 and result.json()["errors"] == 0
