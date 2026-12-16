"""Collaborative editing backend (ADR-0017, P1 MVP): Yjs rooms over WebSocket.

- Transport: ``ypy-websocket`` mounted as a raw ASGI sub-app at
  ``/collab/ws/{room}`` inside the main uvicorn process — no extra Node
  service, no extra container (ADR-0017 D17.1/D17.4).
- Rooms: ``scenario:taskId:fileKey`` with a per-scenario ACL (D17.3):
  ``studio`` → mentor/admin, ``defense`` and ``pair`` → any authenticated
  user (P1).
- Persistence: rooms live in process memory; the Y-state is snapshotted into
  the ``collab_snapshots`` SQLite table whenever a room is dropped (last
  client left, idle sweep, server shutdown), and a fresh room is hydrated
  from that snapshot (D17.5).
- Коммит в канонический контент по-прежнему идёт через Task Studio;
  коллаб-документ — черновик (D17.2).
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import logging
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import NamedTuple
from urllib.parse import parse_qs

import jwt
import y_py as Y
from anyio import CancelScope
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel
from starlette.responses import PlainTextResponse
from starlette.types import Receive, Scope, Send
from ypy_websocket import WebsocketServer, YRoom
from ypy_websocket.asgi_server import ASGIWebsocket

from ego_server import accounts, config, db
from ego_server.admin_audit import audit
from ego_server.catalog_visibility import ACTIVE_TASK_FILTER
from ego_server.learning import require_task_access
from ego_server.auth import decode_token
from ego_server.deps import CurrentUser, require_role

log = logging.getLogger(__name__)

# === Грамматика имени комнаты и ACL (ADR-0017 D17.3) ===

_SCENARIOS = ("studio", "defense", "pair", "share")
_STUDIO_FILE_KEYS = ("markdown", "solution_py", "tests_py")
_FREE_FILE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TASK_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_SHARE_ROOM_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")

# Минимальный «пустой» update от y_py (см. ypy-websocket/yutils.py, y-py #98).
_EMPTY_UPDATE = b"\x00\x00"


class RoomSpec(NamedTuple):
    """Разобранное имя комнаты ``scenario:taskId:fileKey``."""

    scenario: str
    task_id: str
    file_key: str


def parse_room(name: str) -> RoomSpec:
    """Разобрать и провалидировать имя комнаты; ValueError если оно кривое.

    Грамматика: ``scenario:taskId:fileKey``, где scenario —
    studio|defense|pair|share. Для studio/defense/pair taskId — это id задачи
    (``[A-Za-z0-9._-]{1,64}``, существование в БД проверяется отдельно в
    ``_require_task``); для share «taskId»-слот занимает непрозрачный id
    share-комнаты (``[A-Za-z0-9_-]{16,64}``, существование/active — в
    ``_check_room``). fileKey — markdown|solution_py|tests_py для studio
    и ``[A-Za-z0-9_-]{1,64}`` для остальных сценариев.
    """
    parts = name.split(":")
    if len(parts) != 3:
        raise ValueError(f"Malformed room name: {name!r}")
    scenario, task_id, file_key = parts
    if scenario not in _SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario!r}")
    if scenario == "share":
        if not _SHARE_ROOM_ID_RE.fullmatch(task_id):
            raise ValueError(f"Malformed share room id: {task_id!r}")
    elif not _TASK_ID_RE.fullmatch(task_id):
        raise ValueError(f"Malformed task id in room: {task_id!r}")
    if scenario == "studio":
        if file_key not in _STUDIO_FILE_KEYS:
            raise ValueError(f"Bad studio file key: {file_key!r}")
    elif not _FREE_FILE_KEY_RE.fullmatch(file_key):
        raise ValueError(f"Bad file key: {file_key!r}")
    return RoomSpec(scenario=scenario, task_id=task_id, file_key=file_key)


def room_allowed(user: dict, spec: RoomSpec) -> bool:
    """Gate the scenario before checking the course and any invitation."""
    role = user.get("role", "")
    if spec.scenario == "studio":
        return role in ("mentor", "admin")
    # defense / pair / share: любой аутентифицированный пользователь,
    # у share — при наличии валидной активной комнаты (проверяется отдельно).
    return True


# === Auth для ws-хендшейка ===


def _require_task(conn: sqlite3.Connection, user: dict, task_id: str) -> None:
    if not conn.execute(
        f"SELECT 1 FROM tasks WHERE id=? AND {ACTIVE_TASK_FILTER}", (task_id,)
    ).fetchone():
        raise HTTPException(404, "Задача недоступна")
    require_task_access(conn, user, task_id)


def _check_room(
    conn: sqlite3.Connection, user: dict, spec: RoomSpec, *, reset: bool = False,
) -> sqlite3.Row | None:
    """Apply the same account, course and link rules to REST and live editors."""
    if not room_allowed(user, spec):
        raise HTTPException(403, "Нет доступа к этой комнате")
    share = None
    task_id = spec.task_id
    if spec.scenario == "share":
        share = conn.execute(
            "SELECT r.id, r.task_id, r.title, r.created_by, r.active FROM collab_share_rooms r "
            "LEFT JOIN collab_expiry e ON r.id=e.room_id "
            "WHERE r.id=? AND r.active=1 AND (e.expires_at IS NULL OR e.expires_at>?)",
            (spec.task_id, _now_iso()),
        ).fetchone()
        if share is None:
            raise HTTPException(404, "Комната закрыта")
        if reset and user["role"] != "admin" and user["sub"] != share["created_by"]:
            raise HTTPException(403, "Требуются права владельца комнаты")
        task_id = share["task_id"]
    _require_task(conn, user, task_id)
    return share


def _validate_connection(conn: sqlite3.Connection, claims: dict, spec: RoomSpec) -> None:
    if claims.get("exp", 0) <= time.time():
        raise HTTPException(401, "Сеанс завершён")
    _check_room(conn, accounts.authenticated_user(conn, claims), spec)


def _check_connections(sessions: list[tuple[dict, RoomSpec]]) -> list[tuple[int, str] | None]:
    """One read connection per batch. Only claims and room names cross threads."""
    results = []
    try:
        with contextlib.closing(db.get_connection()) as conn:
            for claims, spec in sessions:
                try:
                    _validate_connection(conn, claims, spec)
                except HTTPException as error:
                    results.append((4000 + error.status_code, str(error.detail)))
                else:
                    results.append(None)
    except sqlite3.Error:
        log.exception("collab: не удалось проверить права участников")
        return [(4410, "Не удалось проверить доступ")] * len(sessions)
    return results


class _CollabConnection(ASGIWebsocket):
    """Stop idle readers as well as future messages, preserving YRoom's cleanup path."""

    def __init__(self, receive: Receive, send: Send, path: str, claims: dict, spec: RoomSpec):
        super().__init__(receive, send, path)
        self.claims = claims
        self.spec = spec
        self.denied: tuple[int, str] | None = None
        self._reading: CancelScope | None = None
        self.finished = asyncio.Event()

    def disconnect(self, code: int, reason: str) -> None:
        if self.denied is None:
            self.denied = code, reason
            if self._reading:
                self._reading.cancel()

    async def recv(self) -> bytes:
        if self.denied is None:
            with CancelScope() as reader:
                self._reading = reader
                try:
                    frame = await super().recv()
                    if self.denied is None:
                        return frame
                finally:
                    self._reading = None
        # The Yjs iterator removes this participant and snapshots the last departure.
        raise StopAsyncIteration

    async def send(self, message: bytes) -> None:
        if self.denied is None:
            await super().send(message)


def _token_from_scope(scope: dict) -> str | None:
    """JWT из query-параметра ``token``."""
    query = scope.get("query_string") or b""
    params = parse_qs(query.decode("utf-8", "replace"))
    values = params.get("token")
    return values[0] if values else None


def _room_from_scope(scope: dict) -> str | None:
    """Голое имя комнаты из path смонтированного scope.

    Внутри mount starlette оставляет в ``scope['path']`` ПОЛНЫЙ путь, а префикс
    кладёт в ``scope['root_path']``; поддерживаем обе формы —
    ``/collab/ws/<room>`` и ``/<room>``.
    """
    path = scope.get("path") or ""
    root = scope.get("root_path") or ""
    if root and path.startswith(root):
        path = path[len(root) :]
    if path.startswith("/collab/ws"):
        path = path[len("/collab/ws") :]
    path = path.strip("/")
    return path or None


# === Снапшоты (SQLite, ADR-0017 D17.5) ===


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _save_snapshot(room_name: str, ydoc: Y.YDoc) -> None:
    with contextlib.closing(db.get_connection()) as conn, conn:
        _write_snapshot(conn, room_name, ydoc)


def _write_snapshot(conn: sqlite3.Connection, room_name: str, ydoc: Y.YDoc) -> None:
    """Store the previous version and current Y state in the caller's transaction."""
    ystate = bytes(Y.encode_state_as_update(ydoc))
    text = str(ydoc.get_text("content"))
    conn.execute(
        """INSERT INTO collab_history(room,text,saved_at)
           SELECT room,text,updated_at FROM collab_snapshots WHERE room=? AND text<>?""",
        (room_name, text),
    )
    conn.execute(
        """DELETE FROM collab_history WHERE room=? AND id NOT IN
           (SELECT id FROM collab_history WHERE room=? ORDER BY id DESC LIMIT 25)""",
        (room_name, room_name),
    )
    conn.execute(
        """
        INSERT INTO collab_snapshots (room, ystate, text, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(room) DO UPDATE SET
          ystate=excluded.ystate,
          text=excluded.text,
          updated_at=excluded.updated_at
        """,
        (room_name, ystate, text, _now_iso()),
    )


def _load_snapshot(room_name: str) -> tuple[bytes, str, str] | None:
    """``(ystate, text, updated_at)`` для комнаты, либо None."""
    conn = db.get_connection()
    try:
        row = conn.execute(
            "SELECT ystate, text, updated_at FROM collab_snapshots WHERE room=?",
            (room_name,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return bytes(row["ystate"]), str(row["text"]), str(row["updated_at"])


def _doc_from_text(content: str) -> Y.YDoc:
    """Свежий YDoc, чей текст 'content' равен ``content``."""
    ydoc = Y.YDoc()
    if content:
        ytext = ydoc.get_text("content")
        with ydoc.begin_transaction() as tx:
            ytext.insert(tx, 0, content)
    return ydoc


# === Сервер комнат: гидратация при открытии, снапшот при закрытии ===


class CollabWebsocketServer(WebsocketServer):
    """``WebsocketServer``, политый свежие комнаты из collab_snapshots.

    ypy-websocket с ``auto_clean_rooms=True`` сам удаляет комнату, когда ушёл
    последний клиент (``_serve``), поэтому снапшот пишется в переопределённом
    ``delete_room`` — иначе текст, написанный за <30с до дисконнекта,
    терялся бы до тика sweeper'а.
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        # Имена комнат, уже политых из снапшота.
        self._hydrated: set[str] = set()
        self.connections: set[_CollabConnection] = set()

    async def monitor_access(self) -> None:
        """One cadence for every connection, independent of traffic and snapshot frequency."""
        while True:
            await asyncio.sleep(_ACCESS_INTERVAL)
            peers = [peer for peer in self.connections if peer.denied is None]
            if not peers:
                continue
            denied = await asyncio.to_thread(
                _check_connections, [(peer.claims, peer.spec) for peer in peers],
            )
            for peer, failure in zip(peers, denied, strict=True):
                if failure is not None:
                    peer.disconnect(*failure)

    async def close_invitation(self, room_id: str) -> None:
        peers = [
            peer for peer in self.connections
            if peer.spec.scenario == "share" and peer.spec.task_id == room_id
        ]
        for peer in peers:
            peer.disconnect(4404, "Комната закрыта")
        if peers:
            # The invitation was already revoked in SQLite. Never hold the write
            # transaction while the last client flushes the room's snapshot.
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(3):
                    await asyncio.gather(*(peer.finished.wait() for peer in peers))

    async def get_room(self, name: str) -> YRoom:
        room = await super().get_room(name)
        if name not in self._hydrated:
            self._hydrated.add(name)
            try:
                snapshot = _load_snapshot(name)
            except Exception:  # noqa: BLE001
                log.exception("collab: не удалось прочитать снапшот %s", name)
                snapshot = None
            if snapshot is not None:
                ystate = snapshot[0]
                if ystate and ystate != _EMPTY_UPDATE:
                    Y.apply_update(room.ydoc, ystate)
                    log.info("collab: комната %s политa из снапшота", name)
        return room

    def delete_room(self, *, name: str | None = None, room: YRoom | None = None) -> None:
        """Сохранить снапшот и убрать комнату из реестра (любой путь вызова).

        В ypy-websocket 0.12.4 room.stop() обнуляет внутреннюю группу
        задач раньше завершения рассылки. Отменяем только её cancel_scope.
        """
        if name is not None and room is not None:
            raise RuntimeError("Cannot pass name and room")
        target = name
        if target is None:
            if room is None:
                raise RuntimeError("Either name or room must be passed")
            try:
                target = self.get_room_name(room)
            except ValueError:
                # Комнату уже удалили другим путём (например, reset-эндпоинт) —
                # повторная автоочистка _serve не должна ронять serve-таску.
                return
        live = self.rooms.pop(target, None)
        self._hydrated.discard(target)
        if live is not None:
            try:
                _save_snapshot(target, live.ydoc)
            except Exception:  # noqa: BLE001 — снапшот best-effort
                log.exception("collab: снапшот при удалении %s не записан", target)
            if live._task_group is not None:
                live._task_group.cancel_scope.cancel()


class CollabServer:
    """Владеет жизненным циклом ws-сервера и задачей снапшот-свипера."""

    def __init__(self) -> None:
        self.ws = CollabWebsocketServer(rooms_ready=True, auto_clean_rooms=True, log=log)
        self._sweeper: asyncio.Task[None] | None = None

    @asynccontextmanager
    async def start(self):
        """Запустить ws-сервер + свипер на время жизни приложения."""
        try:
            async with self.ws:
                self._sweeper = asyncio.create_task(self._sweep_idle_rooms())
                monitor = asyncio.create_task(self.ws.monitor_access())
                try:
                    yield
                finally:
                    monitor.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await monitor
                    self._sweeper.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._sweeper
                    self._sweeper = None
                    # Сохраняем все живые комнаты перед остановкой процесса.
                    for room_name, room in list(self.ws.rooms.items()):
                        try:
                            _save_snapshot(room_name, room.ydoc)
                        except Exception:  # noqa: BLE001
                            log.exception("collab: shutdown-снапшот %s не записан", room_name)
                    # Чистим словарь в потоке event-loop: YDoc прибивается в своём потоке.
                    self.ws.rooms.clear()
        finally:
            # YRoom/YDoc содержат циклы ссылок; без явного gc.collect() их
            # финализаторы позже пойдут в произвольном потоке (например, в
            # pytest), и y_py падает «YDoc is unsendable, but is dropped on
            # another thread». Собираем циклы здесь, в потоке event-loop'а,
            # уже после разматывания task group'ов ws-сервера.
            gc.collect()

    async def _sweep_idle_rooms(self) -> None:
        """Раз в интервал: активные комнаты снапшотим, пустые — выгружаем."""
        interval = max(1.0, float(config.settings.collab_snapshot_interval_seconds))
        while True:
            await asyncio.sleep(interval)
            for room_name, room in list(self.ws.rooms.items()):
                try:
                    if room.clients:
                        _save_snapshot(room_name, room.ydoc)
                    else:
                        self.ws.delete_room(name=room_name)  # снапшот внутри
                except Exception:  # noqa: BLE001
                    log.exception("collab: idle-sweep не обработал %s", room_name)


# === ASGI-обвязка: auth + ACL на ws-хендшейке ===

_WS_MOUNT = "/collab/ws"
_ACCESS_INTERVAL = 1.0


class CollabWSApp:
    """Authenticate once, then let the shared monitor recheck live participants."""

    def __init__(self, ws_server: CollabWebsocketServer) -> None:
        self._ws_server = ws_server

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "websocket":
            await PlainTextResponse("collab: websocket endpoint", status_code=404)(
                scope, receive, send
            )
            return
        if (await receive())["type"] != "websocket.connect":
            return
        room = _room_from_scope(scope) or ""
        try:
            spec = parse_room(room)
        except ValueError:
            await send({"type": "websocket.close", "code": 4400, "reason": "Некорректное имя комнаты"})
            return
        try:
            claims = decode_token(_token_from_scope(scope) or "")
        except jwt.InvalidTokenError:
            await send({"type": "websocket.close", "code": 4401, "reason": "Требуется вход в аккаунт"})
            return

        failure = _check_connections([(claims, spec)])[0]
        if failure is not None:
            code, reason = failure
            await send({"type": "websocket.close", "code": code, "reason": reason})
            return
        session = _CollabConnection(receive, send, room, claims, spec)
        self._ws_server.connections.add(session)
        try:
            await send({"type": "websocket.accept"})
            if session.denied is None:
                await self._ws_server.serve(session)
            if session.denied:
                code, reason = session.denied
                with contextlib.suppress(OSError):
                    await send({"type": "websocket.close", "code": code, "reason": reason})
        finally:
            self._ws_server.connections.discard(session)
            # A cancelled ASGI task can bypass YRoom.serve's normal client removal.
            live = self._ws_server.rooms.get(room)
            if live is not None and session in live.clients:
                live.clients.remove(session)
                if not live.clients:
                    self._ws_server.delete_room(room=live)
            session.finished.set()


# === REST-эндпоинты ===


class CollabResetRequest(BaseModel):
    content: str


class ShareRoomCreateRequest(BaseModel):
    task_id: str
    title: str = ""
    expires_at: datetime | None = None


def create_collab_router() -> APIRouter:
    """Роутер коллаба: чтение снапшота и сброс комнаты."""
    router = APIRouter()

    @router.get("/collab/rooms/{room}/snapshot")
    async def room_snapshot(room: str, user: CurrentUser) -> dict:
        """Текущий текст комнаты: живая in-memory, иначе снапшот из SQLite."""
        try:
            spec = parse_room(room)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        with contextlib.closing(db.get_connection()) as conn:
            _check_room(conn, user, spec)
        live = get_collab_server().ws.rooms.get(room)
        if live is not None:
            return {
                "room": room,
                "text": str(live.ydoc.get_text("content")),
                "updated_at": _now_iso(),
            }
        snapshot = _load_snapshot(room)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="No snapshot for this room yet")
        _ystate, text, updated_at = snapshot
        return {"room": room, "text": text, "updated_at": updated_at}

    @router.post(
        "/collab/rooms/{room}/reset",
        dependencies=[Depends(require_role("mentor", "admin"))],
    )
    async def room_reset(room: str, body: CollabResetRequest, user: CurrentUser) -> dict:
        """Сбросить комнату в ``content``: остановить живую, записать свежий YDoc."""
        try:
            spec = parse_room(room)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        with contextlib.closing(db.get_connection()) as conn:
            _check_room(conn, user, spec, reset=True)
        if len(body.content.encode("utf-8")) > config.settings.collab_max_room_text_bytes:
            raise HTTPException(
                status_code=413,
                detail="Content exceeds the collab room size limit",
            )
        collab = get_collab_server()
        for peer in collab.ws.connections:
            if peer.path == room:
                peer.disconnect(4409, "Черновик комнаты сброшен")
        if room in collab.ws.rooms:
            try:
                collab.ws.delete_room(name=room)  # снапшот + снятие гидратации
            except Exception:  # noqa: BLE001
                log.exception("collab: reset не остановил живую комнату %s", room)
        try:
            _save_snapshot(room, _doc_from_text(body.content))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"Snapshot write failed: {e}") from e
        return {"ok": True}

    # --- Share-комнаты: вход по непрозрачной ссылке (D17.3, M2-подготовка) ---

    @router.post("/collab/share", dependencies=[Depends(require_role("mentor", "admin"))])
    async def share_room_create(body: ShareRoomCreateRequest, user: CurrentUser) -> dict:
        """Создать share-комнату для задачи и вернуть её ссылку-capability.

        Участники подключаются по ссылке ``/ide/room/<id>``.
        """
        task_id = body.task_id.strip()
        if body.expires_at and (body.expires_at.tzinfo is None or body.expires_at <= datetime.now(UTC)):
            raise HTTPException(422, "Укажи будущую дату с часовым поясом")
        room_id = secrets.token_urlsafe(12)
        conn = db.get_connection()
        try:
            _require_task(conn, user, task_id)
            conn.execute(
                "INSERT INTO collab_share_rooms (id, task_id, title, created_by, "
                "active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (room_id, task_id, body.title.strip()[:120], user["sub"], _now_iso()),
            )
            if body.expires_at:
                conn.execute("INSERT INTO collab_expiry VALUES (?,?)",
                             (room_id, body.expires_at.astimezone(UTC).isoformat()))
            audit(conn, user["sub"], "Создание комнаты", "IDE", task_id)
            conn.commit()
        finally:
            conn.close()
        log.info("collab share: создана комната %s (task=%s, by=%s)", room_id, task_id, user["sub"])
        return {"room_id": room_id, "task_id": task_id, "title": body.title.strip()[:120], "active": True}

    @router.get("/collab/share/{room_id}")
    async def share_room_get(room_id: str, user: CurrentUser) -> dict:
        """Метаданные активной share-комнаты (проверка ссылки перед входом)."""
        with contextlib.closing(db.get_connection()) as conn:
            row = _check_room(conn, user, RoomSpec("share", room_id, "main"))
            assert row is not None
        return {
            "room_id": row["id"],
            "task_id": row["task_id"],
            "title": row["title"],
            "created_by": row["created_by"],
            "active": bool(row["active"]),
        }

    @router.post("/collab/share/{room_id}/close")
    async def share_room_close(room_id: str, user: CurrentUser) -> dict:
        """Close the invitation and release existing participants, including idle clients."""
        with contextlib.closing(db.get_connection()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT task_id, created_by, active FROM collab_share_rooms WHERE id=?", (room_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Share room not found")
            if user["role"] != "admin" and user["sub"] != row["created_by"]:
                raise HTTPException(403, "Only the creator or an admin can close")
            if row["active"]:
                conn.execute(
                    "UPDATE collab_share_rooms SET active=0, closed_at=? WHERE id=?",
                    (_now_iso(), room_id),
                )
                audit(conn, user["sub"], "Закрытие комнаты", "IDE", row["task_id"])
        await get_collab_server().ws.close_invitation(room_id)
        return {"ok": True, "room_id": room_id, "active": False}

    @router.get("/admin/rooms", dependencies=[Depends(require_role("admin", "mentor"))])
    async def room_list(user: CurrentUser) -> list:
        with contextlib.closing(db.get_connection()) as conn:
            rows = conn.execute(
                """SELECT r.*,s.username,e.expires_at FROM collab_share_rooms r
                   LEFT JOIN students s ON s.id=r.created_by LEFT JOIN collab_expiry e ON e.room_id=r.id
                   WHERE ?='admin' OR r.created_by=? ORDER BY r.created_at DESC""",
                (user["role"], user["sub"]),
            ).fetchall()
            snapshots = conn.execute(
                "SELECT id,room,saved_at FROM collab_history WHERE room LIKE 'share:%' ORDER BY id DESC"
            ).fetchall()
        rooms = get_collab_server().ws.rooms
        return [dict(
            row,
            connections=sum(len(room.clients) for name, room in rooms.items()
                            if name.startswith(f"share:{row['id']}:")),
            history=[dict(item) for item in snapshots if item["room"].startswith(f"share:{row['id']}:")],
        ) for row in rows]

    @router.post("/admin/rooms/{room_id}/renew", dependencies=[Depends(require_role("admin", "mentor"))])
    async def renew(room_id: str, user: CurrentUser, expires_at: datetime | None = None):
        if expires_at and (expires_at.tzinfo is None or expires_at <= datetime.now(UTC)):
            raise HTTPException(422, "Укажи будущий срок действия")
        fresh = secrets.token_urlsafe(12)
        with contextlib.closing(db.get_connection()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute("SELECT * FROM collab_share_rooms WHERE id=?", (room_id,)).fetchone()
            if not old or (old["created_by"] != user["sub"] and user["role"] != "admin"):
                raise HTTPException(404, "Комната не найдена")
            _require_task(conn, user, old["task_id"])
            if any(peer.path.startswith(f"share:{room_id}:") for peer in get_collab_server().ws.connections):
                raise HTTPException(409, "Сначала дождись выхода участников комнаты")
            conn.execute("UPDATE collab_share_rooms SET active=0,closed_at=? WHERE id=?", (_now_iso(),room_id))
            conn.execute(
                "INSERT INTO collab_share_rooms(id,task_id,title,created_by,created_at) VALUES (?,?,?,?,?)",
                (fresh, old["task_id"], old["title"], old["created_by"], _now_iso()),
            )
            if expires_at:
                conn.execute("INSERT INTO collab_expiry VALUES (?,?)", (fresh, expires_at.astimezone(UTC).isoformat()))
            for table in ("collab_snapshots", "collab_history"):
                prefix = f"share:{room_id}:"
                conn.execute(
                    f"UPDATE {table} SET room=? || substr(room,?) WHERE substr(room,1,?)=?",
                    (f"share:{fresh}:", len(prefix) + 1, len(prefix), prefix),
                )
            audit(conn, user["sub"], "Перевыпуск ссылки", "IDE", old["task_id"])
        return {"room_id": fresh}

    @router.post("/admin/rooms/{room_id}/restore/{history_id}", dependencies=[Depends(require_role("admin", "mentor"))])
    async def restore(room_id: str, history_id: int, user: CurrentUser):
        with contextlib.closing(db.get_connection()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            item = conn.execute("SELECT room,text FROM collab_history WHERE id=?", (history_id,)).fetchone()
            share = conn.execute("SELECT * FROM collab_share_rooms WHERE id=?", (room_id,)).fetchone()
            if not item or not share or not item["room"].startswith(f"share:{room_id}:"):
                raise HTTPException(404, "Снимок не найден")
            if share["created_by"] != user["sub"] and user["role"] != "admin":
                raise HTTPException(403, "Требуются права владельца комнаты")
            _require_task(conn, user, share["task_id"])
            if any(peer.path == item["room"] for peer in get_collab_server().ws.connections):
                raise HTTPException(409, "Дождись выхода участников комнаты")
            _write_snapshot(conn, item["room"], _doc_from_text(item["text"]))
            audit(conn, user["sub"], "Восстановление черновика", "IDE", share["task_id"])
        return {"ok": True}

    return router


# === Подключение к приложению ===


def mount_collab(app: FastAPI) -> None:
    """Зарегистрировать REST-роутер и смонтировать ws ASGI sub-app."""
    app.include_router(create_collab_router(), tags=["collab"])
    app.mount(_WS_MOUNT, CollabWSApp(get_collab_server().ws), name="collab-ws")


_collab_server: CollabServer | None = None


def get_collab_server() -> CollabServer:
    """Синглтон уровня модуля: комнаты живут в памяти процесса."""
    global _collab_server
    if _collab_server is None:
        _collab_server = CollabServer()
    return _collab_server
