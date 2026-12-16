"""Server-only settings for the tutor and the independent response reviewer."""

import json
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field, PrivateAttr, SecretStr, field_validator, model_validator

from ego_server import model_registry as registry


class ModelSettings(BaseModel):
    _registry_id: str | None = PrivateAttr(default=None)
    base_url: str = ""
    model: str = ""
    api_key: SecretStr = SecretStr("")
    input_usd_per_million: Decimal = Field(default=Decimal("0"), ge=0)
    output_usd_per_million: Decimal = Field(default=Decimal("0"), ge=0)
    max_output_tokens: int = Field(default=1024, ge=128, le=65536)
    json_mode: bool = True

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value):
        from ego_server.service_settings import ConsoleSettings

        return ConsoleSettings.provider_url(value)


class AISettings(BaseModel):
    enabled: bool = False
    main: ModelSettings = Field(default_factory=ModelSettings)
    guard: ModelSettings = Field(default_factory=lambda: ModelSettings(max_output_tokens=256))
    timeout_seconds: float = Field(default=45, ge=1, le=120)
    max_context_tokens: int = Field(default=12000, ge=1024, le=1048576)
    max_reply_tokens: int = Field(default=3000, ge=128, le=65536)
    max_turns: int = Field(default=20, ge=6, le=40)

    @model_validator(mode="before")
    @classmethod
    def migrate_byte_limits(cls, values):
        """Read old SQLite documents and older clients. New token fields always win."""
        if not isinstance(values, dict):
            return values
        data = dict(values)
        for field in ("max_context", "max_reply"):
            old = data.pop(field + "_bytes", None)
            if old is not None and field + "_tokens" not in data:
                if type(old) is not int:
                    raise ValueError("Некорректный прежний лимит")
                # Only a one-time migration estimate. Live requests use tokenization.
                data[field + "_tokens"] = (old + 3) // 4
        return data

    def limited_model(self, model: ModelSettings) -> ModelSettings:
        limit = min(model.max_output_tokens, self.max_reply_tokens)
        return model.model_copy(update={"max_output_tokens": limit})

    @property
    def ready(self) -> bool:
        return self.enabled and all(
            model.base_url.startswith(("https://", "http://")) and model.model
            for model in (self.main, self.guard)
        )


def _cipher():
    from ego_server.service_settings import _cipher as settings_cipher

    try:
        return settings_cipher()
    except (ValueError, TypeError) as exc:
        raise HTTPException(503, "Некорректный ключ шифрования настроек сервера") from exc


def _registry_values(card: registry.ModelCard) -> dict:
    return {
        "base_url": registry.OPENCODE_GO_BASE + "/v1", "model": card.id,
        "input_usd_per_million": str(card.input_price),
        "output_usd_per_million": str(card.output_price),
    }


def public_settings(db) -> dict:
    row = db.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
    settings = AISettings.model_validate_json(row["settings_json"]) if row else AISettings()
    data = settings.model_dump(mode="json")
    for name in ("main", "guard"):
        data[name].pop("api_key", None)
        data[name]["api_key_set"] = bool(row and row[name + "_key"])
        if binding := registry.assigned_model(db, name):
            info, card = binding
            data[name].update(_registry_values(card), api_key_set=not info.expired, registry_provider=info.name)
    return data


def get_settings(db) -> AISettings:
    row = db.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
    settings = AISettings.model_validate_json(row["settings_json"]) if row else AISettings()
    for name in ("main", "guard"):
        if binding := registry.assigned_model(db, name):
            info, card = binding
            model = getattr(settings, name)
            parameters = {**model.model_dump(), **_registry_values(card)}
            try:
                parameters["api_key"] = registry.assigned_credential(db, info)
            except registry.RegistryError as error:
                raise HTTPException(503, str(error)) from None
            resolved = ModelSettings.model_validate(parameters)
            resolved._registry_id = info.credential_id
            setattr(settings, name, resolved)
            continue
        encrypted = row[name + "_key"] if row else None
        if encrypted:
            from cryptography.fernet import InvalidToken

            try:
                getattr(settings, name).api_key = SecretStr(
                    _cipher().decrypt(encrypted.encode()).decode()
                )
            except InvalidToken as exc:
                raise HTTPException(503, "Не удалось расшифровать конфигурацию моделей") from exc
    return settings


def save_settings(db, settings: AISettings) -> dict:
    old = db.execute("SELECT * FROM ai_settings WHERE id = 1").fetchone()
    keys = {}
    previous = AISettings.model_validate_json(old["settings_json"]) if old else AISettings()
    for name in ("main", "guard"):
        model = getattr(settings, name)
        if binding := registry.assigned_model(db, name):
            expected = _registry_values(binding[1])
            if "api_key" in model.model_fields_set or any(
                getattr(model, field) != value
                for field, value in ModelSettings(**expected).model_dump(include=set(expected)).items()
            ):
                raise HTTPException(409, "Выбор модели и цена задаются в реестре моделей.")
            for field in expected:
                setattr(model, field, getattr(getattr(previous, name), field))
        if "api_key" in model.model_fields_set:
            key = model.api_key.get_secret_value()
            keys[name] = _cipher().encrypt(key.encode()).decode() if key else ""
        else:
            keys[name] = old[name + "_key"] if old else ""
            if keys[name] and model.base_url != getattr(previous, name).base_url:
                raise HTTPException(409, "При смене адреса укажи новый ключ или удали сохранённый.")
    config = settings.model_dump(mode="json", exclude={"main": {"api_key"}, "guard": {"api_key"}})
    db.execute(
        """INSERT INTO ai_settings VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET settings_json = excluded.settings_json,
        main_key = excluded.main_key, guard_key = excluded.guard_key""",
        (json.dumps(config), keys["main"], keys["guard"]),
    )
    db.commit()
    return public_settings(db)
