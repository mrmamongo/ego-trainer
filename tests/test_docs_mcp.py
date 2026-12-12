import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ego_server import config, docs_mcp
from ego_server.docs_mcp import DOCS_MCP_PATH, router

PROTOCOL = "2025-11-25"
HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config.settings, "public_url", "")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, base_url="https://cogito.example") as client:
        yield client


def rpc(client, method, params=None, *, request_id=1, headers=HEADERS):
    message = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        message["id"] = request_id
    if params is not None:
        message["params"] = params
    return client.post(DOCS_MCP_PATH, json=message, headers=headers)


def test_public_docs_mcp_lifecycle_and_search(client):
    started = rpc(
        client,
        "initialize",
        {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert started.status_code == 200
    assert started.headers["content-type"].startswith("application/json")
    assert started.headers["cache-control"] == "no-store"
    assert "mcp-session-id" not in started.headers
    assert "set-cookie" not in started.headers
    result = started.json()["result"]
    assert result["protocolVersion"] == PROTOCOL
    assert set(result["capabilities"]) == {"tools"}
    initialized = rpc(client, "notifications/initialized", request_id=None)
    assert initialized.status_code == 202
    assert not initialized.content
    listed = rpc(client, "tools/list", request_id="catalog").json()
    assert listed["id"] == "catalog"
    tools = listed["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["search_docs"]
    assert tools[0]["annotations"]["readOnlyHint"] is True

    found = rpc(
        client,
        "tools/call",
        {"name": "search_docs", "arguments": {"query": "diff правки", "limit": 1}},
    )
    assert found.status_code == 200
    payload = found.json()["result"]
    results = payload["structuredContent"]["results"]
    assert len(results) == 1
    assert results[0]["source"] == "/student?view=vibe"
    assert "подтверждение правок" in results[0]["title"]
    assert json.loads(payload["content"][0]["text"]) == payload["structuredContent"]


def test_docs_endpoint_rejects_other_tools_and_validates_search(client):
    wrong = rpc(client, "tools/call", {"name": "get_task", "arguments": {"query": "solutions"}})
    assert wrong.json()["error"]["code"] == -32602
    for arguments in [
        {"query": "  "},
        {"query": "login", "limit": 6},
        {"query": "x" * 201},
        {"query": "login", "limit": True},
    ]:
        response = rpc(client, "tools/call", {"name": "search_docs", "arguments": arguments})
        assert response.json()["result"]["isError"] is True
    empty = rpc(client, "tools/call", {"name": "search_docs", "arguments": {"query": "zzzzzzz"}})
    assert empty.json()["result"]["structuredContent"] == {"results": []}
    assert rpc(client, "resources/list").json()["error"]["code"] == -32601


def test_docs_origin_and_transport_rules(client, monkeypatch):
    assert (
        client.get(DOCS_MCP_PATH, headers={"Origin": "https://cogito.example"}).status_code == 405
    )
    assert (
        client.get(DOCS_MCP_PATH, headers={"Origin": "https://foreign.example"}).status_code == 403
    )
    monkeypatch.setattr(config.settings, "public_url", "https://COGITO.EXAMPLE:443/")
    assert (
        rpc(
            client, "tools/list", headers={**HEADERS, "Origin": "https://cogito.example"}
        ).status_code
        == 200
    )
    assert rpc(client, "tools/list", headers={**HEADERS, "Origin": "null"}).status_code == 403
    assert (
        rpc(
            client, "tools/list", headers={**HEADERS, "MCP-Protocol-Version": "2027-01-01"}
        ).status_code
        == 400
    )
    assert client.post(DOCS_MCP_PATH, content="x").status_code == 415
    assert (
        client.post(
            DOCS_MCP_PATH, content="[", headers={"Content-Type": "application/json"}
        ).json()["error"]["code"]
        == -32700
    )
    assert (
        client.post(
            DOCS_MCP_PATH,
            content="x" * (16 * 1024 + 1),
            headers={"Content-Type": "application/json"},
        ).status_code
        == 413
    )


def test_docs_rate_limit_is_bounded(client, monkeypatch):
    monkeypatch.setattr(docs_mcp, "_SEARCHES_PER_MINUTE", 1)
    call = {"name": "search_docs", "arguments": {"query": "diff"}}
    assert rpc(client, "tools/call", call).status_code == 200
    capped = rpc(client, "tools/call", call)
    assert capped.status_code == 429
    assert capped.headers["retry-after"] == "60"
