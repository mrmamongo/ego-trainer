import json

import httpx
import pytest
from fastapi.testclient import TestClient

from ego_server import config
from ego_server.auth import create_token
from ego_server.db import get_connection
from ego_server.main import app
from ego_server.routers import vibe, vibe_admin


class BifrostMock:
    def __init__(self):
        self.key = None
        self.created = 0
        self.raced = False
        self.failed = False
        self.last_update = None

    def handle(self, request):
        if self.failed:
            return httpx.Response(500, json={"error": "private provider details"})
        if request.method == "POST" and request.url.path.endswith("/rotate"):
            self.key["value"] = "sk-bf-test-rotated"
            return httpx.Response(200, json={"virtual_key": self.key})
        if request.method == "POST":
            body = json.loads(request.content)
            self.created += 1
            self.key = {"id": "vk-id", "value": "sk-bf-test", **body}
            self.key["rate_limit"]["token_current_usage"] = 0
            if self.raced:
                return httpx.Response(409)
            return httpx.Response(200, json={"virtual_key": self.key})
        if request.method == "PUT":
            assert request.url.path.endswith("/vk-id")
            self.last_update = json.loads(request.content)
            if rate := self.last_update.get("rate_limit"):
                self.key["rate_limit"].update(rate)
            self.key.update({k: v for k, v in self.last_update.items() if k != "rate_limit"})
            return httpx.Response(200, json={"virtual_key": self.key})
        if request.url.path.endswith("/vk-id"):
            return httpx.Response(200, json={"virtual_key": self.key})
        assert request.url.params["redact_values"] == "true"
        assert request.url.params["metadata_cogito_instance"] == "test"
        keys = [{**self.key, "value": "sk-b****************test"}] if self.key else None
        return httpx.Response(200, json={"virtual_keys": keys, "total_count": int(bool(keys))})


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    gateway = BifrostMock()
    monkeypatch.setattr(config.settings, "db_path", tmp_path / "cogito.db")
    monkeypatch.setattr(
        config.settings,
        "vibe",
        config.VibeSettings(
            instance="test",
            admin_url="http://bifrost.test",
            admin_username="pilot",
            admin_password="test-secret",
            base_url="http://bifrost.test/v1",
            providers={
                "mock": {
                    "allowed_models": ["mock-small", "mock-large"],
                    "key_ids": ["provider-key-id"],
                }
            },
            student_limits={"approved": 100, "mentor": 100},
            window_hours=24,
        ),
    )
    monkeypatch.setattr(
        vibe,
        "open_management_client",
        lambda settings: httpx.Client(
            base_url=str(settings.admin_url),
            transport=httpx.MockTransport(gateway.handle),
        ),
    )
    monkeypatch.setattr(vibe_admin, "open_management_client", vibe.open_management_client)
    with TestClient(app) as client:
        connection = get_connection()
        try:
            connection.executemany(
                "INSERT INTO students (id, username, role, password_hash, created_at) "
                "VALUES (?, ?, ?, '', 'now')",
                [
                    ("approved", "approved", "student"),
                    ("other", "other", "student"),
                    ("mentor", "mentor", "mentor"),
                    ("admin", "admin", "admin"),
                ],
            )
            connection.commit()
        finally:
            connection.close()
        yield client, gateway


def _auth(student_id):
    token = create_token(user_id=student_id, username=student_id, role="student")
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    "state", ["unconfigured", "available", "denied", "unavailable", "invalid_response", "timeout"]
)
def test_operations_checks_management_without_issuing_a_key(pilot, monkeypatch, state):
    from ego_server import vibe_gateway

    client, gateway = pilot
    probes = []

    def respond(request):
        probes.append(request)
        assert request.method == "GET" and request.url.path == "/api/governance/virtual-keys"
        assert request.url.params["redact_values"] == "true"
        assert request.url.params["limit"] == "1"
        if state == "timeout":
            raise httpx.ReadTimeout("private gateway error")
        if state == "available":
            return gateway.handle(request)
        code = {"denied": 403, "unavailable": 503, "invalid_response": 200}[state]
        return httpx.Response(code, text="private gateway error")

    if state == "unconfigured":
        monkeypatch.setattr(config.settings, "vibe", None)
    monkeypatch.setattr(vibe_gateway, "open_management_client", lambda settings: httpx.Client(
        base_url=str(settings.admin_url), transport=httpx.MockTransport(respond)
    ))
    assert client.get("/admin/operations", headers=_auth("mentor")).status_code == 403
    assert not probes
    result = client.get("/admin/operations", headers=_auth("admin"))
    assert result.status_code == 200 and result.json()["gateway_status"] == state
    assert result.headers["cache-control"] == "no-store"
    assert "private gateway error" not in result.text and "test-secret" not in result.text
    assert len(probes) == (0 if state == "unconfigured" else 1)
    assert not gateway.created


def test_unapproved_accounts_cannot_provision_keys(pilot):
    client, gateway = pilot
    assert client.get("/vibe/access").status_code == 401
    assert client.post("/vibe/key").status_code == 401
    for student in ["other", "mentor"]:
        access = client.get("/vibe/access", headers=_auth(student)).json()
        assert access["enabled"] and not access["granted"]
        assert client.post("/vibe/key", headers=_auth(student)).status_code == 403
    assert gateway.created == 0


@pytest.mark.parametrize("raced", [False, True])
def test_key_is_reused_and_access_only_returns_usage(pilot, raced):
    client, gateway = pilot
    gateway.raced = raced
    headers = _auth("approved")
    before = client.get("/vibe/access", headers=headers)
    assert before.status_code == 200 and not before.json()["has_key"]
    assert before.json()["models"] == ["mock/mock-small", "mock/mock-large"]
    for _ in range(2):
        response = client.post("/vibe/key", headers=headers)
        assert response.json() == {"api_key": "sk-bf-test"}
        assert response.headers["cache-control"] == "no-store"
    assert gateway.created == 1
    assert gateway.key["provider_configs"] == [{
        "provider": "mock", "allowed_models": ["mock-small", "mock-large"],
        "key_ids": ["provider-key-id"],
    }]
    assert gateway.key["rate_limit"]["token_max_limit"] == 100
    gateway.key["rate_limit"]["token_current_usage"] = 42
    after = client.get("/vibe/access", headers=headers)
    assert after.json()["has_key"]
    assert after.json()["tokens_used"] == 42
    assert after.json()["token_limit"] == 100
    assert after.json()["window_hours"] == 24
    assert "sk-b" not in after.text


def test_admin_limits_a_new_grant_and_updates_the_same_virtual_key(pilot):
    client, gateway = pilot
    path = "/admin/vibe/students/other/access"
    admin, student = _auth("admin"), _auth("other")
    body = {"enabled": True, "models": ["mock/mock-large"], "token_limit": 800}
    assert client.get(path, headers=student).status_code == 403
    assert client.put(path, headers=_auth("mentor"), json=body).status_code == 403
    assert client.put(path, headers=admin, json={**body, "models": ["mock/*"]}).status_code == 422
    assert not client.get("/vibe/access", headers=student).json()["granted"]
    granted = client.put(path, headers=admin, json=body)
    assert granted.status_code == 200 and "sk-bf-" not in granted.text
    assert granted.json()["models"] == ["mock/mock-large"]
    assert client.post("/vibe/key", headers=student).json() == {"api_key": "sk-bf-test"}

    gateway.key["rate_limit"]["token_current_usage"] = 42
    gateway.key["provider_configs"][0]["id"] = 15
    updated = client.put(path, headers=admin, json={**body, "token_limit": 500})
    assert updated.status_code == 200
    assert updated.json()["tokens_used"] == 42
    assert gateway.created == 1 and gateway.key["id"] == "vk-id"
    assert gateway.last_update["provider_configs"] == [{
        "id": 15, "provider": "mock", "allowed_models": ["mock-large"],
        "key_ids": ["provider-key-id"],
    }]
    assert client.put(path, headers=admin, json={"enabled": False}).status_code == 200
    assert gateway.last_update == {"is_active": False}
    assert not client.get("/vibe/access", headers=student).json()["granted"]
    assert client.post("/vibe/key", headers=student).status_code == 403


def test_admin_can_revoke_an_env_grant_before_key_issuance(pilot):
    client, gateway = pilot
    path = "/admin/vibe/students/approved/access"
    assert client.put(path, headers=_auth("admin"), json={"enabled": False}).status_code == 200
    assert gateway.created == 1 and gateway.key["is_active"] is False
    assert client.post("/vibe/key", headers=_auth("approved")).status_code == 403


def test_key_rotation_and_revocation_preserve_usage_and_custom_window(pilot):
    client, gateway = pilot
    path = "/admin/vibe/students/other"
    admin, student = _auth("admin"), _auth("other")
    grant = {"enabled": True, "models": ["mock/mock-small"], "token_limit": 240, "window_hours": 48}
    assert client.put(path + "/access", headers=admin, json=grant).status_code == 200
    gateway.key["rate_limit"].update(token_current_usage=34, token_last_reset="2026-03-01T10:00:00Z")
    assert client.post(path + "/key/rotate", headers=student).status_code == 403
    rotated = client.post(path + "/key/rotate", headers=admin)
    assert rotated.status_code == 200 and "sk-bf-" not in rotated.text
    assert rotated.json()["window"] == "48h"
    assert rotated.json()["reset_at"] == "2026-03-03T10:00:00Z"
    assert rotated.json()["tokens_used"] == 34
    assert client.post("/vibe/key", headers=student).json()["api_key"] == "sk-bf-test-rotated"
    response = client.post(path + "/key/revoke", headers=admin)
    assert response.status_code == 200 and not response.json()["enabled"]
    assert client.post("/vibe/key", headers=student).status_code == 403
    assert gateway.created == 1
    gateway.key["value"] = "sk-bf-pre-suspension"
    assert client.put(path + "/access", headers=admin, json=grant).status_code == 200
    assert client.post("/vibe/key", headers=student).json()["api_key"] == "sk-bf-test-rotated"
    assert gateway.key["rate_limit"]["token_current_usage"] == 34


def test_agent_behavior_is_private_and_available_without_bifrost(pilot, monkeypatch):
    client, _ = pilot
    monkeypatch.setattr(config.settings, "vibe", None)
    path = "/admin/vibe/students/approved/behavior"
    body = {"instructions": "Сначала объясни критерии.", "require_read_approval": True,
            "allow_edits": False, "allow_skills": False, "allow_docs_mcp": False}
    assert client.put(path, headers=_auth("approved"), json=body).status_code == 403
    assert client.put(path, headers=_auth("admin"), json=body).json() == body
    access = client.get("/vibe/access", headers=_auth("approved")).json()
    assert not access["enabled"] and access["agent_policy"] == body
    other = client.get("/vibe/access", headers=_auth("other")).json()
    assert other["agent_policy"]["instructions"] == "" and other["agent_policy"]["allow_edits"]


def test_revoked_key_is_not_recreated_and_other_keys_are_not_revealed(pilot):
    client, gateway = pilot
    headers = _auth("approved")
    assert client.post("/vibe/key", headers=headers).status_code == 200
    gateway.key["is_active"] = False
    assert client.post("/vibe/key", headers=headers).status_code == 403
    assert gateway.created == 1
    gateway.key["metadata"]["cogito_student"] = "foreign"
    response = client.post("/vibe/key", headers=headers)
    assert response.status_code == 503
    assert "sk-b" not in response.text


def test_gateway_error_is_sanitized_and_feature_can_be_disabled(pilot, monkeypatch):
    client, gateway = pilot
    gateway.failed = True
    headers = _auth("approved")
    for response in (
        client.get("/vibe/access", headers=headers),
        client.post("/vibe/key", headers=headers),
    ):
        assert response.status_code == 503
        assert "private provider details" not in response.text
    monkeypatch.setattr(config.settings, "vibe", None)
    assert not client.get("/vibe/access", headers=headers).json()["enabled"]
    assert client.post("/vibe/key", headers=headers).status_code == 404


def test_vibe_uses_canonical_cogito_origin_when_no_gateway_url_is_explicit(pilot, monkeypatch):
    client, _ = pilot
    headers = _auth("approved")
    assert (
        client.get("/vibe/access", headers=headers).json()["base_url"] == "http://bifrost.test/v1"
    )

    monkeypatch.setattr(config.settings.vibe, "base_url", None)
    monkeypatch.setattr(config.settings, "public_url", "https://cogito.example/")
    before = client.get("/vibe/access", headers=headers)
    assert before.status_code == 200
    assert before.json()["base_url"] == "https://cogito.example/vibe/v1"
    assert client.post("/vibe/key", headers=headers).status_code == 200
    after = client.get("/vibe/access", headers=headers)
    assert after.status_code == 200
    assert after.json()["base_url"] == "https://cogito.example/vibe/v1"


def test_same_origin_vibe_requires_an_explicit_cogito_origin(pilot, monkeypatch):
    monkeypatch.setattr(config.settings.vibe, "base_url", None)
    for bad_url in ("", "https://example.test/other", "http://example.test"):
        monkeypatch.setattr(config.settings, "public_url", bad_url)
        with pytest.raises(RuntimeError, match="EGO_PUBLIC_URL"):
            config.validate_runtime_settings(config.settings)
