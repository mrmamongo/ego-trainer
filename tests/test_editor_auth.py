import importlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from ego_server import auth, config, db, forgejo
from tests.conftest import create_test_user

EDITOR = "/auth/editor"
ORIGIN = "https://cogito.example"
CALLBACK = "vscode-insiders://ego-trainer.ego-trainer/auth/forgejo/callback?windowId=7"


@pytest.fixture
def client(tmp_path, monkeypatch):
    settings = config.Settings(
        _env_file=None,
        db_path=tmp_path / "editor.db",
        environment="test",
        allowed_hosts=["cogito.example"],
        forgejo_enabled=False,
        jwt_secret="test-editor-login-key-at-least-32-bytes",
    )
    for module in (config, db, auth):
        monkeypatch.setattr(module, "settings", settings)
    from ego_server import main

    importlib.reload(main)
    with TestClient(main.app, base_url=ORIGIN) as transport:
        yield transport


def begin(client, callback=CALLBACK):
    verifier = secrets.token_urlsafe(32)
    response = client.post(
        f"{EDITOR}/start",
        json={"code_challenge": forgejo.challenge(verifier), "callback_uri": callback},
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    return verifier, response.json()


def open_in_browser(client, flow):
    opened = client.get(flow["authorization_url"], follow_redirects=False)
    assert opened.status_code == 302
    assert opened.headers["location"] == f"/student?editor_login={flow['state']}"
    cookie = opened.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "Path=/auth/editor/complete" in cookie
    assert "SameSite=lax" in cookie
    assert opened.headers["cache-control"] == "no-store"
    return opened


def test_editor_login_uses_browser_identity_and_exchanges_once(client, monkeypatch):
    monkeypatch.setattr(config.settings, "public_url", "https://COGITO.EXAMPLE:443/")
    browser_token, user_id = create_test_user(client, "alice", "test-password", "student")
    verifier, flow = begin(client)
    state = flow["state"]
    assert flow["authorization_url"] == f"{ORIGIN}{EDITOR}/authorize?state={state}"
    assert flow["expires_in"] == forgejo.FLOW_SECONDS
    assert verifier not in flow["authorization_url"]

    exchange = {"state": state, "code_verifier": verifier}
    assert client.post(f"{EDITOR}/exchange", json=exchange).status_code == 202
    open_in_browser(client, flow)
    assert client.get(flow["authorization_url"], follow_redirects=False).status_code == 400
    assert client.post(f"{EDITOR}/complete", json={"state": state}).status_code == 401

    headers = {"Authorization": f"Bearer {browser_token}", "Origin": ORIGIN}
    other = TestClient(client.app, base_url=ORIGIN)
    assert (
        other.post(f"{EDITOR}/complete", json={"state": state}, headers=headers).status_code == 400
    )
    assert (
        client.post(
            f"{EDITOR}/complete",
            json={"state": state},
            headers={**headers, "Origin": "https://other.example"},
        ).status_code
        == 403
    )
    completed = client.post(f"{EDITOR}/complete", json={"state": state}, headers=headers)
    assert completed.status_code == 200, completed.text
    assert completed.headers["cache-control"] == "no-store"
    assert completed.headers["referrer-policy"] == "no-referrer"
    callback = urlsplit(completed.json()["callback_url"])
    assert callback.scheme == "vscode-insiders"
    assert callback.netloc == "ego-trainer.ego-trainer"
    assert callback.path == "/auth/forgejo/callback"
    assert browser_token not in completed.text
    query = parse_qs(callback.query)
    assert set(query) == {"windowId", "state", "ticket"}
    assert query["windowId"] == ["7"]
    assert query["state"] == [state]
    ticket = query["ticket"][0]

    assert (
        client.post(f"{EDITOR}/complete", json={"state": state}, headers=headers).status_code == 400
    )
    assert client.post(f"{EDITOR}/exchange", json=exchange).status_code == 401
    assert (
        client.post(
            f"{EDITOR}/exchange",
            json={**exchange, "ticket": "x" * 43},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"{EDITOR}/exchange",
            json={**exchange, "ticket": ticket, "code_verifier": "x" * 43},
        ).status_code
        == 401
    )

    exchanged = client.post(f"{EDITOR}/exchange", json={**exchange, "ticket": ticket})
    assert exchanged.status_code == 200
    identity = exchanged.json()
    assert (identity["user_id"], identity["username"], identity["role"]) == (
        user_id,
        "alice",
        "student",
    )
    assert auth.decode_token(identity["access_token"])["sub"] == user_id
    assert client.post(f"{EDITOR}/exchange", json={**exchange, "ticket": ticket}).status_code == 400


def test_editor_login_accepts_root_relative_start_when_public_origin_is_unset(client):
    verifier, flow = begin(client)
    assert flow["authorization_url"] == f"{EDITOR}/authorize?state={flow['state']}"
    open_in_browser(client, flow)
    assert (
        client.post(
            f"{EDITOR}/exchange",
            json={"state": flow["state"], "code_verifier": verifier},
        ).status_code
        == 202
    )


@pytest.mark.parametrize(
    "callback",
    [
        "https://other.example/callback",
        "vscode://other.extension/auth/forgejo/callback",
        "vscode://ego-trainer.ego-trainer/auth/forgejo/callback?windowId=1&redirect=https://other.example",
    ],
)
def test_start_rejects_untrusted_editor_callback(client, callback):
    response = client.post(
        f"{EDITOR}/start",
        json={"code_challenge": "x" * 43, "callback_uri": callback},
    )
    assert response.status_code == 422


def test_start_rejects_unsafe_configured_origin(client, monkeypatch):
    monkeypatch.setattr(config.settings, "public_url", "https://cogito.example/unexpected-path")
    response = client.post(
        f"{EDITOR}/start",
        json={"code_challenge": "x" * 43, "callback_uri": CALLBACK},
    )
    assert response.status_code == 503
    assert "unexpected-path" not in response.text


def test_expired_editor_login_cannot_be_opened_or_exchanged(client):
    verifier, flow = begin(client)
    with db.get_connection() as conn:
        conn.execute("UPDATE editor_login_flows SET expires_at=0")
    assert client.get(flow["authorization_url"], follow_redirects=False).status_code == 400
    assert (
        client.post(
            f"{EDITOR}/exchange",
            json={"state": flow["state"], "code_verifier": verifier},
        ).status_code
        == 400
    )
