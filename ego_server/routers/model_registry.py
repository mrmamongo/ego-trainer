"""Admin model registry for the Cogito gateway."""

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from ego_server import config, model_registry as registry
from ego_server.deps import DbDep, require_role
from ego_server.vibe_gateway import GatewayError, configured_models, open_management_client


router = APIRouter(dependencies=[Depends(require_role("admin"))])


class CatalogRefresh(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    revision: int = Field(ge=0)
    api_key: SecretStr | None = Field(default=None, repr=False)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            secret = value.get_secret_value().strip()
            if not 1 <= len(secret) <= 4096 or any(not 33 <= ord(char) <= 126 for char in secret):
                raise ValueError("invalid credential")
            return SecretStr(secret)
        return None


class ApplyModels(BaseModel):
    revision: int = Field(ge=0)
    models: list[config.ExactGatewaySelector] = Field(min_length=1, max_length=512)


def _snapshot(db: sqlite3.Connection) -> dict:
    row = registry.entry(db)
    pilot = config.settings.vibe
    try:
        registry.credential_cipher()
        vault_ready = True
    except registry.RegistryError:
        vault_ready = False
    published = registry.applied_models(row, pilot)
    return {
        "revision": row["revision"] if row else 0,
        "credential_saved": row is not None,
        "vault_ready": vault_ready,
        "gateway_ready": bool(pilot and pilot.encrypted_provider_keys and registry.OPENCODE_GO not in pilot.providers),
        "catalog": json.loads(row["catalog"]) if row else [],
        "published_models": published,
        "credential_pending": bool(row and (row["key_pending"] or not published)),
        "configured_models": configured_models(pilot) if pilot else [],
    }


def _require_revision(row: sqlite3.Row | None, expected: int) -> None:
    if (row["revision"] if row else 0) != expected:
        raise HTTPException(409, "Реестр изменился. Обнови страницу и повтори действие.")


@router.get("")
def get_registry(db: DbDep, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return _snapshot(db)


@router.post("/opencode-go/catalog")
async def refresh_catalog(request: Request, db: DbDep) -> dict:
    # Do not let input-validation error responses reflect a submitted API key.
    try:
        body = CatalogRefresh.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(422, "Проверь ключ OpenCode Go и повтори действие.") from None
    return await run_in_threadpool(_refresh_catalog, body, db)


def _refresh_catalog(body: CatalogRefresh, db: sqlite3.Connection) -> dict:
    row = registry.entry(db)
    _require_revision(row, body.revision)
    try:
        cipher = registry.credential_cipher()
        credential = body.api_key.get_secret_value() if body.api_key else registry.open_credential(cipher, row)
        models = registry.fetch_opencode_models(credential)
    except registry.RegistryError as exc:
        raise HTTPException(422, str(exc)) from None
    catalog = json.dumps([model.model_dump() for model in models], ensure_ascii=False)
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = registry.entry(db)
        _require_revision(current, body.revision)
        if current is None:
            db.execute(
                "INSERT INTO vibe_provider_registry (provider, credential, catalog, revision) VALUES (?, ?, ?, 1)",
                (registry.OPENCODE_GO, cipher.encrypt(credential.encode()).decode(), catalog),
            )
        elif body.api_key is not None:
            db.execute(
                "UPDATE vibe_provider_registry SET credential=?, catalog=?, key_pending=1, revision=revision+1 "
                "WHERE provider=?",
                (cipher.encrypt(credential.encode()).decode(), catalog, registry.OPENCODE_GO),
            )
        else:
            db.execute(
                "UPDATE vibe_provider_registry SET catalog=?, revision=revision+1 WHERE provider=?",
                (catalog, registry.OPENCODE_GO),
            )
    return _snapshot(db)


@router.put("/opencode-go/models")
def apply_models(body: ApplyModels, db: DbDep) -> dict:
    pilot = config.settings.vibe
    if pilot is None or not pilot.encrypted_provider_keys:
        raise HTTPException(503, "Подключи Bifrost с шифрованием ключей провайдеров.")
    if registry.OPENCODE_GO in pilot.providers:
        raise HTTPException(409, f"{registry.OPENCODE_GO} уже задан в EGO_VIBE.providers.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = registry.entry(db)
        _require_revision(row, body.revision)
        if row is None:
            raise HTTPException(422, "Сначала загрузи каталог OpenCode Go.")
        selected = sorted(set(body.models))
        if not set(selected) <= {model["id"] for model in json.loads(row["catalog"])}:
            raise HTTPException(422, "Выбери модели из загруженного каталога OpenCode Go.")
        try:
            credential = registry.open_credential(registry.credential_cipher(), row)
            with open_management_client(pilot) as client:
                key_id = registry.apply_opencode_provider(client, pilot.instance, credential, selected)
        except registry.RegistryError as exc:
            raise HTTPException(422, str(exc)) from None
        except GatewayError:
            raise HTTPException(503, "Не удалось применить модели в Bifrost.") from None
        db.execute(
            "UPDATE vibe_provider_registry SET gateway_scope=?, gateway_key_id=?, applied_models=?, "
            "key_pending=0, revision=revision+1 WHERE provider=?",
            (registry.gateway_scope(pilot), key_id, json.dumps(selected), registry.OPENCODE_GO),
        )
    return _snapshot(db)
