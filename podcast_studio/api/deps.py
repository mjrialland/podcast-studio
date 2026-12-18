"""Application state container and FastAPI dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Cookie, Header, HTTPException, Request, status

from podcast_studio.backends.governor import ResourceGovernor
from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.core.security import verify_session_token
from podcast_studio.db.database import Database
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.hosts.service import HostService
from podcast_studio.orchestration.job_runner import JobRunner
from podcast_studio.tts.base import TTSEngine


@dataclass
class StudioContainer:
    settings: Settings
    db: Database
    repo: StudioRepository
    governor: ResourceGovernor
    backend_manager: BackendManager
    job_runner: JobRunner
    tts_engines: dict[str, TTSEngine]
    host_service: HostService
    extra: dict[str, Any]


def get_container(request: Request) -> StudioContainer:
    return request.app.state.studio


async def require_auth(
    request: Request,
    podcast_session: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
) -> str:
    """Enforce session/Bearer auth when auth_enabled=True."""
    studio = get_container(request)
    if not studio.settings.auth_enabled:
        return "anonymous"

    token = podcast_session
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if token:
        payload = verify_session_token(token, studio.settings.session_secret)
        if payload and payload.get("sub"):
            return str(payload["sub"])

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
    )
