"""Bifrost's management API for Cogito-owned virtual keys."""

from base64 import b64encode
from datetime import datetime
from hashlib import sha256
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ego_server.config import VibeProvider, VibeSettings


_KEYS = "/api/governance/virtual-keys"


class GatewayError(Exception):
    """Upstream failure. Never surface the gateway response to a student."""


class _DuplicateKey(GatewayError):
    pass


class KeyRateLimit(BaseModel):
    token_current_usage: int | None = None
    token_max_limit: int | None = None
    token_reset_duration: str | None = None
    token_last_reset: datetime | None = None
    request_max_limit: int | None = None
    request_reset_duration: str | None = None


class KeyProvider(BaseModel):
    id: int | None = None
    provider: str
    allowed_models: list[str] | None = None
    blacklisted_models: list[str] | None = None
    weight: float | None = None


class VirtualKey(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    id: str
    name: str
    is_active: bool
    value: str = Field(default="", repr=False)
    metadata: dict[str, str] | None = None
    rate_limit: KeyRateLimit | None = None
    provider_configs: list[KeyProvider] | None = None


def configured_models(config: VibeSettings) -> list[str]:
    return [
        f"{name}/{model}" for name, provider in config.providers.items()
        for model in provider.allowed_models
    ]


def key_models(key: VirtualKey) -> list[str]:
    return [
        f"{item.provider}/{model}" for item in key.provider_configs or []
        for model in item.allowed_models or [] if model not in (item.blacklisted_models or [])
    ]


def open_management_client(config: VibeSettings) -> httpx.Client:
    credentials = f"{config.admin_username}:{config.admin_password.get_secret_value()}"
    token = b64encode(credentials.encode()).decode("ascii")
    return httpx.Client(
        base_url=str(config.admin_url),
        headers={"Authorization": f"Bearer {token}"},
        timeout=5.0,
        trust_env=False,
    )


def management_status(pilot: VibeSettings | None) -> str:
    """Verify access to the management API without provisioning a key or calling a model."""
    if pilot is None:
        return "unconfigured"
    try:
        with open_management_client(pilot) as client:
            response = client.get(
                _KEYS,
                params={"metadata_cogito_instance": pilot.instance, "redact_values": True, "limit": 1},
                timeout=2.0,
            )
            if response.status_code in (401, 403):
                return "denied"
            if response.status_code != 200:
                return "unavailable"
            data = response.json()
    except httpx.TimeoutException:
        return "timeout"
    except httpx.HTTPError:
        return "unavailable"
    except ValueError:
        return "invalid_response"
    if isinstance(data, dict) and (
        isinstance(data.get("virtual_keys"), list)
        or (data.get("virtual_keys") is None and data.get("total_count") == 0)
    ):
        return "available"
    return "invalid_response"


def revoke_student_key(pilot: VibeSettings, student_id: str) -> None:
    """Deactivate an existing virtual key without provisioning one for an unserved student."""
    with open_management_client(pilot) as client:
        keys = StudentKeys(client, pilot, student_id)
        key = keys.save_access(enabled=False, token_limit=None, providers={})
    if key is not None and key.is_active:
        raise GatewayError("Virtual key was not disabled")


class StudentKeys:
    def __init__(self, client: httpx.Client, config: VibeSettings, student_id: str) -> None:
        self.client = client
        self.config = config
        digest = sha256(student_id.encode()).hexdigest()
        self.name = f"cogito-vibe-{config.instance}-{digest[:32]}"
        self.metadata = {"cogito_instance": config.instance, "cogito_student": digest}

    def find(self) -> VirtualKey | None:
        result = self._request(
            "GET",
            _KEYS,
            params={
                "search": self.name,
                "redact_values": True,
                "limit": 2,
                **{f"metadata_{name}": value for name, value in self.metadata.items()},
            },
        )
        rows = result.get("virtual_keys")
        if rows is None and result.get("total_count") == 0:
            return None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise GatewayError("Invalid virtual key list")
        matches = [row for row in rows if row.get("name") == self.name]
        if len(matches) > 1:
            raise GatewayError("Duplicate virtual keys")
        return self._owned(matches[0]) if matches else None

    def _create(self, fields: dict) -> VirtualKey:
        result = self._request(
            "POST", _KEYS, json={"name": self.name, "metadata": self.metadata, **fields}
        )
        return self._owned(result.get("virtual_key"))

    def _access_fields(
        self, token_limit: int, providers: dict[str, VibeProvider], key: VirtualKey | None = None,
        *, window_hours: int | None = None,
    ) -> dict:
        existing = {item.provider: item for item in (key.provider_configs or [])} if key else {}
        provider_configs = []
        for name, provider in providers.items():
            item = {"provider": name, **provider.model_dump()}
            if previous := existing.get(name):
                item.update(previous.model_dump(
                    include={"id", "blacklisted_models", "weight"}, exclude_none=True,
                ))
            provider_configs.append(item)
        rate = key.rate_limit if key else None
        duration = rate.token_reset_duration if rate else None
        if window_hours is not None:
            duration = f"{window_hours}h"
        request_limits = rate.model_dump(
            include={"request_max_limit", "request_reset_duration"}, exclude_none=True,
        ) if rate else {}
        return {
            "allow_all_providers": False,
            "provider_configs": provider_configs,
            "rate_limit": {
                **request_limits,
                "token_max_limit": token_limit,
                "token_reset_duration": duration or f"{self.config.window_hours}h",
            },
        }

    def get_or_create(self, token_limit: int | None) -> VirtualKey | None:
        key = self.find()
        if key is not None:
            return self._get(key.id)
        if token_limit is None:
            return None
        try:
            return self._create({
                "is_active": True,
                **self._access_fields(token_limit, self.config.providers),
            })
        except _DuplicateKey:
            # Bifrost enforces unique names. Concurrent requests can claim the
            # same key but cannot provision a second quota for the same account.
            key = self.find()
            if key is None:
                raise GatewayError("Virtual key could not be reconciled") from None
            return self._get(key.id)

    def save_access(
        self, *, enabled: bool, token_limit: int | None, providers: dict[str, VibeProvider],
        window_hours: int | None = None,
    ) -> VirtualKey | None:
        key = self.find()
        if key is None:
            if token_limit is None:
                return None
            # Persist explicit denial even for an environment grant that has never issued a key.
            try:
                return self._create({
                    "is_active": enabled,
                    **self._access_fields(token_limit, providers, window_hours=window_hours),
                })
            except _DuplicateKey:
                key = self.find()
                if key is None:
                    raise GatewayError("Virtual key could not be reconciled") from None

        fields: dict = {"is_active": enabled}
        if enabled:
            if token_limit is None:
                raise GatewayError("Token limit is required")
            fields.update(self._access_fields(token_limit, providers, key, window_hours=window_hours))
        # Keep the existing key and accounting window. A disable changes only its active flag.
        result = self._request("PUT", f"{_KEYS}/{quote(key.id, safe='')}", json=fields)
        updated = self._owned(result.get("virtual_key"))
        if updated.id != key.id or updated.is_active != enabled:
            raise GatewayError("Virtual key update was not confirmed")
        return updated

    def rotate(self, key: VirtualKey) -> VirtualKey:
        """Invalidate the copied value in-place while keeping the accounting record."""
        self._request("POST", f"{_KEYS}/{quote(key.id, safe='')}/rotate")
        current = self.find()
        if current is None or current.id != key.id or current.is_active != key.is_active:
            raise GatewayError("Virtual key rotation was not confirmed")
        return current

    def _get(self, key_id: str) -> VirtualKey:
        result = self._request("GET", f"{_KEYS}/{quote(key_id, safe='')}")
        return self._owned(result.get("virtual_key"))

    def _owned(self, raw: object) -> VirtualKey:
        try:
            key = VirtualKey.model_validate(raw)
        except ValidationError:
            raise GatewayError("Invalid virtual key response") from None
        if (
            key.name != self.name
            or not key.metadata
            or any(key.metadata.get(name) != value for name, value in self.metadata.items())
        ):
            raise GatewayError("Unexpected virtual key ownership")
        return key

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self.client.request(method, path, **kwargs)
            if response.status_code == 409 and method == "POST":
                raise _DuplicateKey
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError):
            raise GatewayError("Bifrost management request failed") from None
        if not isinstance(result, dict):
            raise GatewayError("Invalid Bifrost management response")
        return result
