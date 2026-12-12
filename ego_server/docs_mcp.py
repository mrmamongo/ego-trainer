"""Curated, public Cogito help over the stateless MCP Streamable HTTP transport."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import dataclass

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from ego_server import __version__, config
from ego_server.forgejo import _base_url

DOCS_MCP_PATH = "/mcp/docs"
DOCS_SEARCH_TOOL = "search_docs"
_PROTOCOL = "2025-11-25"
_VERSIONS = {_PROTOCOL, "2025-06-18", "2025-03-26"}
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_MAX_REQUEST_BYTES = 16 * 1024
_SEARCHES_PER_MINUTE = 300

router = APIRouter()


@dataclass(frozen=True)
class _Document:
    title: str
    source: str
    text: str
    keywords: str


# Each entry is student-facing guidance. Search never reads the task catalog,
# a checkout, a learner's files, or database records.
_DOCUMENTS = (
    _Document(
        "Подключение Cogito в VS Code",
        "/student",
        "Установи расширение Cogito, укажи адрес сервера командой «Cogito: Указать адрес сервера» "
        "и запусти «Cogito: Войти». Подтверди вход в браузере, затем вернись в редактор. "
        "Используй существующую учётную запись, если регистрация на сервере закрыта.",
        "вход авторизация логин пароль Forgejo адрес сервер установить extension vscode vsix login setup",
    ),
    _Document(
        "Задачи, уроки и подсказки",
        "/student",
        "Открой кабинет ученика или дерево Cogito в VS Code. Выбери проект, папку и задачу. "
        "Прочитай условие и связанный урок. Если застрял, открой подсказки задачи. "
        "Проверка решения и объяснение своей работы учитываются отдельно.",
        "курс каталог урок уроки теория подсказка подсказки обучение lesson exercise tasks hints",
    ),
    _Document(
        "Проверка решения и прогресс",
        "/student",
        "Открой файл задачи и отправь решение на проверку из панели Cogito. "
        "Сравни фактический и ожидаемый результат первого упавшего примера, исправь причину и проверь снова. "
        "Кабинет ученика показывает результаты твоих проверок и прогресс по задачам.",
        "проверить проверка тест тесты запустить check grader failing test progress результат ошибка",
    ),
    _Document(
        "Рабочая папка и вайбкодинг",
        "/student?view=vibe",
        "Открой доверенную локальную папку в VS Code. Команда «Cogito: Вайбкодинг» открывает панель с Pi. "
        "После входа выбери доступную модель и опиши задачу. Если доступ к пилоту закрыт, обратись к наставнику.",
        "vibe вайбкодинг помощник pi чат workspace рабочая папка модель models agent",
    ),
    _Document(
        "План, подтверждение правок и сравнение",
        "/student?view=vibe",
        "В режиме «План» Pi может изучать проект и предлагать шаги. В режиме «Правки» Pi показывает "
        "предложенное изменение. Открой Diff, сравни версии и выбери «Применить» или «Отклонить». "
        "Авторазрешение чтения настраивается в панели. Перечень применённых правок открывается из сводки задачи.",
        "diff правки применить отклонить авторазрешение чтение approve reject edit plan apply review permissions",
    ),
    _Document(
        "Квота на модели",
        "/student?view=vibe",
        "Текущий расход и лимит токенов видны в панели вайбкодинга и кабинете ученика. "
        "Квота общая для доступных моделей. Если запросы остановились по лимиту, проверь остаток и окно квоты.",
        "токены квота расход лимит модель gateway token quota rate limit usage",
    ),
)

_TOOL = {
    "name": DOCS_SEARCH_TOOL,
    "description": "Find excerpts from curated Cogito student help and return each source link.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
            "limit": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False},
}


def _words(value: str) -> list[str]:
    return re.findall(r"[^\W_]+", value.casefold().replace("ё", "е"))


def _search(query: str, limit: int) -> list[dict[str, str]]:
    terms = list(dict.fromkeys(word for word in _words(query) if len(word) >= 3 and word != "как"))[
        :16
    ]
    ranked = []
    for index, document in enumerate(_DOCUMENTS):
        title = set(_words(document.title))
        words = title | set(_words(document.text + " " + document.keywords))
        score = sum(3 if term in title else 2 if term in words else 0 for term in terms)
        if score:
            ranked.append((-score, index, document))
    return [
        {"title": document.title, "source": document.source, "snippet": document.text}
        for _, _, document in sorted(ranked)[:limit]
    ]


def _error(code: int, message: str, request_id=None, *, status: int = 200) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}},
        status_code=status,
        headers=_HEADERS,
    )


def _allow_search(request: Request) -> bool:
    calls = getattr(request.app.state, "docs_search_calls", None)
    if calls is None:
        calls = request.app.state.docs_search_calls = deque()
    now = time.monotonic()
    while calls and calls[0] <= now - 60:
        calls.popleft()
    if len(calls) >= _SEARCHES_PER_MINUTE:
        return False
    calls.append(now)
    return True


def _valid_origin(request: Request) -> bool:
    origins = request.headers.getlist("origin")
    if not origins:
        return True
    try:
        expected = (
            str(httpx.URL(_base_url(config.settings.public_url))).rstrip("/")
            if config.settings.public_url
            else str(request.base_url).rstrip("/")
        )
        return origins == [expected]
    except (ValueError, httpx.InvalidURL):
        return False


async def _bounded_json(request: Request):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > _MAX_REQUEST_BYTES:
            return _error(-32600, "Request too large", status=413)
        raw.extend(chunk)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _error(-32700, "Invalid JSON", status=400)


def _tool_result(arguments: dict) -> dict:
    query = arguments.get("query")
    limit = arguments.get("limit", 3)
    if (
        set(arguments) - {"query", "limit"}
        or not isinstance(query, str)
        or not query.strip()
        or len(query) > 200
        or type(limit) is not int
        or not 1 <= limit <= 5
    ):
        return {
            "content": [
                {"type": "text", "text": "Provide a query of 1–200 characters and a limit of 1–5."}
            ],
            "isError": True,
        }
    structured = {"results": _search(query, limit)}
    return {
        "content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False)}],
        "structuredContent": structured,
    }


@router.api_route(DOCS_MCP_PATH, methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def docs_mcp(request: Request) -> Response:
    if not _valid_origin(request):
        return _error(-32600, "Invalid origin", status=403)
    if request.method != "POST":
        return Response(status_code=405, headers={**_HEADERS, "Allow": "POST"})
    if request.headers.get("mcp-protocol-version", "2025-03-26") not in _VERSIONS:
        return _error(-32600, "Unsupported MCP protocol version", status=400)
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        return _error(-32600, "Expected application/json", status=415)

    message = await _bounded_json(request)
    if isinstance(message, Response):
        return message
    if (
        not isinstance(message, dict)
        or message.get("jsonrpc") != "2.0"
        or not isinstance(message.get("method"), str)
    ):
        return _error(-32600, "Invalid JSON-RPC request", status=400)
    method = message["method"]
    request_id = message.get("id")
    if "id" not in message and method.startswith("notifications/"):
        return Response(status_code=202, headers=_HEADERS)
    if type(request_id) not in {int, str}:
        return _error(-32600, "Invalid JSON-RPC request id", status=400)
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(-32602, "Invalid params", request_id)

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        if (
            not isinstance(requested_version, str)
            or not isinstance(params.get("capabilities"), dict)
            or not isinstance(params.get("clientInfo"), dict)
        ):
            return _error(-32602, "Invalid initialization params", request_id)
        result = {
            "protocolVersion": requested_version if requested_version in _VERSIONS else _PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "cogito-docs", "version": __version__},
        }
    elif method == "tools/list":
        result = {"tools": [_TOOL]}
    elif method == "tools/call":
        arguments = params.get("arguments")
        if params.get("name") != DOCS_SEARCH_TOOL or not isinstance(arguments, dict):
            return _error(-32602, "Unknown documentation tool or invalid arguments", request_id)
        if not _allow_search(request):
            response = _error(-32000, "Too many documentation requests", request_id, status=429)
            response.headers["Retry-After"] = "60"
            return response
        result = _tool_result(arguments)
    elif method == "ping":
        result = {}
    else:
        return _error(-32601, "Method not found", request_id)
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result}, headers=_HEADERS)
