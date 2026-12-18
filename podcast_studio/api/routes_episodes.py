"""Episodes, scripts, audio studio, and production pipeline endpoints."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from podcast_studio.api.deps import StudioContainer, get_container, require_auth
from podcast_studio.core.security import safe_resolve_child
from podcast_studio.scriptwriter.presets import SCRIPT_STYLE_PRESETS
from podcast_studio.scriptwriter.schema import PodcastScript
from podcast_studio.timeline.schema import ProductionTimeline

router = APIRouter(prefix="/api/episodes", tags=["episodes"], dependencies=[Depends(require_auth)])


class CreateEpisodeRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    topic_prompt: str = ""
    style_preset: str = "conversational_educational"
    script_directions: str = ""
    script_model_id: str = ""
    script_backend_mode: str = "dedicated_on_demand"
    host_ids: list[str] = Field(..., min_length=2, max_length=4)
    document_ids: list[str] = Field(default_factory=list)
    research_mode: str = "document_only"
    target_duration_minutes: int = Field(default=8, ge=1, le=90)
    intended_audience: str = "general curious audience"
    technical_depth: str = "intermediate"
    tone: str = ""
    music_enabled: bool = True
    music_prompt: str = "Warm modern podcast intro theme, subtle rhythmic marimba and analog synth, uplifting"
    intro_duration_s: int = Field(default=10, ge=4, le=30)
    outro_duration_s: int = Field(default=12, ge=4, le=30)


class RegenerateUtteranceRequest(BaseModel):
    instruction: str = ""
    regenerate_audio: bool = False


class RunPipelineRequest(BaseModel):
    stages: list[str] | None = None


@router.get("/presets")
async def list_script_presets() -> dict[str, Any]:
    return {
        "presets": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "directions": p.directions,
                "recommended_tone": p.recommended_tone,
                "recommended_depth": p.recommended_depth,
            }
            for p in SCRIPT_STYLE_PRESETS
        ]
    }


@router.get("")
async def list_episodes(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    return {"episodes": studio.repo.list_episodes()}


@router.post("")
async def create_episode(
    body: CreateEpisodeRequest,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    for hid in body.host_ids:
        if not studio.host_service.get_host(hid):
            raise HTTPException(status_code=400, detail=f"Host not found: {hid}")

    ep_id = f"ep_{uuid.uuid4().hex[:10]}"
    ep_dir = studio.settings.episodes_dir / ep_id
    for sub in ("script", "research", "audio", "analysis", "timeline", "music", "final", "reports", "logs"):
        (ep_dir / sub).mkdir(parents=True, exist_ok=True)

    script_model_id = body.script_model_id or studio.repo.get_setting(
        "default_script_model", f"gguf:{studio.settings.default_script_model}"
    )

    ep = studio.repo.create_episode(
        {
            "id": ep_id,
            "title": body.title,
            "topic_prompt": body.topic_prompt,
            "style_preset": body.style_preset,
            "script_directions": body.script_directions,
            "script_model_id": script_model_id,
            "script_backend_mode": body.script_backend_mode,
            "host_ids": body.host_ids,
            "research_mode": body.research_mode,
            "episode_dir": str(ep_dir),
            "config": {
                "target_duration_minutes": body.target_duration_minutes,
                "intended_audience": body.intended_audience,
                "technical_depth": body.technical_depth,
                "tone": body.tone,
                "music_enabled": body.music_enabled,
                "music_prompt": body.music_prompt,
                "intro_duration_s": body.intro_duration_s,
                "outro_duration_s": body.outro_duration_s,
            },
        },
        document_ids=body.document_ids,
    )
    return {"episode": ep}


@router.get("/{episode_id}")
async def get_episode(episode_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")

    ep_dir = Path(ep["episode_dir"])
    script_file = ep_dir / "script" / "script.json"
    timeline_file = ep_dir / "timeline" / "timeline.json"
    research_file = ep_dir / "research" / "research.json"

    return {
        "episode": ep,
        "script": json.loads(script_file.read_text()) if script_file.exists() else None,
        "timeline": json.loads(timeline_file.read_text()) if timeline_file.exists() else None,
        "research": json.loads(research_file.read_text()) if research_file.exists() else None,
        "utterance_assets": studio.repo.list_utterance_assets(episode_id),
        "music_assets": studio.repo.list_music_assets(episode_id),
        "qc_reports": studio.repo.list_qc_reports(episode_id),
        "jobs": studio.repo.list_jobs(episode_id=episode_id),
    }


@router.delete("/{episode_id}")
async def delete_episode(episode_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    ok = studio.repo.delete_episode(episode_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Episode not found")
    return {"deleted": True, "episode_id": episode_id}


@router.put("/{episode_id}/script")
async def save_script(
    episode_id: str,
    script: PodcastScript,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    script_path = Path(ep["episode_dir"]) / "script" / "script.json"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script.model_dump_json(indent=2), encoding="utf-8")
    return {"status": "saved", "utterance_count": len(script.dialogue)}


@router.post("/{episode_id}/run")
async def run_episode_pipeline(
    episode_id: str,
    body: RunPipelineRequest,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    job = await studio.job_runner.enqueue(
        "episode_pipeline",
        episode_id=episode_id,
        payload={"episode_id": episode_id, "stages": body.stages},
    )
    return {"job": job}


@router.post("/{episode_id}/utterances/{utterance_id}/regenerate-text")
async def regenerate_utterance_text(
    episode_id: str,
    utterance_id: str,
    body: RegenerateUtteranceRequest,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    script_path = Path(ep["episode_dir"]) / "script" / "script.json"
    if not script_path.exists():
        raise HTTPException(status_code=404, detail="Script not generated yet")
    script = PodcastScript.model_validate_json(script_path.read_text(encoding="utf-8"))
    hosts = [h for hid in ep["host_ids"] if (h := studio.host_service.get_host(hid)) is not None]
    updated = await studio.extra["scriptwriter"].regenerate_utterance(
        ep, script, utterance_id, hosts, instruction=body.instruction
    )
    return {"script": updated.model_dump()}


@router.post("/{episode_id}/utterances/{utterance_id}/approve")
async def approve_utterance(
    episode_id: str,
    utterance_id: str,
    approved: bool = True,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    studio.repo.set_utterance_approved(episode_id, utterance_id, approved)
    return {"utterance_id": utterance_id, "approved": approved}


@router.put("/{episode_id}/timeline")
async def save_timeline(
    episode_id: str,
    timeline: ProductionTimeline,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    tl_path = Path(ep["episode_dir"]) / "timeline" / "timeline.json"
    tl_path.parent.mkdir(parents=True, exist_ok=True)
    tl_path.write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    return {"status": "saved", "event_count": len(timeline.events)}


@router.get("/{episode_id}/export-project")
async def export_episode_project(
    episode_id: str,
    studio: StudioContainer = Depends(get_container),
) -> FileResponse:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    ep_dir = Path(ep["episode_dir"])
    studio.settings.backups_dir.mkdir(parents=True, exist_ok=True)
    archive_base = studio.settings.backups_dir / f"{episode_id}_backup"
    zip_path = Path(shutil.make_archive(str(archive_base), "zip", root_dir=str(ep_dir)))
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


@router.post("/{episode_id}/utterances/{utterance_id}/regenerate-audio")
async def regenerate_utterance_audio(
    episode_id: str,
    utterance_id: str,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    job = await studio.job_runner.enqueue(
        "regenerate_utterance_audio",
        episode_id=episode_id,
        payload={"episode_id": episode_id, "utterance_id": utterance_id},
    )
    return {"job": job}


@router.get("/{episode_id}/audio/utterance/{utterance_id}")
async def stream_utterance_audio(
    episode_id: str,
    utterance_id: str,
    studio: StudioContainer = Depends(get_container),
) -> FileResponse:
    assets = studio.repo.list_utterance_assets(episode_id)
    match = next((a for a in assets if a["utterance_id"] == utterance_id), None)
    if not match:
        raise HTTPException(status_code=404, detail="Utterance audio not found")
    ep = studio.repo.get_episode(episode_id)
    assert ep is not None
    ep_dir = Path(ep["episode_dir"])
    path = Path(match["audio_path"])
    safe_resolve_child(ep_dir, *path.relative_to(ep_dir).parts)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio file missing on disk")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.get("/{episode_id}/audio/final/{fmt}")
async def download_final_audio(
    episode_id: str,
    fmt: str,
    studio: StudioContainer = Depends(get_container),
) -> FileResponse:
    ep = studio.repo.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    if fmt == "wav":
        path_str = ep.get("final_wav_path")
        media = "audio/wav"
    elif fmt == "mp3":
        path_str = ep.get("final_mp3_path")
        media = "audio/mpeg"
    else:
        raise HTTPException(status_code=400, detail="Unsupported format; use wav or mp3")
    if not path_str:
        raise HTTPException(status_code=404, detail=f"Final {fmt} not generated yet")
    path = Path(path_str)
    ep_dir = Path(ep["episode_dir"])
    safe_resolve_child(ep_dir, *path.relative_to(ep_dir).parts)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Final file missing on disk")
    return FileResponse(path, media_type=media, filename=path.name)
