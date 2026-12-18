"""System health, memory telemetry, models, and worker lifecycle endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from podcast_studio.api.deps import StudioContainer, get_container, require_auth

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
async def health(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    snap = studio.governor.snapshot()
    return {
        "status": "ok",
        "port": studio.settings.port,
        "memory": snap.to_dict(),
    }


@router.get("/telemetry", dependencies=[Depends(require_auth)])
async def telemetry(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    snap = studio.governor.snapshot()
    workers = await studio.backend_manager.active_workers_status()
    tts_health = {eid: await eng.health() for eid, eng in studio.tts_engines.items()}
    recent_errors = studio.repo.list_errors(limit=15)
    return {
        "memory": snap.to_dict(),
        "active_workers": workers,
        "tts_engines": tts_health,
        "recent_errors": recent_errors,
        "residency_policy": studio.repo.get_setting(
            "residency_policy", studio.settings.residency_policy
        ),
    }


@router.get("/models", dependencies=[Depends(require_auth)])
async def models_catalog(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    return {
        "gguf_models": studio.backend_manager.list_available_gguf_models(),
        "script_model_options": studio.backend_manager.list_script_model_options(),
    }


@router.post("/workers/unload", dependencies=[Depends(require_auth)])
async def unload_workers(studio: StudioContainer = Depends(get_container)) -> dict[str, str]:
    await studio.backend_manager.stop_all_ephemeral()
    return {"status": "unloaded"}
