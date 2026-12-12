"""Student-owned API keys for approved accounts in the vibe coding pilot."""

import re

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ego_server import config
from ego_server.deps import CurrentUser
from ego_server.vibe_gateway import GatewayError, StudentKeys, open_management_client


router = APIRouter()


class VibeAccess(BaseModel):
    enabled: bool = False
    granted: bool = False
    has_key: bool = False
    base_url: str | None = None
    models: list[str] = Field(default_factory=list)
    token_limit: int | None = None
    tokens_used: int | None = None
    window_hours: int | None = None


class VibeKey(BaseModel):
    api_key: str = Field(repr=False)


def _token_limit(pilot: config.VibeSettings, user: dict) -> int | None:
    return pilot.student_limits.get(user["sub"]) if user["role"] == "student" else None


@router.get("/access", response_model=VibeAccess)
def access(user: CurrentUser, response: Response) -> VibeAccess:
    response.headers["Cache-Control"] = "no-store"
    pilot = config.settings.vibe
    if pilot is None:
        return VibeAccess()
    limit = _token_limit(pilot, user)
    if limit is None:
        return VibeAccess(enabled=True)

    try:
        with open_management_client(pilot) as client:
            key = StudentKeys(client, pilot, user["sub"]).find()
    except GatewayError:
        raise HTTPException(503, "Шлюз моделей временно недоступен") from None

    base_url = config.vibe_base_url(pilot, config.settings.public_url)
    if key is None:
        return VibeAccess(
            enabled=True,
            granted=True,
            base_url=base_url,
            models=[
                f"{name}/{model}"
                for name, provider in pilot.providers.items()
                for model in provider.allowed_models
            ],
            token_limit=limit,
            tokens_used=0,
            window_hours=pilot.window_hours,
        )
    if not key.is_active:
        return VibeAccess(enabled=True)

    rate = key.rate_limit
    window = (
        re.fullmatch(r"(\d+)h(?:0m(?:0s)?)?", rate.token_reset_duration or "") if rate else None
    )
    return VibeAccess(
        enabled=True,
        granted=True,
        has_key=True,
        base_url=base_url,
        models=[
            f"{provider.provider}/{model}"
            for provider in key.provider_configs or []
            for model in provider.allowed_models or []
        ],
        token_limit=rate.token_max_limit if rate else None,
        tokens_used=rate.token_current_usage if rate else None,
        window_hours=int(window[1]) if window else None,
    )


@router.post("/key", response_model=VibeKey)
def reveal_key(user: CurrentUser, response: Response) -> VibeKey:
    response.headers["Cache-Control"] = "no-store"
    pilot = config.settings.vibe
    if pilot is None:
        raise HTTPException(404, "Раздел пока недоступен")
    limit = _token_limit(pilot, user)
    if limit is None:
        raise HTTPException(403, "Для этой учётной записи доступ не выдан")

    try:
        with open_management_client(pilot) as client:
            key = StudentKeys(client, pilot, user["sub"]).get_or_create(limit)
    except GatewayError:
        raise HTTPException(503, "Шлюз моделей временно недоступен") from None

    if not key.is_active:
        raise HTTPException(403, "Ключ отключён")
    if not key.value.startswith("sk-bf-") or "*" in key.value:
        raise HTTPException(503, "Шлюз не вернул действующий ключ")
    return VibeKey(api_key=key.value)
