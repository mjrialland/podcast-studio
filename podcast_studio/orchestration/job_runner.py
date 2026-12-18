"""Resumable SQLite-backed background job runner with live WebSocket progress."""

from __future__ import annotations

import asyncio
import logging
import traceback
import uuid
from typing import Any, Awaitable, Callable

from podcast_studio.core.events import event_bus
from podcast_studio.db.repositories import StudioRepository, utc_now

logger = logging.getLogger("podcast_studio.jobs")

JobHandler = Callable[[dict[str, Any], "JobContext"], Awaitable[dict[str, Any] | None]]


class JobCancelledError(Exception):
    """Raised when a running job is paused or cancelled by the user."""


class JobContext:
    """Context passed to job handlers for reporting progress & checkpoints."""

    def __init__(self, job_id: str, repo: StudioRepository, cancel_flag: asyncio.Event) -> None:
        self.job_id = job_id
        self.repo = repo
        self._cancel_flag = cancel_flag

    def check_cancelled(self) -> None:
        if self._cancel_flag.is_set():
            raise JobCancelledError("Job paused or cancelled by user")

    async def update(
        self,
        progress: float | None = None,
        step: str | None = None,
        checkpoint: dict[str, Any] | None = None,
        message: str | None = None,
    ) -> None:
        self.check_cancelled()
        fields: dict[str, Any] = {}
        if progress is not None:
            fields["progress"] = round(max(0.0, min(1.0, progress)), 4)
        if step is not None:
            fields["current_step"] = step
        if checkpoint is not None:
            fields["checkpoint"] = checkpoint
        job = self.repo.update_job(self.job_id, **fields) if fields else self.repo.get_job(self.job_id)
        if job:
            await event_bus.publish(
                "job_progress",
                {
                    "job_id": self.job_id,
                    "episode_id": job.get("episode_id"),
                    "job_type": job.get("job_type"),
                    "status": job.get("status"),
                    "progress": job.get("progress"),
                    "current_step": job.get("current_step"),
                    "message": message or job.get("current_step"),
                },
            )


class JobRunner:
    """Async sequential/bounded background job orchestrator."""

    def __init__(self, repo: StudioRepository) -> None:
        self.repo = repo
        self._handlers: dict[str, JobHandler] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._cancel_flags: dict[str, asyncio.Event] = {}
        self._worker_task: asyncio.Task[None] | None = None
        self._running = False

    def register(self, job_type: str, handler: JobHandler) -> None:
        self._handlers[job_type] = handler

    async def start(self) -> None:
        # Recover any interrupted jobs from a prior crash/reboot as 'paused' so user can resume
        for job in self.repo.list_jobs(status="running"):
            self.repo.update_job(
                job["id"],
                status="paused",
                error_message="Interrupted by server restart; ready to resume from checkpoint.",
            )
        # Re-enqueue queued jobs
        for job in reversed(self.repo.list_jobs(status="queued")):
            await self._queue.put(job["id"])

        self._running = True
        self._worker_task = asyncio.create_task(self._worker_loop())
        logger.info("JobRunner started with %d queued job(s)", self._queue.qsize())

    async def stop(self) -> None:
        self._running = False
        for flag in self._cancel_flags.values():
            flag.set()
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    async def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any] | None = None,
        episode_id: str | None = None,
    ) -> dict[str, Any]:
        if job_type not in self._handlers:
            raise ValueError(f"Unknown job_type: {job_type}")
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        job = self.repo.create_job(
            {
                "id": job_id,
                "episode_id": episode_id,
                "job_type": job_type,
                "status": "queued",
                "progress": 0.0,
                "current_step": "queued",
                "payload": payload or {},
            }
        )
        await self._queue.put(job_id)
        await event_bus.publish("job_created", {"job": job})
        return job

    async def resume(self, job_id: str) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if not job:
            raise KeyError(f"Job not found: {job_id}")
        if job["status"] not in ("paused", "failed"):
            raise ValueError(f"Job {job_id} is {job['status']}, cannot resume")
        updated = self.repo.update_job(job_id, status="queued", error_message=None, current_step="resuming")
        await self._queue.put(job_id)
        await event_bus.publish("job_resumed", {"job": updated})
        return updated  # type: ignore[return-value]

    async def pause_or_cancel(self, job_id: str) -> dict[str, Any]:
        job = self.repo.get_job(job_id)
        if not job:
            raise KeyError(f"Job not found: {job_id}")
        flag = self._cancel_flags.get(job_id)
        if flag:
            flag.set()
        if job["status"] == "queued":
            updated = self.repo.update_job(job_id, status="paused", current_step="paused")
            await event_bus.publish("job_paused", {"job": updated})
            return updated  # type: ignore[return-value]
        return job

    async def _worker_loop(self) -> None:
        while self._running:
            try:
                job_id = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

            job = self.repo.get_job(job_id)
            if not job or job["status"] != "queued":
                continue

            handler = self._handlers.get(job["job_type"])
            if not handler:
                self.repo.update_job(job_id, status="failed", error_message=f"No handler for {job['job_type']}")
                continue

            cancel_flag = asyncio.Event()
            self._cancel_flags[job_id] = cancel_flag
            self.repo.update_job(job_id, status="running", started_at=utc_now(), current_step="starting")
            ctx = JobContext(job_id=job_id, repo=self.repo, cancel_flag=cancel_flag)
            await event_bus.publish("job_started", {"job_id": job_id, "job_type": job["job_type"]})

            try:
                result_ckpt = await handler(job, ctx)
                final_ckpt = result_ckpt if result_ckpt is not None else (self.repo.get_job(job_id) or {}).get("checkpoint", {})
                done = self.repo.update_job(
                    job_id,
                    status="completed",
                    progress=1.0,
                    current_step="completed",
                    checkpoint=final_ckpt,
                    finished_at=utc_now(),
                )
                await event_bus.publish("job_completed", {"job": done})
            except JobCancelledError:
                paused = self.repo.update_job(job_id, status="paused", current_step="paused")
                await event_bus.publish("job_paused", {"job": paused})
            except Exception as exc:
                tb = traceback.format_exc()
                logger.exception("Job %s (%s) failed: %s", job_id, job["job_type"], exc)
                self.repo.log_error(
                    component=f"job:{job['job_type']}",
                    episode_id=job.get("episode_id"),
                    job_id=job_id,
                    message=str(exc),
                    details={"traceback": tb},
                )
                failed = self.repo.update_job(
                    job_id,
                    status="failed",
                    current_step="failed",
                    error_message=str(exc),
                    finished_at=utc_now(),
                )
                await event_bus.publish("job_failed", {"job": failed})
            finally:
                self._cancel_flags.pop(job_id, None)
                self._queue.task_done()
