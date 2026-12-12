"""Public entry points for Cogito clients."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import AnyHttpUrl, BaseModel

from ego_server import config
from ego_server.docs_mcp import DOCS_MCP_PATH
from ego_server.forgejo import _base_url


router = APIRouter()


class EgoDiscovery(BaseModel):
    version: Literal[1] = 1
    api: str
    student: str
    panel: str
    ide: str
    auth_providers: str
    extension_latest: str
    extension_download: str
    vibe: str | None
    mcp_docs: str | None


def _public_origin(settings: config.Settings) -> AnyHttpUrl | None:
    if not settings.public_url:
        return None
    try:
        origin = AnyHttpUrl(_base_url(settings.public_url))
        if origin.query is not None or origin.fragment is not None:
            raise ValueError("The public URL must be an origin")
        if settings.environment == "production" and origin.scheme != "https":
            raise ValueError("The public URL must use HTTPS in production")
    except ValueError:
        raise HTTPException(
            503, "Публичный адрес Cogito настроен неверно", headers={"Cache-Control": "no-store"}
        ) from None
    return origin


def _vibe_entrypoint(
    pilot: config.VibeSettings | None, origin: AnyHttpUrl | None, prefix: str
) -> str | None:
    if pilot is None:
        return None
    gateway = pilot.base_url
    if gateway is None:
        return prefix + config.VIBE_INFERENCE_PREFIX
    if origin and (gateway.scheme, gateway.host, gateway.port) == (
        origin.scheme, origin.host, origin.port
    ):
        return str(gateway).rstrip("/")
    return None


@router.get("/.well-known/ego", response_model=EgoDiscovery)
def discover_ego(response: Response) -> EgoDiscovery:
    settings = config.settings
    origin = _public_origin(settings)
    prefix = str(origin).rstrip("/") if origin else ""
    response.headers["Cache-Control"] = "no-store"
    return EgoDiscovery(
        api=prefix or "/",
        student=prefix + "/student",
        panel=prefix + "/panel",
        ide=prefix + "/ide",
        auth_providers=prefix + "/auth/providers",
        extension_latest=prefix + "/extension/latest",
        extension_download=prefix + "/extension/download",
        vibe=_vibe_entrypoint(settings.vibe, origin, prefix),
        mcp_docs=prefix + DOCS_MCP_PATH,
    )
