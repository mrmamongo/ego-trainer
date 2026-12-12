import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ego_server import config
from ego_server.discovery import router


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(config.settings, "public_url", "")
    monkeypatch.setattr(config.settings, "vibe", None)
    monkeypatch.setattr(config.settings, "environment", "test")
    monkeypatch.setattr(config.settings, "db_path", tmp_path / "unused.db")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client
    assert not config.settings.db_path.exists()


def _pilot(base_url=None):
    return config.VibeSettings(
        instance="test",
        admin_url="http://private-bifrost:8080",
        admin_username="internal-admin",
        admin_password="internal-secret",
        base_url=base_url,
        providers={"mock": {"allowed_models": ["code"], "key_ids": ["private-provider-key"]}},
        student_limits={"private-student-id": 100},
    )


def _endpoints(prefix="", vibe=None):
    return {
        "version": 1,
        "api": prefix or "/",
        "student": prefix + "/student",
        "panel": prefix + "/panel",
        "ide": prefix + "/ide",
        "auth_providers": prefix + "/auth/providers",
        "extension_latest": prefix + "/extension/latest",
        "extension_download": prefix + "/extension/download",
        "vibe": vibe,
        "mcp_docs": prefix + "/mcp/docs",
    }


def test_discovery_is_public_relative_and_ignores_request_origin(client):
    response = client.get(
        "/.well-known/ego",
        headers={"Host": "caller.example", "Forwarded": "host=proxy.example;proto=https"},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == _endpoints()


def test_discovery_uses_the_configured_origin_and_same_origin_inference(client, monkeypatch):
    monkeypatch.setattr(config.settings, "public_url", "https://cogito.example:443/")
    monkeypatch.setattr(config.settings, "vibe", _pilot())
    response = client.get("/.well-known/ego", headers={"X-Forwarded-Host": "ignored.example"})
    assert response.status_code == 200
    assert response.json() == _endpoints("https://cogito.example", "https://cogito.example/vibe/v1")


@pytest.mark.parametrize(
    ("public_url", "gateway", "advertised"),
    [
        ("", None, "/vibe/v1"),
        ("", "https://gateway.example/v1", None),
        ("https://cogito.example", "https://cogito.example:443/models/v1/", "https://cogito.example/models/v1"),
        ("https://cogito.example", "https://cogito.example:8443/models/v1", None),
        ("https://cogito.example", "https://gateway.example/v1", None),
    ],
)
def test_discovery_only_advertises_same_origin_vibe(client, monkeypatch, public_url, gateway, advertised):
    monkeypatch.setattr(config.settings, "public_url", public_url)
    monkeypatch.setattr(config.settings, "vibe", _pilot(gateway))
    response = client.get("/.well-known/ego")
    assert response.status_code == 200
    assert response.json() == _endpoints(public_url, advertised)


@pytest.mark.parametrize(
    "invalid_origin",
    ["https://username@cogito.example", "https://cogito.example/not-an-origin", "https://cogito.example:abc"],
)
def test_discovery_rejects_an_invalid_configured_origin(client, monkeypatch, invalid_origin):
    monkeypatch.setattr(config.settings, "public_url", invalid_origin)
    response = client.get("/.well-known/ego")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert invalid_origin not in response.text
