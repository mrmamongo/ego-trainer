"""Administrator controls for a student's Cogito agent and gateway key."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ego_server import config
from ego_server.deps import DbDep, require_role
from ego_server.model_registry import registry_providers
from ego_server.vibe_gateway import (
    GatewayError,
    StudentKeys,
    VirtualKey,
    configured_models,
    key_models,
    open_management_client,
)
from ego_server.vibe_policy import AgentPolicy, get_agent_policy, save_agent_policy


router = APIRouter(dependencies=[Depends(require_role("admin"))])


class ModelAccess(BaseModel):
    configured: bool = False
    enabled: bool = False
    models: list[str] = Field(default_factory=list)
    model_options: list[str] = Field(default_factory=list)
    token_limit: int | None = None
    tokens_used: int | None = None
    window: str | None = None


class ModelAccessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    models: list[config.ExactGatewaySelector] = Field(default_factory=list, max_length=512)
    token_limit: config.PositiveTokenLimit | None = None


def _require_student(db: DbDep, student_id: str) -> None:
    if db.execute(
        "SELECT 1 FROM students WHERE id=? AND role='student'", (student_id,)
    ).fetchone() is None:
        raise HTTPException(404, "Ученик не найден")


def _snapshot(
    pilot: config.VibeSettings, limit: int | None, key: VirtualKey | None, db: DbDep,
) -> ModelAccess:
    available = pilot.model_copy(update={"providers": registry_providers(db, pilot)})
    options = configured_models(available)
    if key is None:
        return ModelAccess(
            configured=True, enabled=limit is not None, models=configured_models(pilot) if limit else [],
            model_options=options, token_limit=limit, window=f"{pilot.window_hours}h",
        )
    rate = key.rate_limit
    return ModelAccess(
        configured=True,
        enabled=key.is_active,
        models=key_models(key),
        model_options=options,
        token_limit=rate.token_max_limit if rate else None,
        tokens_used=rate.token_current_usage if rate else None,
        window=rate.token_reset_duration if rate else None,
    )


@router.get("/students/{student_id}/access", response_model=ModelAccess)
def get_access(student_id: str, db: DbDep) -> ModelAccess:
    _require_student(db, student_id)
    pilot = config.settings.vibe
    if pilot is None:
        return ModelAccess()
    try:
        with open_management_client(pilot) as client:
            key = StudentKeys(client, pilot, student_id).find()
    except GatewayError:
        raise HTTPException(503, "Шлюз моделей временно недоступен") from None
    return _snapshot(pilot, pilot.student_limits.get(student_id) if pilot.providers else None, key, db)


@router.put("/students/{student_id}/access", response_model=ModelAccess)
def set_access(student_id: str, body: ModelAccessUpdate, db: DbDep) -> ModelAccess:
    _require_student(db, student_id)
    pilot = config.settings.vibe
    if pilot is None:
        raise HTTPException(503, "Bifrost не настроен")

    if body.enabled:
        selected = set(body.models)
        available = pilot.model_copy(update={"providers": registry_providers(db, pilot)})
        if not selected or not selected <= set(configured_models(available)) or body.token_limit is None:
            raise HTTPException(422, "Выбери разрешённые модели и укажи общий лимит токенов")
        providers = {}
        for name, provider in available.providers.items():
            models = [model for model in provider.allowed_models if f"{name}/{model}" in selected]
            if models:
                providers[name] = provider.model_copy(update={"allowed_models": models})
        token_limit = body.token_limit
    else:
        providers = pilot.providers
        token_limit = pilot.student_limits.get(student_id) if pilot.providers else None

    try:
        with open_management_client(pilot) as client:
            key = StudentKeys(client, pilot, student_id).save_access(
                enabled=body.enabled, token_limit=token_limit, providers=providers,
            )
    except GatewayError:
        raise HTTPException(503, "Не удалось обновить доступ в Bifrost") from None
    return _snapshot(pilot, None, key, db)


@router.get("/students/{student_id}/behavior", response_model=AgentPolicy)
def get_behavior(student_id: str, db: DbDep) -> AgentPolicy:
    _require_student(db, student_id)
    return get_agent_policy(db, student_id)


@router.put("/students/{student_id}/behavior", response_model=AgentPolicy)
def set_behavior(student_id: str, body: AgentPolicy, db: DbDep) -> AgentPolicy:
    _require_student(db, student_id)
    save_agent_policy(db, student_id, body)
    return body
