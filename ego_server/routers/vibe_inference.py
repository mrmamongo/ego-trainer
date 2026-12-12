"""Same-origin OpenAI-compatible inference for Cogito's Bifrost keys."""

import re

import anyio
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from ego_server import config


router = APIRouter(redirect_slashes=False)
_AUTHORIZATION = re.compile(r"(?i:Bearer) +(sk-bf-[A-Za-z0-9_-]+)")


def _open_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(90.0, connect=5.0),
        follow_redirects=False,
        trust_env=False,
    )


class _InferenceResponse(Response):
    def __init__(self, request: Request, url: str, key: str) -> None:
        super().__init__()
        self.request = request
        self.url = url
        self.key = key

    async def __call__(self, scope, receive, send) -> None:
        upload_finished = anyio.Event()

        async def upload():
            try:
                async for chunk in self.request.stream():
                    yield chunk
            finally:
                upload_finished.set()

        async with anyio.create_task_group() as group:
            async def forward():
                try:
                    body = upload() if self.request.method == "POST" else None
                    await self._forward(scope, receive, send, body)
                except (ClientDisconnect, OSError):
                    pass
                finally:
                    group.cancel_scope.cancel()

            group.start_soon(forward)
            if self.request.method == "POST":
                # The request body iterator owns ASGI receive until the upload is done.
                await upload_finished.wait()
            while (await receive())["type"] != "http.disconnect":
                pass
            group.cancel_scope.cancel()

    async def _forward(self, scope, receive, send, body) -> None:
        headers = {"Authorization": f"Bearer {self.key}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        client = _open_client()
        upstream = None
        try:
            try:
                upstream = await client.send(
                    client.build_request(self.request.method, self.url, headers=headers, content=body),
                    stream=True,
                )
            except httpx.HTTPError:
                await _gateway_error()(scope, receive, send)
                return
            if 300 <= upstream.status_code < 400:
                await _gateway_error()(scope, receive, send)
                return

            headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
            content_type = upstream.headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type == "text/event-stream":
                headers["X-Accel-Buffering"] = "no"
            elif content_type != "application/json":
                content_type = "text/plain"
            if retry_after := upstream.headers.get("retry-after"):
                headers["Retry-After"] = retry_after
            response = StreamingResponse(
                upstream.aiter_bytes(),
                status_code=upstream.status_code,
                media_type=content_type,
                headers=headers,
            )
            await response.stream_response(send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    if upstream is not None:
                        await upstream.aclose()
                finally:
                    await client.aclose()


def _gateway_error() -> JSONResponse:
    return JSONResponse(
        {"error": {"message": "Шлюз моделей временно недоступен."}},
        status_code=502,
        headers={"Cache-Control": "no-store"},
    )


def _proxy(request: Request, upstream_path: str) -> Response:
    pilot = config.settings.vibe
    if pilot is None or pilot.base_url is not None:
        raise HTTPException(404, "Шлюз моделей недоступен по этому адресу")
    if request.url.query:
        raise HTTPException(400, "Параметры запроса не поддерживаются")
    values = request.headers.getlist("authorization")
    match = _AUTHORIZATION.fullmatch(values[0]) if len(values) == 1 else None
    if match is None:
        raise HTTPException(401, "Нужен персональный ключ Bifrost", headers={"WWW-Authenticate": "Bearer"})
    return _InferenceResponse(request, str(pilot.admin_url).rstrip("/") + upstream_path, match[1])


@router.post("/chat/completions")
async def chat_completions(request: Request) -> Response:
    return _proxy(request, "/v1/chat/completions")


@router.get("/models")
async def list_models(request: Request) -> Response:
    return _proxy(request, "/v1/models")
