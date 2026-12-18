"""Production queue and background job control endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from podcast_studio.api.deps import StudioContainer, get_container, require_auth

router = APIRouter(prefix="/api/jobs", tags=["jobs"], dependencies=[Depends(require_auth)])


@router.get("")
async def list_jobs(
    status: str | None = None,
    episode_id: str | None = None,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"jobs": studio.repo.list_jobs(status=status, episode_id=episode_id)}


@router.get("/{job_id}")
async def get_job(job_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    job = studio.repo.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}


@router.post("/{job_id}/pause")
async def pause_job(job_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        job = await studio.job_runner.pause_or_cancel(job_id)
        return {"job": job}
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")


@router.post("/{job_id}/resume")
async def resume_job(job_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    try:
        job = await studio.job_runner.resume(job_id)
        return {"job": job}
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
