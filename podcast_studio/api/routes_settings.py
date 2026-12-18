"""Studio configuration, backend preferences, and external API endpoint settings."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from podcast_studio.api.deps import StudioContainer, get_container, require_auth

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_auth)])


class StudioSettingsUpdate(BaseModel):
    residency_policy: str | None = None
    default_script_model: str | None = None
    default_tts_engine: str | None = None
    default_orpheus_gguf: str | None = None
    orpheus_backend: str | None = None
    script_backend: str | None = None
    analysis_backend: str | None = None
    music_backend: str | None = None
    min_free_ram_mb: int | None = Field(default=None, ge=1024, le=49152)
    allow_external_research: bool | None = None
    mastering_target_lufs: float | None = Field(default=None, ge=-24.0, le=-10.0)
    mastering_true_peak_db: float | None = Field(default=None, ge=-3.0, le=-0.1)


class ExternalLLMProfile(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    model: str
    api_key: str = ""


@router.get("")
async def get_settings(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    stored = studio.repo.get_all_settings()
    defaults = {
        "residency_policy": studio.settings.residency_policy,
        "default_script_model": f"gguf:{studio.settings.default_script_model}",
        "default_tts_engine": studio.settings.default_tts_engine,
        "default_orpheus_gguf": studio.settings.default_orpheus_gguf,
        "orpheus_backend": "vulkan",
        "script_backend": "vulkan",
        "analysis_backend": "cpu",
        "music_backend": "vulkan",
        "min_free_ram_mb": studio.settings.min_free_ram_mb,
        "allow_external_research": studio.settings.allow_external_research,
        "mastering_target_lufs": -16.0,
        "mastering_true_peak_db": -1.5,
        "external_llm_profiles": [],
    }
    merged = {**defaults, **stored}
    # Mask API keys on read
    masked_profiles = []
    for prof in merged.get("external_llm_profiles", []):
        p = dict(prof)
        if p.get("api_key"):
            p["api_key_masked"] = "••••" + p["api_key"][-4:]
            p.pop("api_key", None)
        masked_profiles.append(p)
    merged["external_llm_profiles"] = masked_profiles
    merged.pop("auth_password_hash", None)
    return {"settings": merged}


@router.put("")
async def update_settings(
    body: StudioSettingsUpdate,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    updates = body.model_dump(exclude_none=True)
    for k, v in updates.items():
        studio.repo.set_setting(k, v)
    if "min_free_ram_mb" in updates:
        studio.governor.min_free_ram_mb = int(updates["min_free_ram_mb"])
    return await get_settings(studio)


@router.post("/external-llms")
async def add_external_llm(
    body: ExternalLLMProfile,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    profiles: list[dict[str, Any]] = studio.repo.get_setting("external_llm_profiles", [])
    pid = body.id or f"ext_{uuid.uuid4().hex[:8]}"
    entry = {
        "id": pid,
        "name": body.name,
        "base_url": body.base_url.rstrip("/"),
        "model": body.model,
        "api_key": body.api_key,
    }
    profiles = [p for p in profiles if p["id"] != pid] + [entry]
    studio.repo.set_setting("external_llm_profiles", profiles)
    return {"status": "saved", "id": pid}


@router.delete("/external-llms/{profile_id}")
async def delete_external_llm(
    profile_id: str,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    profiles: list[dict[str, Any]] = studio.repo.get_setting("external_llm_profiles", [])
    new_profiles = [p for p in profiles if p["id"] != profile_id]
    if len(new_profiles) == len(profiles):
        raise HTTPException(status_code=404, detail="External LLM profile not found")
    studio.repo.set_setting("external_llm_profiles", new_profiles)
    return {"deleted": True, "id": profile_id}
