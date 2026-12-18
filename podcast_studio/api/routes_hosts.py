"""Host Library and Voice Casting endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from podcast_studio.api.deps import StudioContainer, get_container, require_auth
from podcast_studio.core.security import safe_resolve_child

router = APIRouter(prefix="/api/hosts", tags=["hosts"], dependencies=[Depends(require_auth)])


class HostPayload(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=60)
    description: str = ""
    personality: str = ""
    background: str = ""
    speaking_style: str = ""
    humor_style: str = ""
    habits: str = ""
    opinions: str = ""
    tts_engine: str = "orpheus"
    voice_id: str = "tara"
    preferred_emotion: str = "conversational"
    pronunciation_dict: dict[str, str] = Field(default_factory=dict)
    avatar_color: str = "#6366f1"


class VoiceCastRequest(BaseModel):
    tts_engine: str = "orpheus"
    voice_id: str
    sample_text: str | None = None
    tag: str = ""
    emotion: str = "conversational"
    backend: str = "vulkan"


class HostAuditionRequest(BaseModel):
    sample_text: str | None = None
    backend: str = "vulkan"


@router.get("")
async def list_hosts(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    return {"hosts": studio.host_service.list_hosts()}


@router.post("")
async def create_host(body: HostPayload, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    host = studio.host_service.create_or_update_host(body.model_dump())
    return {"host": host}


@router.put("/{host_id}")
async def update_host(
    host_id: str,
    body: HostPayload,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    existing = studio.host_service.get_host(host_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Host not found")
    host = studio.host_service.create_or_update_host(body.model_dump(), host_id=host_id)
    return {"host": host}


@router.delete("/{host_id}")
async def delete_host(host_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    ok = studio.host_service.delete_host(host_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Host not found")
    return {"deleted": True, "host_id": host_id}


@router.get("/voices/available")
async def available_voices(
    engine: str | None = None,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    voices = studio.host_service.list_available_voices(engine_id=engine)
    tags: dict[str, list[str]] = {eid: eng.supported_tags() for eid, eng in studio.tts_engines.items()}
    return {"voices": voices, "supported_tags": tags}


@router.post("/voices/cast")
async def cast_voice_sample(
    body: VoiceCastRequest,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    """Generate and save a WAV voice sample for casting a voice."""
    job = await studio.job_runner.enqueue(
        "voice_cast",
        payload=body.model_dump(),
    )
    return {"job": job}


@router.post("/voices/cast-all")
async def cast_all_voices(
    tts_engine: str = "orpheus",
    backend: str = "vulkan",
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    """Queue a background job that generates casting WAV clips for all built-in voices."""
    job = await studio.job_runner.enqueue(
        "voice_cast_all",
        payload={"tts_engine": tts_engine, "backend": backend},
    )
    return {"job": job}


@router.post("/{host_id}/audition")
async def audition_host(
    host_id: str,
    body: HostAuditionRequest,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    if not studio.host_service.get_host(host_id):
        raise HTTPException(status_code=404, detail="Host not found")
    job = await studio.job_runner.enqueue(
        "host_audition",
        payload={"host_id": host_id, "sample_text": body.sample_text, "backend": body.backend},
    )
    return {"job": job}


@router.get("/voices/sample/{sample_id}/audio")
async def get_voice_sample_audio(
    sample_id: str,
    studio: StudioContainer = Depends(get_container),
) -> FileResponse:
    sample = studio.repo.get_voice_sample(sample_id)
    if not sample:
        raise HTTPException(status_code=404, detail="Voice sample not found")
    path = Path(sample["audio_path"])
    safe_resolve_child(studio.settings.voice_samples_dir, *path.relative_to(studio.settings.voice_samples_dir).parts)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio file missing on disk")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.get("/{host_id}/sample/audio")
async def get_host_sample_audio(
    host_id: str,
    studio: StudioContainer = Depends(get_container),
) -> FileResponse:
    host = studio.host_service.get_host(host_id)
    if not host or not host.get("sample_audio_path"):
        raise HTTPException(status_code=404, detail="No audition sample recorded for this host")
    path = Path(host["sample_audio_path"])
    safe_resolve_child(studio.settings.hosts_dir, *path.relative_to(studio.settings.hosts_dir).parts)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio file missing on disk")
    return FileResponse(path, media_type="audio/wav", filename=path.name)
