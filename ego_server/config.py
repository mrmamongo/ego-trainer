"""Server configuration — env vars with safe development defaults."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


PositiveTokenLimit = Annotated[int, Field(gt=0, le=2**53 - 1)]
ExactGatewaySelector = Annotated[str, Field(pattern=r"^[^*?\s]+$")]
VIBE_INFERENCE_PREFIX = "/vibe/v1"


class VibeProvider(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_models: list[ExactGatewaySelector] = Field(min_length=1)
    key_ids: list[ExactGatewaySelector] = Field(min_length=1)


class VibeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    instance: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    admin_url: AnyHttpUrl
    admin_username: str = Field(pattern=r"^[^:\s]+$")
    admin_password: SecretStr = Field(min_length=1, repr=False)
    base_url: AnyHttpUrl | None = None
    encrypted_provider_keys: bool = False
    providers: dict[ExactGatewaySelector, VibeProvider] = Field(default_factory=dict)
    student_limits: dict[str, PositiveTokenLimit] = Field(default_factory=dict)
    window_hours: int = Field(default=30 * 24, gt=0, le=10 * 365 * 24)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EGO_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    db_path: Path = Path(".ego-server/ego.db")
    # Published VS Code extension (latest.json + cogito-<version>.vsix).
    # Empty means "extension/" next to the database file.
    extension_dir: Path | None = None
    jwt_secret: str = "dev-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8000"]
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "testserver"]
    bind_host: str = "0.0.0.0"
    bind_port: int = 8000
    uvicorn_workers: int = 1
    log_truncated_to: int = 8 * 1024  # 8KB max log per run
    service_name: str = "Ego Trainer"
    registration_enabled: bool = True
    local_auth_enabled: bool = True
    forgejo_enabled: bool = False
    forgejo_url: str = "https://git.born-in-july.ru"
    forgejo_client_id: str = ""
    forgejo_client_secret: str = Field(default="", repr=False)
    public_url: str = ""
    check_timeout_seconds: float = 5
    max_code_chars: int = 100000
    ai_enabled: bool = False
    ai_base_url: str = ""
    ai_model: str = ""
    ai_api_key: str = Field(default="", repr=False)
    settings_encryption_key: str = Field(default="", repr=False)
    vibe: VibeSettings | None = Field(default=None, repr=False)
    mcp_enabled: bool = False
    mcp_forgejo_client_id: str = ""
    mcp_forgejo_client_secret: str = Field(default="", repr=False)
    mcp_signing_key: str = Field(default="", repr=False)
    mcp_storage_path: Path = Path(".ego-server/mcp-auth")
    collab_enabled: bool = False
    collab_snapshot_interval_seconds: float = 30.0
    collab_max_room_text_bytes: int = 1_000_000


_INSECURE_JWT_SECRETS = {
    "",
    "change-me-in-production",
    "dev-secret-change-in-production",
}


def vibe_base_url(pilot: VibeSettings, public_url: str) -> str:
    if pilot.base_url is not None:
        return str(pilot.base_url).rstrip("/")

    from ego_server.forgejo import _base_url

    try:
        origin = _base_url(public_url)
    except ValueError as exc:
        raise RuntimeError(
            "Set EGO_PUBLIC_URL to the Cogito origin for same-origin Vibe access"
        ) from exc
    return f"{origin}{VIBE_INFERENCE_PREFIX}"


def validate_runtime_settings(config: Settings) -> None:
    """Reject development-only settings when running in production mode."""
    if not config.local_auth_enabled and not config.forgejo_enabled:
        raise RuntimeError("Enable Forgejo before disabling local authentication")
    if config.vibe is not None:
        admin_url, base_url = config.vibe.admin_url, config.vibe.base_url
        if admin_url.path not in {"", "/"}:
            raise RuntimeError("EGO_VIBE admin_url must be the Bifrost origin")
        if any(
            url.username or url.password or url.query or url.fragment
            for url in (admin_url, base_url)
            if url is not None
        ):
            raise RuntimeError(
                "EGO_VIBE URLs must not contain credentials, query strings or fragments"
            )
        inference_url = vibe_base_url(config.vibe, config.public_url)
        if config.environment == "production" and not inference_url.startswith("https://"):
            raise RuntimeError("The public Vibe URL must use HTTPS in production")
    if config.mcp_enabled:
        if not config.forgejo_enabled:
            raise RuntimeError("MCP requires the existing Forgejo account integration")
        if not config.mcp_forgejo_client_id or not config.mcp_forgejo_client_secret:
            raise RuntimeError("MCP requires its own Forgejo OAuth application credentials")
        if config.mcp_forgejo_client_id == config.forgejo_client_id:
            raise RuntimeError("MCP and browser login must use separate Forgejo OAuth applications")
        if len(config.mcp_signing_key) < 43:
            raise RuntimeError("EGO_MCP_SIGNING_KEY must contain at least 43 random characters")
        if config.mcp_signing_key in {config.jwt_secret, config.mcp_forgejo_client_secret}:
            raise RuntimeError("MCP signing key must be separate from existing secrets")
    if config.forgejo_enabled:
        from ego_server.forgejo import _base_url

        if not config.forgejo_client_id or not config.forgejo_client_secret:
            raise RuntimeError("Forgejo login requires a client ID and client secret")
        _base_url(config.forgejo_url)
        _base_url(config.public_url)
        if config.environment == "production" and not all(
            url.startswith("https://") for url in (config.forgejo_url, config.public_url)
        ):
            raise RuntimeError("Forgejo and public URLs must use HTTPS in production")
    if config.environment != "production":
        return
    if config.jwt_secret in _INSECURE_JWT_SECRETS or len(config.jwt_secret) < 32:
        raise RuntimeError(
            "EGO_JWT_SECRET must be a non-default secret of at least 32 characters "
            "when EGO_ENVIRONMENT=production"
        )
    if not config.allowed_hosts or "*" in config.allowed_hosts:
        raise RuntimeError("EGO_ALLOWED_HOSTS must contain explicit hosts in production")
    if "*" in config.cors_origins:
        raise RuntimeError("EGO_CORS_ORIGINS must contain explicit origins in production")


settings = Settings()
