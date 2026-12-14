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
        if path == "/api/providers/cogito-opencode-go" and method == "GET":
            return httpx.Response(200, json=provider) if provider else httpx.Response(404)
        if path == "/api/providers" and method == "POST":
            assert body["network_config"]["base_url"] == model_registry.OPENCODE_GO_BASE
            assert body["custom_provider_config"]["base_provider_type"] == "openai"
            assert "keys" not in body
            provider = body
            return httpx.Response(200, json=body)
        if path == "/api/providers/cogito-opencode-go/keys":
            if method == "GET":
                return httpx.Response(200, json={"keys": [key] if key else []})
            assert method == "POST" and body["value"] == KEY
            key = {"id": "managed-key", "name": body["name"]}
            return httpx.Response(201, json={"key": key})
        if path == "/api/providers/cogito-opencode-go/keys/managed-key" and method == "PUT":
            assert body["value"] == KEY + "-rotated"
            return httpx.Response(200, json={"key": key})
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
    assert rotated.json()["credential_pending"]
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
        {"id": "coding", "name": "Coding model", "context": 65536},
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
