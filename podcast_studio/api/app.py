"""FastAPI application factory, lifespan orchestration, and WebSocket hub."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from podcast_studio.api import (
    routes_auth,
    routes_documents,
    routes_episodes,
    routes_hosts,
    routes_jobs,
    routes_settings,
    routes_system,
)
from podcast_studio.api.deps import StudioContainer
from podcast_studio.analysis.aligner import AudioAnalyzer
from podcast_studio.analysis.director import TemporalDirector
from podcast_studio.audio_prod.mixer import AudioMixer
from podcast_studio.backends.governor import ResourceGovernor
from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.core.config import settings as default_settings
from podcast_studio.core.events import event_bus
from podcast_studio.core.logging_setup import setup_logging
from podcast_studio.core.security import verify_session_token
from podcast_studio.db.database import Database
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.documents.service import DocumentService
from podcast_studio.hosts.service import HostService
from podcast_studio.music.acestep import ACEStepEngine
from podcast_studio.orchestration.job_runner import JobContext, JobRunner
from podcast_studio.orchestration.pipeline import EpisodePipeline
from podcast_studio.qc.reviewer import EpisodeQCReviewer
from podcast_studio.research.service import ResearchService
from podcast_studio.scriptwriter.service import ScriptwriterService
from podcast_studio.tts.adapters import PlannedExternalTTSEngine
from podcast_studio.tts.orpheus import OrpheusEngine

logger = logging.getLogger("podcast_studio.api")


def register_core_job_handlers(studio: StudioContainer) -> None:
    """Register background job handlers for Voice Casting, Auditioning, and Pipeline."""

    async def handle_voice_cast(job: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
        payload = job["payload"]
        voice_id = payload["voice_id"]
        engine_id = payload.get("tts_engine", "orpheus")
        await ctx.update(0.15, f"Casting voice '{voice_id}' ({engine_id})")
        rec = await studio.host_service.cast_voice_sample(
            voice_id=voice_id,
            tts_engine=engine_id,
            sample_text=payload.get("sample_text"),
            tag=payload.get("tag", ""),
            emotion=payload.get("emotion", "conversational"),
            backend=payload.get("backend", "vulkan"),
        )
        await ctx.update(1.0, "completed", checkpoint={"sample_id": rec["id"], "audio_path": rec["audio_path"]})
        return {"sample": rec}

    async def handle_voice_cast_all(job: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
        payload = job["payload"]
        engine_id = payload.get("tts_engine", "orpheus")
        backend = payload.get("backend", "vulkan")
        engine = studio.tts_engines.get(engine_id)
        if not engine:
            raise ValueError(f"Unknown TTS engine: {engine_id}")
        voices = engine.list_voices()
        results = []
        for idx, v in enumerate(voices):
            ctx.check_cancelled()
            await ctx.update(
                idx / max(1, len(voices)),
                f"Casting {v.display_name} ({idx + 1}/{len(voices)})",
            )
            rec = await studio.host_service.cast_voice_sample(
                voice_id=v.voice_id,
                tts_engine=engine_id,
                backend=backend,
            )
            results.append(rec)
        return {"cast_count": len(results), "samples": [r["id"] for r in results]}

    async def handle_host_audition(job: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
        payload = job["payload"]
        host_id = payload["host_id"]
        await ctx.update(0.2, f"Recording audition for {host_id}")
        res = await studio.host_service.audition_host(
            host_id=host_id,
            sample_text=payload.get("sample_text"),
            backend=payload.get("backend", "vulkan"),
        )
        return res

    studio.job_runner.register("voice_cast", handle_voice_cast)
    studio.job_runner.register("voice_cast_all", handle_voice_cast_all)
    studio.job_runner.register("host_audition", handle_host_audition)
    pipeline: EpisodePipeline = studio.extra["pipeline"]
    studio.job_runner.register("episode_pipeline", pipeline.run_pipeline)
    studio.job_runner.register("regenerate_utterance_audio", pipeline.regenerate_single_utterance_audio)


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    cfg = custom_settings or default_settings
    cfg.ensure_directories()
    setup_logging(cfg.logs_dir)

    db = Database(cfg.db_path)
    db.init_schema()
    repo = StudioRepository(db)

    governor = ResourceGovernor(
        min_free_ram_mb=int(repo.get_setting("min_free_ram_mb", cfg.min_free_ram_mb)),
        min_free_gtt_mb=cfg.min_free_gtt_mb,
    )
    backend_manager = BackendManager(cfg, repo, governor)
    job_runner = JobRunner(repo)

    orpheus = OrpheusEngine(cfg, backend_manager)
    tts_engines = {
        "orpheus": orpheus,
        "qwen3_tts": PlannedExternalTTSEngine(
            "qwen3_tts",
            "Qwen3-TTS (Extensible Adapter)",
            "Qwen3-TTS adapter is registered for future installation.",
        ),
        "moss_tts": PlannedExternalTTSEngine(
            "moss_tts",
            "MOSS-TTS (Extensible Adapter)",
            "MOSS-TTS adapter is registered for future installation.",
        ),
    }

    host_service = HostService(repo, cfg, tts_engines)
    host_service.seed_example_hosts_if_empty()
    doc_service = DocumentService(cfg, repo)
    research_service = ResearchService(repo, doc_service)
    scriptwriter = ScriptwriterService(cfg, repo, backend_manager)
    analyzer = AudioAnalyzer(cfg, orpheus)
    director = TemporalDirector()
    music_engine = ACEStepEngine(cfg, backend_manager)
    mixer = AudioMixer(cfg)
    qc_reviewer = EpisodeQCReviewer(cfg, backend_manager, mixer)
    pipeline = EpisodePipeline(
        settings=cfg,
        repo=repo,
        backend_manager=backend_manager,
        tts_engines=tts_engines,
        music_engine=music_engine,
        research_service=research_service,
        scriptwriter=scriptwriter,
        analyzer=analyzer,
        director=director,
        mixer=mixer,
        qc_reviewer=qc_reviewer,
    )

    studio = StudioContainer(
        settings=cfg,
        db=db,
        repo=repo,
        governor=governor,
        backend_manager=backend_manager,
        job_runner=job_runner,
        tts_engines=tts_engines,
        host_service=host_service,
        extra={
            "document_service": doc_service,
            "scriptwriter": scriptwriter,
            "pipeline": pipeline,
            "music_engine": music_engine,
            "mixer": mixer,
        },
    )
    register_core_job_handlers(studio)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await studio.job_runner.start()
        logger.info("Podcast Studio started on http://%s:%d", cfg.host, cfg.port)
        try:
            yield
        finally:
            await studio.job_runner.stop()
            await studio.backend_manager.stop_all_ephemeral()
            logger.info("Podcast Studio shut down cleanly")

    app = FastAPI(title=cfg.app_title, version="0.1.0", lifespan=lifespan)
    app.state.studio = studio

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    for r in (
        routes_auth.router,
        routes_system.router,
        routes_hosts.router,
        routes_documents.router,
        routes_episodes.router,
        routes_jobs.router,
        routes_settings.router,
    ):
        app.include_router(r)

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        if cfg.auth_enabled:
            token = websocket.cookies.get("podcast_session") or websocket.query_params.get("token")
            if not token or not verify_session_token(token, cfg.session_secret):
                await websocket.close(code=4401)
                return
        await event_bus.connect(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            await event_bus.disconnect(websocket)

    web_dir = cfg.code_dir / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_index() -> FileResponse:
            return FileResponse(web_dir / "index.html")

    return app
