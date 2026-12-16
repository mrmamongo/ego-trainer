"""Student-owned API keys for approved accounts in the vibe coding pilot."""

import re

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ego_server import accounts, config
from ego_server.deps import CurrentUser, DbDep
from ego_server.model_registry import registry_providers
from ego_server.vibe_gateway import (
    GatewayError, StudentKeys, configured_models, key_models, open_management_client,
)
from ego_server.vibe_policy import AgentPolicy, get_agent_policy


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
    agent_policy: AgentPolicy = Field(default_factory=AgentPolicy)


class VibeKey(BaseModel):
    api_key: str = Field(repr=False)


@router.get("/access", response_model=VibeAccess)
def access(user: CurrentUser, db: DbDep, response: Response) -> VibeAccess:
    response.headers["Cache-Control"] = "no-store"
    pilot = config.settings.vibe
    if user["role"] != "student":
        return VibeAccess(enabled=pilot is not None)
    policy = get_agent_policy(db, user["sub"])
    if pilot is None:
        return VibeAccess(agent_policy=policy)
    if accounts.key_access_suspended(db, user["sub"]):
        return VibeAccess(enabled=True, agent_policy=policy)
    limit = pilot.student_limits.get(user["sub"]) if pilot.providers else None

    try:
        with open_management_client(pilot) as client:
            key = StudentKeys(client, pilot, user["sub"]).find()
    except GatewayError:
        raise HTTPException(503, "Шлюз моделей временно недоступен") from None

    if key is None:
        if limit is None:
            return VibeAccess(enabled=True, agent_policy=policy)
        return VibeAccess(
            enabled=True,
            granted=True,
            base_url=config.vibe_base_url(pilot, config.settings.public_url),
            models=configured_models(pilot),
            token_limit=limit,
            tokens_used=0,
            window_hours=pilot.window_hours,
            agent_policy=policy,
        )
    if not key.is_active:
        return VibeAccess(enabled=True, agent_policy=policy)

    providers = registry_providers(db, pilot)
    available = {
        f"{name}/{model}" for name, provider in providers.items() for model in provider.allowed_models
    }
    offered = [model for model in key_models(key) if model in available]
    rate = key.rate_limit
    window = (
        re.fullmatch(r"(\d+)h(?:0m(?:0s)?)?", rate.token_reset_duration or "") if rate else None
    )
    return VibeAccess(
        enabled=True,
        granted=bool(offered),
        has_key=True,
        base_url=config.vibe_base_url(pilot, config.settings.public_url),
        models=offered,
        token_limit=rate.token_max_limit if rate else None,
        tokens_used=rate.token_current_usage if rate else None,
        window_hours=int(window[1]) if window else None,
        agent_policy=policy,
    )


@router.post("/key", response_model=VibeKey)
def reveal_key(user: CurrentUser, db: DbDep, response: Response) -> VibeKey:
    response.headers["Cache-Control"] = "no-store"
    pilot = config.settings.vibe
    if pilot is None:
        raise HTTPException(404, "Раздел пока недоступен")
    try:
        # A concurrent suspension must not finish between this check and the grant.
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = accounts.authenticated_user(db, user)
            if current["role"] != "student" or accounts.key_access_suspended(db, user["sub"]):
                raise HTTPException(403, "Для этой учётной записи доступ не выдан")
            limit = pilot.student_limits.get(user["sub"]) if pilot.providers else None
            with open_management_client(pilot) as client:
                key = StudentKeys(client, pilot, user["sub"]).get_or_create(limit)
    except GatewayError:
        raise HTTPException(503, "Шлюз моделей временно недоступен") from None

    if key is None:
        raise HTTPException(403, "Для этой учётной записи доступ не выдан")
    if not key.is_active:
        raise HTTPException(403, "Ключ отключён")
    if not key.value.startswith("sk-bf-") or "*" in key.value:
        raise HTTPException(503, "Шлюз не вернул действующий ключ")
    return VibeKey(api_key=key.value)
