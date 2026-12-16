"""Admin model registry for the Cogito gateway."""

import json
import secrets
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from ego_server import config, model_registry as registry
from ego_server.admin_audit import audit
from ego_server.deps import CurrentUser, DbDep, require_role
from ego_server.service_settings import locked_fields
from ego_server.vibe_gateway import GatewayError, configured_models, open_management_client


router = APIRouter(dependencies=[Depends(require_role("admin"))])
ProviderId = Annotated[str, Field(pattern=registry.PROVIDER_ID)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Price = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=8)]


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    revision: int = Field(ge=0)


class CatalogRefresh(Revision):
    model_config = ConfigDict(hide_input_in_errors=True)

    provider: ProviderId = registry.OPENCODE_GO
    api_key: SecretStr | None = Field(default=None, repr=False)
    expires_at: AwareDatetime | None = None

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            secret = value.get_secret_value().strip()
            if not 1 <= len(secret) <= 4096 or any(not 33 <= ord(char) <= 126 for char in secret):
                raise ValueError("invalid credential")
            return SecretStr(secret)
        return None


class NewConnection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Name


class ConnectionUpdate(Revision):
    name: Name
    active: bool
    expires_at: AwareDatetime | None = None


class ApplyModels(Revision):
    provider: ProviderId = registry.OPENCODE_GO
    models: list[config.ExactGatewaySelector] = Field(max_length=512)


class ModelSelection(Revision):
    model: str = Field(min_length=1, max_length=192)


class ModelUpdate(ModelSelection):
    name: Name
    input_price: Price
    output_price: Price
    enabled: bool


class Assignment(Revision):
    purpose: registry.Purpose
    model: str | None = Field(default=None, min_length=1, max_length=160)
    expected_provider: str | None = None
    expected_model: str | None = None


def _snapshot(db: sqlite3.Connection, provider: str = registry.OPENCODE_GO) -> dict:
    row = registry.entry(db, provider)
    info = registry.connection(db, provider)
    pilot = config.settings.vibe
    try:
        registry.credential_cipher()
        vault_ready = True
    except registry.RegistryError:
        vault_ready = False
    published = registry.applied_models(row, pilot)
    catalog = registry.models_for(db, row) if row else {}
    saved = bool(row and row["credential"])
    connections = [dict(item) for item in db.execute(
        "SELECT provider, name, active FROM model_connections ORDER BY name"
    )]
    if not any(item["provider"] == registry.OPENCODE_GO for item in connections):
        connections.insert(0, {"provider": registry.OPENCODE_GO, "name": "OpenCode Go", "active": True})
    return {
        "connection": info.model_dump(mode="json"),
        "connections": connections,
        "endpoint": registry.OPENCODE_GO_BASE + "/v1",
        "expired": info.expired,
        "assignments": [dict(item) for item in db.execute(
            "SELECT purpose, provider, model FROM model_assignments ORDER BY purpose"
        )],
        "admin_locked": bool({"ai_base_url", "ai_model", "api_key"} & locked_fields().keys()),
        "revision": row["revision"] if row else 0,
        "credential_saved": saved,
        "vault_ready": vault_ready,
        "gateway_ready": bool(pilot and pilot.encrypted_provider_keys and provider not in pilot.providers),
        "catalog": [card.model_dump(mode="json") for card in catalog.values()],
        "published_models": published,
        "credential_pending": bool(saved and row["key_pending"]),
        "configured_models": configured_models(pilot) if pilot else [],
    }


def _require_revision(row: sqlite3.Row | None, expected: int) -> None:
    if (row["revision"] if row else 0) != expected:
        raise HTTPException(409, "Реестр изменился. Обнови страницу и повтори действие.")


def _require_entry(db: DbDep, provider: str, expected: int) -> sqlite3.Row:
    row = registry.entry(db, provider)
    if row is None:
        raise HTTPException(404, "Подключение не найдено.")
    _require_revision(row, expected)
    return row


def _model(db: DbDep, row: sqlite3.Row, name: str) -> registry.ModelCard:
    model = registry.models_for(db, row).get(name)
    if not model:
        raise HTTPException(422, "Выбери модель из текущего каталога.")
    return model


def _require_ready(db: DbDep, provider: str) -> str:
    info = registry.connection(db, provider)
    if not info.active:
        raise HTTPException(409, "Подключение приостановлено.")
    try:
        return registry.assigned_credential(db, info)
    except registry.RegistryError as error:
        raise HTTPException(422, str(error)) from None


def _increment(db: DbDep, provider: str) -> None:
    db.execute("UPDATE vibe_provider_registry SET revision=revision+1 WHERE provider=?", (provider,))


def _ensure_unused(db: DbDep, provider: str, model: str | None = None) -> None:
    if db.execute(
        "SELECT 1 FROM model_assignments WHERE provider=? AND (? IS NULL OR model=?)",
        (provider, model, model),
    ).fetchone():
        raise HTTPException(409, "Сначала выбери замену или сними назначение модели.")


def _gateway(row: sqlite3.Row) -> config.VibeSettings:
    pilot = config.settings.vibe
    if not pilot or not pilot.encrypted_provider_keys:
        raise HTTPException(503, "Подключи Bifrost с шифрованием ключей провайдеров.")
    if row["provider"] in pilot.providers:
        raise HTTPException(409, "Это подключение управляется конфигурацией сервера.")
    if row["gateway_scope"] and row["gateway_scope"] != registry.gateway_scope(pilot):
        raise HTTPException(409, "Подключение связано с другим экземпляром Bifrost.")
    return pilot


def _publish(db: DbDep, row: sqlite3.Row, selected: list[str], credential: str) -> None:
    pilot = _gateway(row)
    info = registry.connection(db, row["provider"])
    try:
        with open_management_client(pilot) as client:
            key_id = registry.apply_opencode_provider(
                client, pilot.instance, credential, selected, provider_id=info.provider,
            )
    except registry.RegistryError as error:
        raise HTTPException(422, str(error)) from None
    except GatewayError:
        raise HTTPException(503, "Не удалось применить модели в Bifrost.") from None
    db.execute(
        "UPDATE vibe_provider_registry SET gateway_scope=?, gateway_key_id=?, applied_models=?, "
        "key_pending=0 WHERE provider=?",
        (registry.gateway_scope(pilot), key_id, json.dumps(selected), info.provider),
    )


@router.get("")
def get_registry(db: DbDep, response: Response, provider: ProviderId = registry.OPENCODE_GO) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if provider != registry.OPENCODE_GO and registry.entry(db, provider) is None:
        raise HTTPException(404, "Подключение не найдено.")
    return _snapshot(db, provider)


@router.post("/connections")
def add_connection(body: NewConnection, db: DbDep, user: CurrentUser) -> dict:
    provider = "cogito-registry-" + secrets.token_hex(6)
    if body.name.casefold() == "opencode go":
        raise HTTPException(409, "Это имя уже занято.")
    try:
        with db:
            db.execute(
                "INSERT INTO vibe_provider_registry(provider,credential,catalog,revision) "
                "VALUES (?, '', '[]', 1)", (provider,),
            )
            db.execute("INSERT INTO model_connections(provider,name) VALUES (?,?)", (provider, body.name))
            audit(db, user["sub"], "Создано", "Подключение моделей", provider)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Это имя уже занято.") from None
    return _snapshot(db, provider)


@router.put("/connections/{provider}")
def edit_connection(provider: ProviderId, body: ConnectionUpdate, db: DbDep, user: CurrentUser) -> dict:
    if provider != registry.OPENCODE_GO and body.name.casefold() == "opencode go":
        raise HTTPException(409, "Это имя уже занято.")
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = _require_entry(db, provider, body.revision)
            if db.execute(
                "SELECT 1 FROM model_connections WHERE provider<>? AND name=?", (provider, body.name),
            ).fetchone():
                raise HTTPException(409, "Это имя уже занято.")
            if not body.active:
                _ensure_unused(db, provider)
                if json.loads(row["applied_models"]):
                    _publish(db, row, [], _require_ready(db, provider))
            db.execute(
                "INSERT INTO model_connections(provider, name, active, expires_at) VALUES (?,?,?,?) "
                "ON CONFLICT(provider) DO UPDATE SET name=excluded.name, active=excluded.active, "
                "expires_at=excluded.expires_at",
                (provider, body.name, int(body.active), body.expires_at.isoformat() if body.expires_at else None),
            )
            _increment(db, provider)
            audit(db, user["sub"], "Изменено", "Подключение моделей", provider,
                  {"active": body.active, "expires_at": body.expires_at})
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Это имя уже занято.") from None
    return _snapshot(db, provider)


@router.post("/opencode-go/catalog")
async def refresh_catalog(request: Request, db: DbDep, user: CurrentUser) -> dict:
    # Do not let input-validation error responses reflect a submitted API key.
    try:
        body = CatalogRefresh.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(422, "Проверь ключ OpenCode Go и повтори действие.") from None
    return await run_in_threadpool(_refresh_catalog, body, db, user["sub"])


def _refresh_catalog(body: CatalogRefresh, db: sqlite3.Connection, actor: str) -> dict:
    provider = body.provider
    row = registry.entry(db, provider)
    if not row and provider != registry.OPENCODE_GO:
        raise HTTPException(404, "Подключение не найдено.")
    _require_revision(row, body.revision)
    try:
        cipher = registry.credential_cipher()
        credential = body.api_key.get_secret_value() if body.api_key else registry.open_credential(cipher, row)
        models = registry.fetch_opencode_models(credential)
    except registry.RegistryError as exc:
        raise HTTPException(422, str(exc)) from None
    catalog = json.dumps([model.model_dump() for model in models], ensure_ascii=False)
    now = datetime.now(UTC).isoformat()
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = registry.entry(db, provider)
        _require_revision(current, body.revision)
        info = registry.connection(db, provider)
        selected = json.loads(row["applied_models"]) if row else []
        in_use = {a["model"] for a in db.execute(
            "SELECT model FROM model_assignments WHERE provider=?", (provider,)
        )}
        if (in_use | set(selected)) - {m.id for m in models}:
            raise HTTPException(409, "В новом каталоге отсутствуют назначенные модели. Сначала сними их.")
        if current is None:
            db.execute(
                "INSERT INTO vibe_provider_registry(provider,credential,catalog,revision) VALUES (?, ?, ?, 1)",
                (provider, cipher.encrypt(credential.encode()).decode(), catalog),
            )
        elif body.api_key is not None:
            db.execute(
                "UPDATE vibe_provider_registry SET credential=?, catalog=?, key_pending=1, revision=revision+1 "
                "WHERE provider=?", (cipher.encrypt(credential.encode()).decode(), catalog, provider),
            )
            if selected:
                _publish(db, row, selected, credential)
        else:
            db.execute(
                "UPDATE vibe_provider_registry SET catalog=?, revision=revision+1 WHERE provider=?",
                (catalog, provider),
            )
        db.execute(
            "INSERT INTO model_connections(provider,name,catalog_checked_at,last_used_at) VALUES (?,?,?,?) "
            "ON CONFLICT(provider) DO UPDATE SET catalog_checked_at=excluded.catalog_checked_at, "
            "last_used_at=excluded.last_used_at", (provider, info.name, now, now),
        )
        if body.api_key is not None:
            db.execute(
                "UPDATE model_connections SET credential_id=?, expires_at=?, tested_at=NULL, tested_model=NULL "
                "WHERE provider=?",
                (secrets.token_hex(6), body.expires_at.isoformat() if body.expires_at else None, provider),
            )
        audit(db, actor, "Ключ обновлён" if body.api_key else "Каталог обновлён",
              "Подключение моделей", provider, {"models": len(models)})
    return _snapshot(db, provider)


@router.post("/connections/{provider}/test")
def test_model(provider: ProviderId, body: ModelSelection, db: DbDep, user: CurrentUser) -> dict:
    row = _require_entry(db, provider, body.revision)
    card = _model(db, row, body.model)
    try:
        usage = registry.test_inference(_require_ready(db, provider), card.id)
    except registry.RegistryError as error:
        raise HTTPException(502, str(error)) from None
    with db:
        db.execute("BEGIN IMMEDIATE")
        _require_entry(db, provider, body.revision)
        now = datetime.now(UTC).isoformat()
        db.execute(
            "UPDATE model_connections SET tested_at=?,tested_model=?,last_used_at=? WHERE provider=?",
            (now, card.id, now, provider),
        )
        audit(db, user["sub"], "Успешная проверка", "Модель", provider, {"model": card.id, **usage})
    snapshot = _snapshot(db, provider)
    if usage["input_tokens"] is not None and usage["output_tokens"] is not None:
        cost = usage["input_tokens"] * card.input_price + usage["output_tokens"] * card.output_price
        usage["cost_usd"] = str(cost / 1_000_000)
    return {**snapshot, "test_usage": usage}


@router.put("/connections/{provider}/model")
def edit_model(provider: ProviderId, body: ModelUpdate, db: DbDep, user: CurrentUser) -> dict:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = _require_entry(db, provider, body.revision)
        _model(db, row, body.model)
        if not body.enabled:
            _ensure_unused(db, provider, body.model)
            if body.model in json.loads(row["applied_models"]):
                raise HTTPException(409, "Сначала сними модель с публикации Pi.")
        db.execute(
            "INSERT INTO model_overrides(provider, model, display_name, input_price, output_price, enabled) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(provider,model) DO UPDATE SET "
            "display_name=excluded.display_name,input_price=excluded.input_price, "
            "output_price=excluded.output_price,enabled=excluded.enabled",
            (provider, body.model, body.name, str(body.input_price), str(body.output_price), body.enabled),
        )
        _increment(db, provider)
        audit(db, user["sub"], "Обновлена", "Модель", provider, body.model_dump())
    return _snapshot(db, provider)


@router.put("/connections/{provider}/assignment")
def assign_model(provider: ProviderId, body: Assignment, db: DbDep, user: CurrentUser) -> dict:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = _require_entry(db, provider, body.revision)
        current = db.execute(
            "SELECT * FROM model_assignments WHERE purpose=?", (body.purpose,)
        ).fetchone()
        previous = (current["provider"], current["model"]) if current else (None, None)
        if previous != (body.expected_provider, body.expected_model):
            raise HTTPException(409, "Назначение изменилось. Обнови реестр.")
        if body.model is None:
            if current is None or current["provider"] != provider:
                raise HTTPException(409, "Выбери подключение, которому принадлежит назначение.")
            db.execute("DELETE FROM model_assignments WHERE purpose=?", (body.purpose,))
        else:
            card = _model(db, row, body.model)
            _require_ready(db, provider)
            if not card.enabled:
                raise HTTPException(409, "Модель отключена.")
            if body.purpose == "admin":
                if {"ai_base_url", "ai_model", "api_key"} & locked_fields().keys():
                    raise HTTPException(409, "Модель помощника задана в окружении сервера.")
                if card.tools is False:
                    raise HTTPException(422, "Модель не поддерживает инструменты помощника.")
            db.execute(
                "INSERT INTO model_assignments(purpose, provider, model) VALUES (?,?,?) "
                "ON CONFLICT(purpose) DO UPDATE SET provider=excluded.provider, model=excluded.model",
                (body.purpose, provider, card.id),
            )
        if current and current["provider"] != provider:
            _increment(db, current["provider"])
        _increment(db, provider)
        audit(db, user["sub"], "Назначение изменено", "Модель", provider, body.model_dump())
    return _snapshot(db, provider)


@router.get("/connections/{provider}/usage")
def usage(provider: ProviderId, db: DbDep) -> list:
    row = registry.entry(db, provider)
    if not row or not row["gateway_key_id"]:
        return []
    pilot = _gateway(row)
    try:
        with open_management_client(pilot) as client:
            return registry.student_usage(client, pilot, db, provider)
    except GatewayError:
        raise HTTPException(503, "Не удалось прочитать назначения Bifrost.") from None


@router.post("/connections/{provider}/revoke")
def revoke_credential(provider: ProviderId, body: Revision, db: DbDep, user: CurrentUser) -> dict:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = _require_entry(db, provider, body.revision)
        _ensure_unused(db, provider)
        if row["gateway_key_id"]:
            pilot = _gateway(row)
            try:
                with open_management_client(pilot) as client:
                    registry.remove_gateway_key(client, pilot.instance, row)
            except GatewayError:
                raise HTTPException(503, "Bifrost не подтвердил удаление ключа. Повтори действие.") from None
        db.execute(
            "UPDATE vibe_provider_registry SET credential='',gateway_key_id=NULL,gateway_scope=NULL, "
            "applied_models='[]',key_pending=0, revision=revision+1 WHERE provider=?", (provider,),
        )
        db.execute(
            "UPDATE model_connections SET credential_id='', expires_at=NULL, last_used_at=NULL, "
            "tested_at=NULL, tested_model=NULL, catalog_checked_at=NULL WHERE provider=?", (provider,),
        )
        audit(db, user["sub"], "Ключ отключён", "Подключение моделей", provider)
    return _snapshot(db, provider)


@router.put("/opencode-go/models")
def apply_models(body: ApplyModels, db: DbDep, user: CurrentUser) -> dict:
    if not config.settings.vibe or not config.settings.vibe.encrypted_provider_keys:
        raise HTTPException(503, "Подключи Bifrost с шифрованием ключей провайдеров.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = _require_entry(db, body.provider, body.revision)
        _gateway(row)
        selected = sorted(set(body.models))
        if not selected and not row["gateway_key_id"]:
            raise HTTPException(422, "Выбери хотя бы одну модель для первой публикации.")
        catalog = registry.models_for(db, row)
        if any(m not in catalog or not catalog[m].enabled or catalog[m].tools is False for m in selected):
            raise HTTPException(422, "Выбери доступные модели с поддержкой инструментов.")
        _publish(db, row, selected, _require_ready(db, body.provider))
        _increment(db, body.provider)
        audit(db, user["sub"], "Публикация Pi", "Подключение моделей", body.provider, {"models": selected})
    return _snapshot(db, body.provider)
