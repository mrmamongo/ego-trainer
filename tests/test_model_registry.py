import json

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ego_server import config, model_registry
from ego_server.auth import create_token
from ego_server.db import get_connection
from ego_server.main import app
from ego_server.routers import model_registry as router, vibe_admin


CATALOG = "/admin/model-registry/opencode-go/catalog"
MODELS = "/admin/model-registry/opencode-go/models"
ACCESS = "/admin/vibe/students/student/access"
KEY = "oc_sk_registry-test-secret"


def headers(user_id):
    token = create_token(user_id=user_id, username=user_id, role=user_id)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def registry_client(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "db_path", tmp_path / "registry.db")
    monkeypatch.setattr(config.settings, "settings_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(
        config.settings, "vibe",
        config.VibeSettings(
            instance="test", admin_url="http://bifrost.test", base_url="http://bifrost.test/v1", admin_username="test",
            admin_password="test-management-password", encrypted_provider_keys=True,
        ),
    )
    provider = None
    key = None
    grants = []

    def transport(req):
        nonlocal provider, key
        path = req.url.path
        method = req.method
        body = json.loads(req.content) if req.content else {}
        if path.startswith("/api/providers/cogito-") and path.count("/") == 3 and method == "GET":
            return httpx.Response(200, json=provider) if provider else httpx.Response(404)
        if path == "/api/providers" and method == "POST":
            assert body["network_config"]["base_url"] == model_registry.OPENCODE_GO_BASE
            assert body["custom_provider_config"]["base_provider_type"] == "openai"
            assert "keys" not in body
            provider = body
            return httpx.Response(200, json=body)
        if path.startswith("/api/providers/cogito-") and path.endswith("/keys"):
            if method == "GET":
                return httpx.Response(200, json={"keys": [key] if key else []})
            assert method == "POST" and body["value"] == KEY
            key = {"id": "managed-key", "name": body["name"]}
            return httpx.Response(201, json={"key": key})
        if path.endswith("/keys/managed-key") and method == "PUT":
            assert body["value"] in {KEY, KEY + "-rotated"}
            key["models"] = body["models"]
            return httpx.Response(200, json={"key": key})
        if path.endswith("/keys/managed-key") and method == "DELETE":
            key = None
            return httpx.Response(204)
        if path == "/api/governance/virtual-keys" and method == "GET":
            return httpx.Response(200, json={"virtual_keys": [], "total_count": 0})
        if path == "/api/governance/virtual-keys" and method == "POST":
            grants.append(body)
            return httpx.Response(200, json={"virtual_key": {"id": "vk-test", **body}})
        raise AssertionError(f"Unexpected gateway request {method} {path}")

    def open_gateway(settings):
        return httpx.Client(base_url=str(settings.admin_url), transport=httpx.MockTransport(transport))

    monkeypatch.setattr(router, "open_management_client", open_gateway)
    monkeypatch.setattr(vibe_admin, "open_management_client", open_gateway)
    monkeypatch.setattr(
        model_registry, "fetch_opencode_models",
        lambda secret: [model_registry.CatalogModel(id="go-test", name="Go test")],
    )
    with TestClient(app) as client:
        db = get_connection()
        try:
            db.executemany(
                "INSERT INTO students (id, username, role, password_hash, created_at) VALUES (?, ?, ?, '', 'now')",
                [(role, role, role) for role in ("admin", "student")],
            )
            db.commit()
        finally:
            db.close()
        yield client, grants


def test_registry_encrypts_rotates_and_offers_only_published_models(registry_client):
    client, grants = registry_client
    admin = headers("admin")
    assert client.get("/admin/model-registry", headers=headers("student")).status_code == 403
    assert client.get("/admin/model-registry", headers=admin).headers["cache-control"] == "no-store"
    invalid = client.post(CATALOG, headers=admin, json={"api_key": KEY})
    assert invalid.status_code == 422 and KEY not in invalid.text

    response = client.post(CATALOG, headers=admin, json={"revision": 0, "api_key": KEY})
    assert response.status_code == 200 and KEY not in response.text
    snapshot = response.json()
    assert snapshot["credential_saved"] and snapshot["credential_pending"]
    assert client.get(ACCESS, headers=admin).json()["model_options"] == []
    db = get_connection()
    try:
        saved = model_registry.entry(db)["credential"]
        assert KEY not in saved
        assert model_registry.credential_cipher().decrypt(saved.encode()).decode() == KEY
    finally:
        db.close()

    assert client.put(MODELS, headers=admin, json={"revision": 1, "models": ["wrong"]}).status_code == 422
    published = client.put(MODELS, headers=admin, json={"revision": 1, "models": ["go-test"]})
    assert published.status_code == 200 and published.json()["published_models"] == ["go-test"]
    assert client.get(ACCESS, headers=admin).json()["model_options"] == ["cogito-opencode-go/go-test"]
    grant = client.put(ACCESS, headers=admin, json={
        "enabled": True, "token_limit": 400, "models": ["cogito-opencode-go/go-test"],
    })
    assert grant.status_code == 200
    assert grants[0]["provider_configs"] == [{
        "provider": "cogito-opencode-go", "allowed_models": ["go-test"], "key_ids": ["managed-key"],
    }]
    rotated = client.post(CATALOG, headers=admin, json={"revision": 2, "api_key": KEY + "-rotated"})
    assert not rotated.json()["credential_pending"]
    assert client.put(MODELS, headers=admin, json={"revision": 2, "models": ["go-test"]}).status_code == 409
    assert client.put(MODELS, headers=admin, json={"revision": 3, "models": ["go-test"]}).status_code == 200


def test_registry_never_sends_a_key_to_an_unconfigured_gateway(registry_client, monkeypatch):
    client, _ = registry_client
    admin = headers("admin")
    monkeypatch.setattr(config.settings, "settings_encryption_key", "")
    assert client.post(CATALOG, headers=admin, json={"revision": 0, "api_key": KEY}).status_code == 422
    monkeypatch.setattr(config.settings.vibe, "encrypted_provider_keys", False)
    assert client.put(MODELS, headers=admin, json={"revision": 0, "models": ["go-test"]}).status_code == 503


def test_catalog_accepts_chat_models_and_does_not_follow_redirects(monkeypatch):
    def transport(request):
        assert str(request.url) == model_registry.OPENCODE_GO_CATALOG
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        return httpx.Response(200, json={"data": [
            {"id": "coding", "name": "Coding model", "type": "chat", "limit": {"context": 65536}},
            {"id": "embedding", "type": "embedding"},
            {"id": "*", "type": "chat"},
        ]})

    original = httpx.Client

    def open_client(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return original(transport=httpx.MockTransport(transport), **kwargs)

    monkeypatch.setattr(model_registry.httpx, "Client", open_client)
    assert [item.model_dump() for item in model_registry.fetch_opencode_models(KEY)] == [
        {"id": "coding", "name": "Coding model", "context": 65536, "tools": None},
    ]


def test_registry_never_sends_the_key_to_a_conflicting_provider():
    def transport(request):
        assert request.method == "GET" and KEY.encode() not in request.content
        return httpx.Response(200, json={
            "network_config": {"base_url": "https://unrelated.example"},
            "custom_provider_config": {"base_provider_type": "openai"},
        })

    with httpx.Client(base_url="http://bifrost.test", transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(model_registry.RegistryError, match="другой конфигурацией"):
            model_registry.apply_opencode_provider(client, "test", KEY, ["coding"])


def test_named_connection_and_role_assignments_use_current_encrypted_credential(registry_client, monkeypatch):
    from ego_server import ai_config, service_settings

    client, _ = registry_client
    admin = headers("admin")
    connections = "/admin/model-registry/connections"
    created = client.post(connections, headers=admin, json={"name": "Курс Python"})
    assert created.status_code == 200
    provider = created.json()["connection"]["provider"]
    base = f"{connections}/{provider}"
    loaded = client.post(CATALOG, headers=admin, json={
        "revision": 1, "provider": provider, "api_key": KEY,
    })
    assert loaded.status_code == 200
    assert KEY not in loaded.text
    updated = client.put(base + "/model", headers=admin, json={
        "revision": 2, "model": "go-test", "name": "Основная", "enabled": True,
        "input_price": "1.5", "output_price": "6",
    })
    assert updated.status_code == 200
    assert updated.json()["catalog"][0]["name"] == "Основная"
    monkeypatch.setattr(model_registry, "test_inference", lambda *_: {"input_tokens": 10, "output_tokens": 5})
    checked = client.post(base + "/test", headers=admin, json={"revision": 3, "model": "go-test"})
    assert checked.json()["test_usage"]["cost_usd"] == "0.000045"

    for revision, purpose in enumerate(("main", "guard", "admin"), 3):
        bound = client.put(base + "/assignment", headers=admin, json={
            "revision": revision, "purpose": purpose, "model": "go-test",
        })
        assert bound.status_code == 200, bound.text
        assert KEY not in bound.text

    assert client.post(base + "/revoke", headers=admin, json={"revision": 6}).status_code == 409
    assert client.post(CATALOG, headers=admin, json={
        "revision": 6, "provider": provider, "api_key": KEY + "-new",
    }).status_code == 200
    db = get_connection()
    try:
        assistant = service_settings.load_settings(db)
        assert assistant.ai_model == "go-test" and assistant.ai_base_url == model_registry.OPENCODE_GO_BASE + "/v1"
        assert service_settings.provider_key(db, assistant) == KEY + "-new"
        tutor = ai_config.get_settings(db)
        assert tutor.main.api_key.get_secret_value() == tutor.guard.api_key.get_secret_value() == KEY + "-new"
        assert tutor.main.output_usd_per_million == 6 and tutor.guard.input_usd_per_million == 1.5
        assert KEY not in json.dumps(ai_config.public_settings(db))
        assert KEY not in json.dumps([dict(item) for item in db.execute("SELECT * FROM admin_events")])
    finally:
        db.close()
    for revision, purpose in enumerate(("main", "guard", "admin"), 7):
        assert client.put(base + "/assignment", headers=admin, json={
            "revision": revision, "purpose": purpose, "model": None,
            "expected_provider": provider, "expected_model": "go-test",
        }).status_code == 200
    paused = client.put(base, headers=admin, json={"revision": 10, "name": "Python", "active": False})
    assert not paused.json()["connection"]["active"]
    assert client.post(base + "/revoke", headers=admin, json={"revision": 11}).json()["credential_saved"] is False


def test_named_connection_publishes_to_distinct_provider_and_can_unpublish_all(registry_client):
    client, _ = registry_client
    admin = headers("admin")
    connections = "/admin/model-registry/connections"
    response = client.post(connections, headers=admin, json={"name": "Пилот"})
    provider = response.json()["connection"]["provider"]
    assert client.post(CATALOG, headers=admin, json={
        "revision": 1, "api_key": KEY, "provider": provider,
    }).status_code == 200
    assigned = client.put(MODELS, headers=admin, json={
        "revision": 2, "provider": provider, "models": ["go-test"],
    })
    assert assigned.status_code == 200, assigned.text
    assert client.get(ACCESS, headers=admin).json()["model_options"] == [f"{provider}/go-test"]
    cleared = client.put(MODELS, headers=admin, json={
        "revision": 3, "provider": provider, "models": [],
    })
    assert cleared.status_code == 200 and not cleared.json()["published_models"]
    assert not client.get(ACCESS, headers=admin).json()["model_options"]
    revoked = client.post(f"{connections}/{provider}/revoke", headers=admin, json={"revision": 4})
    assert revoked.status_code == 200 and not revoked.json()["credential_saved"]
