"""Bifrost's management API for Cogito-owned virtual keys."""

from base64 import b64encode
from hashlib import sha256
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ego_server.config import VibeSettings


_KEYS = "/api/governance/virtual-keys"


class GatewayError(Exception):
    """Upstream failure. Never surface the gateway response to a student."""


class _DuplicateKey(GatewayError):
    pass


class KeyRateLimit(BaseModel):
    token_current_usage: int | None = None
    token_max_limit: int | None = None
    token_reset_duration: str | None = None


class KeyProvider(BaseModel):
    provider: str
    allowed_models: list[str] | None = None


class VirtualKey(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    id: str
    name: str
    is_active: bool
    value: str = Field(default="", repr=False)
    metadata: dict[str, str] | None = None
    rate_limit: KeyRateLimit | None = None
    provider_configs: list[KeyProvider] | None = None


def open_management_client(config: VibeSettings) -> httpx.Client:
    credentials = f"{config.admin_username}:{config.admin_password.get_secret_value()}"
    token = b64encode(credentials.encode()).decode("ascii")
    return httpx.Client(
        base_url=str(config.admin_url),
        headers={"Authorization": f"Bearer {token}"},
        timeout=5.0,
        trust_env=False,
    )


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

    def get_or_create(self, token_limit: int) -> VirtualKey:
        key = self.find()
        if key is not None:
            return self._get(key.id)
        try:
            result = self._request(
                "POST",
                _KEYS,
                json={
                    "name": self.name,
                    "is_active": True,
                    "metadata": self.metadata,
                    "provider_configs": [
                        {"provider": name, **provider.model_dump()}
                        for name, provider in self.config.providers.items()
                    ],
                    "rate_limit": {
                        "token_max_limit": token_limit,
                        "token_reset_duration": f"{self.config.window_hours}h",
                    },
                },
            )
        except _DuplicateKey:
            # Bifrost enforces unique names. Concurrent requests can claim the
            # same key but cannot provision a second quota for the same account.
            key = self.find()
            if key is None:
                raise GatewayError("Virtual key could not be reconciled") from None
            return self._get(key.id)
        return self._owned(result.get("virtual_key"))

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
