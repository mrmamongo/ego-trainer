"""Cogito's model catalog and write-only upstream credentials."""

import json
import re
import sqlite3
from hashlib import sha256
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import quote

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from ego_server import config
from ego_server.vibe_gateway import GatewayError


OPENCODE_GO = "cogito-opencode-go"
PROVIDER_ID = r"^cogito-(?:opencode-go|registry-[a-f0-9]{12})$"
OPENCODE_GO_CATALOG = "https://opencode.ai/inference/go/v1/models"
# Bifrost's OpenAI adapter appends /v1/chat/completions.
OPENCODE_GO_BASE = "https://opencode.ai/inference/go/openai"
_MODEL_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,191}")
Purpose = Literal["admin", "main", "guard"]


class RegistryError(Exception):
    """A message safe to show to an administrator."""


class CatalogModel(BaseModel):
    id: str
    name: str
    context: int | None = None
    tools: bool | None = None


class ModelCard(CatalogModel):
    input_price: Decimal = Field(default=Decimal(0), ge=0)
    output_price: Decimal = Field(default=Decimal(0), ge=0)
    enabled: bool = True


class Connection(BaseModel):
    provider: str
    name: str
    active: bool
    credential_id: str | None = None
    expires_at: datetime | None = None
    catalog_checked_at: datetime | None = None
    tested_at: datetime | None = None
    tested_model: str | None = None
    last_used_at: datetime | None = None

    @property
    def expired(self) -> bool:
        return bool(self.expires_at and self.expires_at <= datetime.now(UTC))


def connection(db: sqlite3.Connection, provider: str) -> Connection:
    metadata = db.execute(
        "SELECT * FROM model_connections WHERE provider=?", (provider,)
    ).fetchone()
    if metadata:
        return Connection.model_validate(dict(metadata))
    if provider == OPENCODE_GO:
        return Connection(provider=provider, name="OpenCode Go", active=True)
    raise RegistryError("Подключение не найдено.")


def models_for(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, ModelCard]:
    overrides = {
        item["model"]: item for item in db.execute(
            "SELECT * FROM model_overrides WHERE provider=?", (row["provider"],)
        )
    }
    catalog = {}
    for data in json.loads(row["catalog"]):
        edit = overrides.get(data["id"])
        if edit is not None:
            data.update(name=edit["display_name"], input_price=edit["input_price"],
                        output_price=edit["output_price"], enabled=bool(edit["enabled"]))
        catalog[data["id"]] = ModelCard.model_validate(data)
    return catalog


def assigned_model(db: sqlite3.Connection, purpose: Purpose) -> tuple[Connection, ModelCard] | None:
    selected = db.execute(
        "SELECT provider, model FROM model_assignments WHERE purpose=?", (purpose,)
    ).fetchone()
    if selected is None:
        return None
    row = entry(db, selected["provider"])
    info = connection(db, selected["provider"])
    card = models_for(db, row).get(selected["model"]) if row else None
    if card is None or not card.enabled or not info.active:
        raise RegistryError("Выбранная модель отключена в реестре.")
    return info, card


def assigned_credential(db: sqlite3.Connection, info: Connection) -> str:
    if info.expired:
        raise RegistryError("Срок действия ключа истёк. Обнови подключение в реестре.")
    return open_credential(credential_cipher(), entry(db, info.provider))


def record_usage(db: sqlite3.Connection, credential_id: str | None) -> None:
    """Best-effort timestamp in the caller's existing billing or chat transaction."""
    if not credential_id:
        return
    try:
        db.execute(
            "UPDATE model_connections SET last_used_at=? WHERE credential_id=?",
            (datetime.now(UTC).isoformat(), credential_id),
        )
    except sqlite3.Error:
        # A failed timestamp must not turn a successful provider call into a retry.
        return


def entry(db: sqlite3.Connection, provider: str = OPENCODE_GO) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM vibe_provider_registry WHERE provider=?", (provider,)
    ).fetchone()


def credential_cipher() -> Fernet:
    try:
        return Fernet(config.settings.settings_encryption_key.encode())
    except ValueError:
        raise RegistryError("Настрой действующий EGO_SETTINGS_ENCRYPTION_KEY.") from None


def open_credential(cipher: Fernet, row: sqlite3.Row | None) -> str:
    if row is None:
        raise RegistryError("Сначала сохрани ключ OpenCode Go.")
    try:
        return cipher.decrypt(row["credential"].encode()).decode()
    except (InvalidToken, UnicodeError):
        raise RegistryError("Ключ не читается после смены ключа шифрования. Введи его снова.") from None


def fetch_opencode_models(credential: str) -> list[CatalogModel]:
    # Fixed destination. An upstream redirect must never forward this credential.
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = client.get(OPENCODE_GO_CATALOG, headers={"Authorization": f"Bearer {credential}"})
            if response.status_code in (401, 403):
                raise RegistryError("OpenCode Go отклонил ключ или доступ к каталогу моделей.")
            response.raise_for_status()
            result = response.json()
    except (httpx.HTTPError, ValueError):
        raise RegistryError("Не удалось загрузить каталог OpenCode Go.") from None
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list):
        raise RegistryError("OpenCode Go вернул неизвестный формат каталога.")
    models = {}
    for item in data:
        if not isinstance(item, dict) or item.get("type") != "chat":
            continue
        model = item.get("id")
        if not isinstance(model, str) or not _MODEL_ID.fullmatch(model):
            continue
        title = item.get("name")
        limit = item.get("limit")
        context = limit.get("context") if isinstance(limit, dict) else None
        capabilities = item.get("capabilities")
        tools = capabilities.get("tool_call") if isinstance(capabilities, dict) else None
        models[model] = CatalogModel(
            id=model, name=(title.strip()[:160] or model) if isinstance(title, str) else model,
            context=context if type(context) is int and 0 < context <= 2**53 - 1 else None,
            tools=tools if isinstance(tools, bool) else None,
        )
    if not models:
        raise RegistryError("В каталоге OpenCode Go нет доступных чат-моделей.")
    return sorted(models.values(), key=lambda item: (item.name.casefold(), item.id))


def test_inference(credential: str, model: str) -> dict:
    """Return only metering data, never the upstream text or response headers."""
    try:
        with httpx.Client(timeout=25, follow_redirects=False, trust_env=False) as client:
            response = client.post(
                OPENCODE_GO_BASE + "/v1/chat/completions",
                headers={"Authorization": f"Bearer {credential}"},
                json={
                    "model": model, "max_tokens": 16,
                    "messages": [{"role": "user", "content": "Reply with OK."}],
                },
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body["choices"][0]["message"], dict):
                raise ValueError()
            usage = body.get("usage") or {}
            return {
                field: value if type(value) is int and value >= 0 else None
                for field, value in {
                    "input_tokens": usage.get("prompt_tokens"),
                    "output_tokens": usage.get("completion_tokens"),
                }.items()
            }
    except (httpx.HTTPError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise RegistryError("Модель не ответила на тестовый запрос. Проверь доступ к модели.") from None


def student_usage(client: httpx.Client, pilot: config.VibeSettings, db: sqlite3.Connection,
                  provider: str) -> list[dict]:
    """Only Cogito-owned key IDs and their local owners may reach the registry UI."""
    students = {
        sha256(row["id"].encode()).hexdigest(): row["username"]
        for row in db.execute("SELECT id, username FROM students")
    }
    result = []
    offset = 0
    while True:
        data = _gateway_json(client, "GET", "/api/governance/virtual-keys", params={
            "metadata_cogito_instance": pilot.instance, "redact_values": True,
            "limit": 100, "offset": offset,
        })
        rows = data.get("virtual_keys") or []
        total = data.get("total_count", len(rows)) if isinstance(rows, list) else None
        if not isinstance(rows, list) or type(total) is not int or (not rows and offset < total):
            raise GatewayError("Invalid virtual key list")
        for key in rows:
            metadata = key.get("metadata") if isinstance(key, dict) else None
            if not isinstance(metadata, dict) or metadata.get("cogito_instance") != pilot.instance:
                continue
            digest = metadata.get("cogito_student")
            if not isinstance(digest, str) or key.get("name") != f"cogito-vibe-{pilot.instance}-{digest[:32]}":
                continue
            for item in key.get("provider_configs") or []:
                if item.get("provider") == provider:
                    result.append({
                        "key_id": key["id"], "student": students.get(digest, "Удалённый пользователь"),
                        "active": bool(key.get("is_active")), "models": item.get("allowed_models") or [],
                    })
        offset += len(rows)
        if offset >= total:
            return result


def remove_gateway_key(client: httpx.Client, instance: str, row: sqlite3.Row) -> None:
    path = "/api/providers/" + quote(row["provider"], safe="") + "/keys"
    key_id = row["gateway_key_id"]
    keys = _gateway_json(client, "GET", path).get("keys") or []
    if not isinstance(keys, list):
        raise GatewayError("Invalid key list")
    key = next((item for item in keys if item.get("id") == key_id), None)
    if key is None:
        return
    if key.get("name") != f"cogito-registry-{instance}":
        raise GatewayError("Provider key ownership changed")
    try:
        client.delete(f"{path}/{quote(key_id, safe='')}").raise_for_status()
    except httpx.HTTPError:
        raise GatewayError("Remote provider key could not be revoked") from None


def gateway_scope(pilot: config.VibeSettings) -> str:
    return json.dumps([pilot.instance, str(pilot.admin_url)])


def applied_models(row: sqlite3.Row | None, pilot: config.VibeSettings | None) -> list[str]:
    if pilot is None or row is None or row["gateway_scope"] != gateway_scope(pilot):
        return []
    return json.loads(row["applied_models"])


def registry_providers(db: sqlite3.Connection, pilot: config.VibeSettings) -> dict[str, config.VibeProvider]:
    providers = dict(pilot.providers)
    for row in db.execute("SELECT * FROM vibe_provider_registry WHERE gateway_key_id IS NOT NULL"):
        name = row["provider"]
        info = connection(db, name)
        if not info.active or info.expired or name in providers:
            continue
        models = applied_models(row, pilot)
        if models:
            providers[name] = config.VibeProvider(
                allowed_models=models, key_ids=[row["gateway_key_id"]],
            )
    return providers


def _gateway_json(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    try:
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        value = response.json()
    except (httpx.HTTPError, ValueError):
        raise GatewayError("Bifrost provider operation failed") from None
    if not isinstance(value, dict):
        raise GatewayError("Invalid Bifrost response")
    return value


def apply_opencode_provider(
    client: httpx.Client, instance: str, credential: str, models: list[str],
    *, provider_id: str = OPENCODE_GO,
) -> str:
    if not re.fullmatch(PROVIDER_ID, provider_id):
        raise RegistryError("Неизвестный идентификатор OpenCode Go.")
    provider_path = f"/api/providers/{provider_id}"
    try:
        existing = client.get(provider_path)
        if existing.status_code == 404:
            _gateway_json(client, "POST", "/api/providers", json={
                "provider": provider_id,
                "network_config": {"base_url": OPENCODE_GO_BASE, "max_retries": 0},
                "custom_provider_config": {"base_provider_type": "openai"},
            })
        else:
            existing.raise_for_status()
            provider = existing.json()
            if not isinstance(provider, dict):
                raise ValueError()
            network = provider.get("network_config") or {}
            custom = provider.get("custom_provider_config") or {}
            if (
                not isinstance(network, dict) or not isinstance(custom, dict)
                or network.get("base_url", "").rstrip("/") != OPENCODE_GO_BASE
                or custom.get("base_provider_type") != "openai"
                or network.get("insecure_skip_verify")
                or network.get("extra_headers")
                or provider.get("proxy_config")
            ):
                raise RegistryError(f"Провайдер {provider_id} уже занят другой конфигурацией Bifrost.")
    except (httpx.HTTPError, ValueError, AttributeError):
        raise GatewayError("Bifrost provider could not be verified") from None

    key_name = f"cogito-registry-{instance}"
    keys_path = f"{provider_path}/keys"
    existing_keys = _gateway_json(client, "GET", keys_path).get("keys") or []
    if not isinstance(existing_keys, list) or not all(isinstance(key, dict) for key in existing_keys):
        raise GatewayError("Invalid Bifrost provider keys")
    matches = [key for key in existing_keys if key.get("name") == key_name]
    if len(matches) > 1:
        raise GatewayError("Duplicate Bifrost provider keys")
    fields = {"name": key_name, "value": credential, "models": models, "weight": 1}
    if matches:
        key_id = matches[0].get("id")
        if not isinstance(key_id, str) or not key_id:
            raise GatewayError("Invalid Bifrost provider key")
        _gateway_json(client, "PUT", f"{keys_path}/{quote(key_id, safe='')}", json=fields)
        return key_id
    created = _gateway_json(client, "POST", keys_path, json=fields)
    key = created.get("key", created)
    key_id = key.get("id") if isinstance(key, dict) else None
    if not isinstance(key_id, str) or not key_id:
        raise GatewayError("Invalid Bifrost provider key")
    return key_id
