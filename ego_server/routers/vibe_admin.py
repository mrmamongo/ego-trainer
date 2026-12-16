"""Administrator controls for a student's Cogito agent and gateway key."""

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ego_server import accounts, config
from ego_server.admin_audit import audit
from ego_server.deps import CurrentUser, DbDep, require_role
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
    has_key: bool = False
    reset_at: datetime | None = None
    suspended: bool = False


class ModelAccessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    models: list[config.ExactGatewaySelector] = Field(default_factory=list, max_length=512)
    token_limit: config.PositiveTokenLimit | None = None
    window_hours: int | None = Field(default=None, ge=1, le=10 * 365 * 24)


def _require_student(db: DbDep, student_id: str) -> None:
    if db.execute(
        "SELECT 1 FROM students WHERE id=? AND role='student'", (student_id,)
    ).fetchone() is None:
        raise HTTPException(404, "Ученик не найден")


def _snapshot(
    pilot: config.VibeSettings, student_id: str, key: VirtualKey | None, db: DbDep,
) -> ModelAccess:
    available = pilot.model_copy(update={"providers": registry_providers(db, pilot)})
    options = configured_models(available)
    suspended = accounts.key_access_suspended(db, student_id)
    if key is None:
        limit = pilot.student_limits.get(student_id) if pilot.providers and not suspended else None
        return ModelAccess(
            configured=True, enabled=limit is not None, suspended=suspended,
            models=configured_models(pilot) if limit else [],
            model_options=options, token_limit=limit, window=f"{pilot.window_hours}h",
        )
    rate = key.rate_limit
    reset_at = None
    if rate and rate.token_last_reset:
        hours = re.fullmatch(r"(\d{1,5})h(?:0m(?:0s)?)?", rate.token_reset_duration or "")
        if hours and rate.token_last_reset.year > 1:
            reset_at = rate.token_last_reset + timedelta(hours=int(hours[1]))
    return ModelAccess(
        configured=True,
        enabled=key.is_active and not suspended,
        has_key=True,
        suspended=suspended,
        reset_at=reset_at,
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
    return _snapshot(pilot, student_id, key, db)


@router.put("/students/{student_id}/access", response_model=ModelAccess)
def set_access(student_id: str, body: ModelAccessUpdate, db: DbDep, user: CurrentUser) -> ModelAccess:
    pilot = config.settings.vibe
    if pilot is None:
        raise HTTPException(503, "Bifrost не настроен")

    with db:
        db.execute("BEGIN IMMEDIATE")
        _require_student(db, student_id)
        return _change_access(pilot, db, student_id, body, user["sub"])


def _change_access(
    pilot: config.VibeSettings, db: DbDep, student_id: str, body: ModelAccessUpdate, actor: str,
) -> ModelAccess:
    if body.enabled:
        try:
            accounts.ensure_active(db, student_id)
        except HTTPException:
            raise HTTPException(409, "Сначала восстанови учётную запись") from None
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
            keys = StudentKeys(client, pilot, student_id)
            if body.enabled and accounts.key_access_suspended(db, student_id):
                # Do not let a copied pre-suspension credential work again.
                previous = keys.find()
                if previous is not None:
                    keys.rotate(previous)
            key = keys.save_access(
                enabled=body.enabled, token_limit=token_limit, providers=providers,
                window_hours=body.window_hours,
            )
    except GatewayError:
        raise HTTPException(503, "Не удалось обновить доступ в Bifrost") from None
    if body.enabled:
        accounts.clear_key_suspension(db, student_id)
    else:
        accounts.suspend_key(db, student_id, "revoked")
    audit(db, actor, "Изменён доступ" if body.enabled else "Доступ приостановлен",
          "Ключ Pi", student_id, body.model_dump())
    return _snapshot(pilot, student_id, key, db)


@router.post("/students/{student_id}/key/{action}", response_model=ModelAccess)
def change_key(student_id: str, action: str, db: DbDep, user: CurrentUser) -> ModelAccess:
    if action not in {"rotate", "revoke"}:
        raise HTTPException(404, "Действие не найдено")
    pilot = config.settings.vibe
    if pilot is None:
        raise HTTPException(503, "Bifrost не настроен")
    with db:
        db.execute("BEGIN IMMEDIATE")
        _require_student(db, student_id)
        try:
            with open_management_client(pilot) as client:
                keys = StudentKeys(client, pilot, student_id)
                if action == "revoke":
                    key = keys.save_access(enabled=False, token_limit=None, providers={})
                    accounts.suspend_key(db, student_id, "revoked")
                else:
                    key = keys.find()
                if key is None:
                    raise HTTPException(409, "У ученика ещё нет ключа")
                key = keys.rotate(key)
        except GatewayError:
            if action == "revoke":
                accounts.suspend_key(db, student_id, "failed")
                audit(db, user["sub"], "Отзыв требует проверки", "Ключ Pi", student_id)
                db.commit()
            raise HTTPException(503, "Bifrost не подтвердил операцию. Проверь состояние ключа.") from None
        audit(db, user["sub"], "Отозван" if action == "revoke" else "Перевыпущен",
              "Ключ Pi", student_id)
        return _snapshot(pilot, student_id, key, db)


@router.get("/students/{student_id}/behavior", response_model=AgentPolicy)
def get_behavior(student_id: str, db: DbDep) -> AgentPolicy:
    _require_student(db, student_id)
    return get_agent_policy(db, student_id)


@router.put("/students/{student_id}/behavior", response_model=AgentPolicy)
def set_behavior(student_id: str, body: AgentPolicy, db: DbDep, user: CurrentUser) -> AgentPolicy:
    _require_student(db, student_id)
    audit(db, user["sub"], "Настройки Pi", "Пользователь", student_id)
    save_agent_policy(db, student_id, body)
    return body
