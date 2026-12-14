"""Cogito's model catalog and write-only upstream credentials."""

import json
import re
import sqlite3
from urllib.parse import quote

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel

from ego_server import config
from ego_server.vibe_gateway import GatewayError


OPENCODE_GO = "cogito-opencode-go"
OPENCODE_GO_CATALOG = "https://opencode.ai/inference/go/v1/models"
# Bifrost's OpenAI adapter appends /v1/chat/completions.
OPENCODE_GO_BASE = "https://opencode.ai/inference/go/openai"
_MODEL_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,191}")


class RegistryError(Exception):
    """A message safe to show to an administrator."""


class CatalogModel(BaseModel):
    id: str
    name: str
    context: int | None = None


def entry(db: sqlite3.Connection) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM vibe_provider_registry WHERE provider=?", (OPENCODE_GO,)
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
        models[model] = CatalogModel(
            id=model, name=(title.strip()[:160] or model) if isinstance(title, str) else model,
            context=context if type(context) is int and 0 < context <= 2**53 - 1 else None,
        )
    if not models:
        raise RegistryError("В каталоге OpenCode Go нет доступных чат-моделей.")
    return sorted(models.values(), key=lambda item: (item.name.casefold(), item.id))


def gateway_scope(pilot: config.VibeSettings) -> str:
    return json.dumps([pilot.instance, str(pilot.admin_url)])


def applied_models(row: sqlite3.Row | None, pilot: config.VibeSettings | None) -> list[str]:
    if pilot is None or row is None or row["gateway_scope"] != gateway_scope(pilot):
        return []
    return json.loads(row["applied_models"])


def registry_providers(db: sqlite3.Connection, pilot: config.VibeSettings) -> dict[str, config.VibeProvider]:
    row = entry(db)
    models = applied_models(row, pilot)
    if models and row is not None and row["gateway_key_id"] and OPENCODE_GO not in pilot.providers:
        return {
            **pilot.providers,
            OPENCODE_GO: config.VibeProvider(allowed_models=models, key_ids=[row["gateway_key_id"]]),
        }
    return pilot.providers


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
) -> str:
    provider_path = f"/api/providers/{OPENCODE_GO}"
    try:
        existing = client.get(provider_path)
        if existing.status_code == 404:
            _gateway_json(client, "POST", "/api/providers", json={
                "provider": OPENCODE_GO,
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
                raise RegistryError(f"Провайдер {OPENCODE_GO} уже занят другой конфигурацией Bifrost.")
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
