"""Teacher read access to existing multi-file stages through the regular Studio routes."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ego_server import config, content_config, db
from ego_server.main import app
from tests.conftest import create_test_user


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def studio_client(tmp_path, monkeypatch):
    database = tmp_path / "studio.db"
    monkeypatch.setattr(config.settings, "db_path", database)
    monkeypatch.setattr(db.settings, "db_path", database)
    with TestClient(app) as client:
        token, _ = create_test_user(client, "teacher", "demo-password", "admin")
        yield client, {"Authorization": f"Bearer {token}"}


def _sync(client, admin, root, monkeypatch):
    monkeypatch.setattr(content_config.content_settings, "repo_url", str(root))
    result = client.post("/admin/sync-tasks", headers=admin, json={"path": str(root)})
    assert result.status_code == 200 and result.json()["errors"] == 0, result.text


def test_all_six_agent_stages_open_in_studio(studio_client, tmp_path, monkeypatch):
    client, admin = studio_client
    root = tmp_path / "catalog"
    shutil.copytree(ROOT / "docs" / "agent-projects" / "catalog", root)
    _sync(client, admin, root, monkeypatch)
    response = client.get("/admin/catalog", headers=admin)
    assert response.status_code == 200
    project = next(project for project in response.json()["projects"] if project["id"] == "agent-network")
    seen = []
    for folder in project["folders"]:
        assert [task["challenge_stage"] for task in folder["tasks"]] == [1, 2, 3]
        for task in folder["tasks"]:
            seen.append(task["id"])
            path = f"/admin/tasks/{task['id']}/studio"
            response = client.get(path, headers=admin)
            assert response.status_code == 200, response.text
            row = response.json()
            assert not row["writable"] and row["solution_py"] == ""
            assert "## Условие" in row["markdown"] and "@case" in row["tests_py"]
            info = row["challenge"]
            assert info["stage"] == task["challenge_stage"]
            assert info["workspace"]["entry"] in info["solution"]
            assert "local_check.py" in info["starter"]
            assert len(info["starter"]) == (5 if folder["id"] == "tcp_chat" else 7)
            assert info["starter"] != info["solution"]

    assert set(seen) == {"CHAT01", "CHAT02", "CHAT03", "TUN01", "TUN02", "TUN03"}
    path = "/admin/tasks/CHAT01/studio"
    write = {key: row[key] for key in ("markdown", "solution_py", "tests_py")}
    write.update(expected_version=row["version"], expected_content_etag=row["content_etag"])
    assert client.put(path, headers=admin, json=write).status_code == 409
    assert client.post(f"{path}/validate", headers=admin, json=write).status_code == 409
    assert not list(root.rglob("stage_*.solution.py"))
    student, _ = create_test_user(client, "learner", "demo-password", "student")
    assert client.get(path, headers={"Authorization": f"Bearer {student}"}).status_code == 403
    mentor, _ = create_test_user(client, "mentor", "demo-password", "mentor")
    assert client.get(path, headers={"Authorization": f"Bearer {mentor}"}).status_code == 200


def test_studio_shows_intermediate_solution_and_rejects_escaping_paths(studio_client, tmp_path, monkeypatch):
    client, admin = studio_client
    root = tmp_path / "catalog"
    shutil.copytree(ROOT / "tests" / "fixtures" / "challenges_catalog", root)
    _sync(client, admin, root, monkeypatch)
    path = "/admin/tasks/KV02/studio"
    stage = client.get(path, headers=admin).json()["challenge"]
    assert {"commands.py", "main.py"} <= set(stage["stage_solution"])
    escaped = tmp_path / "stage_02_save.md"
    escaped.write_text("external-content", encoding="utf-8")
    connection = db.get_connection()
    try:
        with connection:
            connection.execute("UPDATE tasks SET md_path=? WHERE id='KV02'", (str(escaped),))
    finally:
        connection.close()
    response = client.get(path, headers=admin)
    assert response.status_code == 404 and "external-content" not in response.text
