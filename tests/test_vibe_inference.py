import asyncio
import json
from types import SimpleNamespace

import anyio
import httpx
import pytest
from fastapi import FastAPI

from ego_server import config
from ego_server.routers import vibe_inference


_PREFIX = "/vibe/v1"
_AUTH = {"Authorization": "Bearer sk-bf-personal"}


@pytest.fixture
def inference(monkeypatch):
    pilot = SimpleNamespace(base_url=None, admin_url="http://private-bifrost:8080/")
    monkeypatch.setattr(config.settings, "vibe", pilot)
    app = FastAPI()
    app.include_router(vibe_inference.router, prefix=_PREFIX)
    return app, pilot


def _client_factory(monkeypatch, handler):
    opened = []

    def open_client():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        opened.append(client)
        return client

    monkeypatch.setattr(vibe_inference, "_open_client", open_client)
    return opened


def _request(app, method, path, **kwargs):
    async def perform():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://cogito.test"
        ) as client:
            return await client.request(method, _PREFIX + path, **kwargs)

    return asyncio.run(perform())


def test_same_origin_chat_forwards_only_the_personal_key_and_streams(inference, monkeypatch):
    app, _ = inference
    payload = {"model": "mock/code", "stream": True, "messages": [{"role": "user", "content": "Hi"}]}

    async def upstream(request):
        assert str(request.url) == "http://private-bifrost:8080/v1/chat/completions"
        assert request.method == "POST"
        assert request.headers["authorization"] == _AUTH["Authorization"]
        assert request.headers["content-type"] == "application/json"
        assert "cookie" not in request.headers
        assert "x-forwarded-host" not in request.headers
        assert "x-extra" not in request.headers
        assert json.loads(await request.aread()) == payload
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream", "Set-Cookie": "upstream=ignore"},
            content=b"data: first\n\ndata: [DONE]\n\n",
        )

    opened = _client_factory(monkeypatch, upstream)
    response = _request(
        app, "POST", "/chat/completions", json=payload,
        headers={**_AUTH, "Cookie": "session=test", "X-Forwarded-Host": "other.test", "X-Extra": "ignore"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    assert response.content == b"data: first\n\ndata: [DONE]\n\n"
    assert len(opened) == 1 and opened[0].is_closed


def test_models_preserves_rate_limit_and_does_not_follow_redirects(inference, monkeypatch):
    app, _ = inference
    replies = iter([
        httpx.Response(200, json={"data": [{"id": "mock/code"}]}),
        httpx.Response(429, json={"error": "limit"}, headers={"Retry-After": "7"}),
        httpx.Response(302, headers={"Location": "https://unexpected.test/redirect"}),
    ])

    async def upstream(request):
        assert request.method == "GET"
        assert str(request.url) == "http://private-bifrost:8080/v1/models"
        assert request.headers["authorization"] == _AUTH["Authorization"]
        return next(replies)

    opened = _client_factory(monkeypatch, upstream)
    assert _request(app, "GET", "/models", headers=_AUTH).json() == {"data": [{"id": "mock/code"}]}
    limited = _request(app, "GET", "/models", headers=_AUTH)
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "7"
    redirect = _request(app, "GET", "/models", headers=_AUTH)
    assert redirect.status_code == 502 and "location" not in redirect.headers
    assert "unexpected.test" not in redirect.text
    assert len(opened) == 3 and all(client.is_closed for client in opened)


def test_inference_does_not_forward_unknown_paths_queries_or_cogito_jwt(inference, monkeypatch):
    app, pilot = inference

    async def upstream(_request):
        pytest.fail("an invalid request must not reach Bifrost")

    opened = _client_factory(monkeypatch, upstream)
    assert _request(app, "POST", "/api/governance/virtual-keys", headers=_AUTH).status_code == 404
    assert _request(app, "GET", "/models?target=other", headers=_AUTH).status_code == 400
    assert _request(app, "GET", "/models", headers={"Authorization": "Bearer cogito.jwt"}).status_code == 401
    assert _request(app, "POST", "/models", headers=_AUTH).status_code == 405
    assert _request(app, "POST", "/chat/completions").status_code == 401
    pilot.base_url = "https://legacy-bifrost.test/v1"
    assert _request(app, "GET", "/models", headers=_AUTH).status_code == 404
    monkeypatch.setattr(config.settings, "vibe", None)
    assert _request(app, "GET", "/models", headers=_AUTH).status_code == 404
    assert opened == []


@pytest.mark.parametrize("wait_for_headers", [False, True])
def test_disconnect_releases_upstream_even_before_the_reply_finishes(inference, monkeypatch, wait_for_headers):
    app, _ = inference

    async def scenario():
        ready = anyio.Event()
        stream_closed = anyio.Event()

        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"data: partial\n\n"
                await anyio.sleep_forever()

            async def aclose(self):
                stream_closed.set()

        async def upstream(request):
            if wait_for_headers:
                ready.set()
                await anyio.sleep_forever()
            assert json.loads(await request.aread()) == {"stream": True}
            return httpx.Response(200, stream=Stream(), headers={"Content-Type": "text/event-stream"})

        opened = _client_factory(monkeypatch, upstream)
        received = False

        async def receive():
            nonlocal received
            if not received:
                received = True
                return {"type": "http.request", "body": b'{"stream":true}', "more_body": False}
            await ready.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                ready.set()

        path = _PREFIX + "/chat/completions"
        scope = {
            "type": "http", "asgi": {"spec_version": "2.4"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [(b"authorization", b"Bearer sk-bf-personal")],
        }
        with anyio.fail_after(2):
            await app(scope, receive, send)
        assert len(opened) == 1 and opened[0].is_closed
        assert stream_closed.is_set() is not wait_for_headers

    asyncio.run(scenario())
