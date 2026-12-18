"""Resumable, stage-cached end-to-end Episode Production Pipeline."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from podcast_studio.analysis.aligner import AudioAnalyzer
from podcast_studio.analysis.director import TemporalDirector
from podcast_studio.audio_prod.mixer import AudioMixer
from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.hosts.service import apply_pronunciation_dict
from podcast_studio.music.base import MusicEngine, MusicRequest
from podcast_studio.orchestration.job_runner import JobContext
from podcast_studio.qc.reviewer import EpisodeQCReviewer
from podcast_studio.research.service import ResearchService
from podcast_studio.scriptwriter.schema import PodcastScript
from podcast_studio.scriptwriter.service import ScriptwriterService
from podcast_studio.tts.base import TTSEngine, TTSRequest


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class EpisodePipeline:
    """Orchestrates full or partial episode production with granular stage caching."""

    def __init__(
        self,
        settings: Settings,
        repo: StudioRepository,
        backend_manager: BackendManager,
        tts_engines: dict[str, TTSEngine],
        music_engine: MusicEngine,
        research_service: ResearchService,
        scriptwriter: ScriptwriterService,
        analyzer: AudioAnalyzer,
        director: TemporalDirector,
        mixer: AudioMixer,
        qc_reviewer: EpisodeQCReviewer,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.backend_manager = backend_manager
        self.tts_engines = tts_engines
        self.music_engine = music_engine
        self.research_service = research_service
        self.scriptwriter = scriptwriter
        self.analyzer = analyzer
        self.director = director
        self.mixer = mixer
        self.qc_reviewer = qc_reviewer

    async def run_pipeline(self, job: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
        payload = job["payload"]
        episode_id = payload["episode_id"]
        ep = self.repo.get_episode(episode_id)
        if not ep:
            raise KeyError(f"Episode not found: {episode_id}")

        ep_dir = Path(ep["episode_dir"])
        requested_stages = set(
            payload.get("stages")
            or ["research", "script", "tts", "analyze", "music", "timeline", "mix", "qc"]
        )
        hosts = [h for hid in ep["host_ids"] if (h := self.repo.get_host(hid)) is not None]
        if len(hosts) < 2:
            raise ValueError("Episode requires at least 2 valid hosts")
        host_map = {h["id"]: h for h in hosts}

        self.repo.update_episode(episode_id, status="producing")

        # 1. Research / Evidence Bundle
        research_file = ep_dir / "research" / "research.json"
        if "research" in requested_stages or not research_file.exists():
            await ctx.update(0.05, "Analyzing source documents & evidence")
            evidence = self.research_service.build_evidence_bundle(ep)
            self.repo.update_episode(episode_id, current_stage="research")
        else:
            evidence = json.loads(research_file.read_text(encoding="utf-8"))

        # 2. Script Generation (skip if script.json already exists unless explicitly requested)
        script_file = ep_dir / "script" / "script.json"
        if "script" in requested_stages and not script_file.exists():
            await ctx.update(0.15, "Generating multi-host conversational script")
            script = await self.scriptwriter.generate_script(ep, hosts, evidence)
            self.repo.update_episode(
                episode_id,
                current_stage="script",
                script_hash=_sha256_text(script.model_dump_json()),
            )
        elif script_file.exists():
            script = PodcastScript.model_validate_json(script_file.read_text(encoding="utf-8"))
        else:
            await ctx.update(0.15, "Generating multi-host conversational script")
            script = await self.scriptwriter.generate_script(ep, hosts, evidence)

        # 3. Individual Utterance Speech Generation (cached per text_hash + voice_id + approved)
        if "tts" in requested_stages:
            await ctx.update(0.28, "Synthesizing individual host utterances")
            existing_assets = {a["utterance_id"]: a for a in self.repo.list_utterance_assets(episode_id)}
            tts_backend = self.repo.get_setting("orpheus_backend", "vulkan")
            total_u = max(1, len(script.dialogue))

            for idx, u in enumerate(script.dialogue):
                ctx.check_cancelled()
                host = host_map.get(u.speaker, hosts[0])
                spoken_text = apply_pronunciation_dict(u.text, host.get("pronunciation_dict", {}))
                text_hash = _sha256_text(f"{host['tts_engine']}:{host['voice_id']}:{spoken_text}")
                prev = existing_assets.get(u.id)

                if (
                    prev
                    and Path(prev["audio_path"]).exists()
                    and (prev["approved"] or prev["text_hash"] == text_hash)
                ):
                    continue

                engine = self.tts_engines.get(host["tts_engine"])
                if not engine:
                    raise ValueError(f"TTS engine '{host['tts_engine']}' unavailable")

                speaker_dir = ep_dir / "audio" / host["id"]
                speaker_dir.mkdir(parents=True, exist_ok=True)
                out_wav = speaker_dir / f"{u.id}_{host['voice_id']}.wav"

                await ctx.update(
                    0.28 + 0.30 * (idx / total_u),
                    f"TTS {u.id} ({host['name']} -> {host['voice_id']})",
                    checkpoint={"last_tts_utterance": u.id},
                )
                res = await engine.synthesize(
                    TTSRequest(
                        text=spoken_text,
                        voice_id=host["voice_id"],
                        emotion=u.emotion,
                        pronunciation_dict=host.get("pronunciation_dict", {}),
                        backend=tts_backend,
                    ),
                    out_wav,
                )
                self.repo.upsert_utterance_asset(
                    {
                        "id": f"utt_{episode_id}_{u.id}",
                        "episode_id": episode_id,
                        "utterance_id": u.id,
                        "host_id": host["id"],
                        "voice_id": res.voice_id,
                        "tts_engine": res.tts_engine,
                        "model_version": res.model_version,
                        "text_hash": text_hash,
                        "audio_path": str(res.audio_path),
                        "duration_ms": res.duration_ms,
                        "sample_rate": res.sample_rate,
                        "approved": u.approved,
                        "settings": res.settings,
                    }
                )
            # Unload Orpheus LLM worker cleanly before analysis / music
            await self.backend_manager.stop_worker("orpheus")
            self.repo.update_episode(episode_id, current_stage="tts")

        # 4. Audio Analysis & Forced Word Alignment
        analyses: dict[str, dict[str, Any]] = {}
        assets_by_uid = {a["utterance_id"]: a for a in self.repo.list_utterance_assets(episode_id)}
        if "analyze" in requested_stages:
            await ctx.update(0.60, "Analyzing recordings & word-level alignment")
            total_u = max(1, len(script.dialogue))
            for idx, u in enumerate(script.dialogue):
                ctx.check_cancelled()
                asset = assets_by_uid.get(u.id)
                if not asset:
                    continue
                ana_file = ep_dir / "analysis" / f"{u.id}.json"
                if ana_file.exists():
                    cached = json.loads(ana_file.read_text(encoding="utf-8"))
                    if cached.get("expected_text") == u.text and Path(asset["audio_path"]).exists():
                        analyses[u.id] = cached
                        continue
                await ctx.update(0.60 + 0.14 * (idx / total_u), f"Aligning {u.id}")
                analyses[u.id] = await self.analyzer.analyze_utterance(
                    ep_dir, u.id, Path(asset["audio_path"]), u.text
                )
            self.repo.update_episode(episode_id, current_stage="analyze")
        else:
            for u in script.dialogue:
                ana_file = ep_dir / "analysis" / f"{u.id}.json"
                if ana_file.exists():
                    analyses[u.id] = json.loads(ana_file.read_text(encoding="utf-8"))

        # 5. Music Generation (ACE-Step Turbo, optional & cached)
        cfg = ep.get("config", {})
        music_assets = self.repo.list_music_assets(episode_id)
        if "music" in requested_stages and cfg.get("music_enabled", True):
            music_backend = self.repo.get_setting("music_backend", "vulkan")
            music_prompt = cfg.get("music_prompt") or "Warm modern podcast theme, uplifting analog synth"
            existing_roles = {m["role"]: m for m in music_assets if Path(m["audio_path"]).exists()}
            for role, dur_key, default_dur in (("intro", "intro_duration_s", 10), ("outro", "outro_duration_s", 12)):
                if role in existing_roles:
                    continue
                ctx.check_cancelled()
                await ctx.update(0.76, f"Generating {role} music via ACE-Step Turbo")
                out_wav = ep_dir / "music" / f"{role}.wav"
                mres = await self.music_engine.generate(
                    MusicRequest(
                        prompt=f"{music_prompt}, {role} bumper",
                        duration_s=int(cfg.get(dur_key, default_dur)),
                        role=role,
                        backend=music_backend,
                    ),
                    out_wav,
                )
                self.repo.insert_music_asset(
                    {
                        "id": f"mus_{uuid.uuid4().hex[:10]}",
                        "episode_id": episode_id,
                        "role": role,
                        "prompt": music_prompt,
                        "engine": mres.engine,
                        "model_version": mres.model_version,
                        "audio_path": str(mres.audio_path),
                        "duration_ms": mres.duration_ms,
                        "settings": mres.settings,
                    }
                )
            music_assets = self.repo.list_music_assets(episode_id)
            self.repo.update_episode(episode_id, current_stage="music")

        # 6. Production Timeline Direction
        timeline_file = ep_dir / "timeline" / "timeline.json"
        if "timeline" in requested_stages or not timeline_file.exists():
            await ctx.update(0.84, "Directing conversational timeline & overlaps")
            timeline = self.director.build_timeline(ep, script, analyses, music_assets)
            timeline_file.parent.mkdir(parents=True, exist_ok=True)
            timeline_file.write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
            self.repo.update_episode(
                episode_id,
                current_stage="timeline",
                timeline_hash=_sha256_text(timeline.model_dump_json()),
            )
        else:
            from podcast_studio.timeline.schema import ProductionTimeline

            timeline = ProductionTimeline.model_validate_json(timeline_file.read_text(encoding="utf-8"))

        # 7. Multitrack Mixing & Mastering (FFmpeg)
        if "mix" in requested_stages:
            await ctx.update(0.90, "Mixing multitrack audio & mastering (-16 LUFS)")
            target_lufs = float(self.repo.get_setting("mastering_target_lufs", -16.0))
            true_peak = float(self.repo.get_setting("mastering_true_peak_db", -1.5))
            render_log = self.mixer.render_timeline(
                timeline, ep_dir, target_lufs=target_lufs, true_peak_db=true_peak
            )
            self.repo.update_episode(
                episode_id,
                current_stage="mix",
                final_wav_path=render_log["master_wav"],
                final_mp3_path=render_log["dist_mp3"],
                duration_ms=timeline.total_duration_ms,
                mix_hash=_sha256_text(json.dumps(render_log["ffmpeg_wav_cmd"])),
            )

        # 8. Post-Mix Quality Control & Director's Cut
        if "qc" in requested_stages and (ep_dir / "final" / "episode_master.wav").exists():
            await ctx.update(0.96, "Running post-mix Quality Control & Director's Cut")
            qc_report = await self.qc_reviewer.review_episode(
                ep, script, timeline, analyses, ep_dir / "final" / "episode_master.wav"
            )
            self.repo.insert_qc_report(qc_report)

        self.repo.update_episode(episode_id, status="completed", current_stage="completed")
        await ctx.update(1.0, "completed")
        return {"episode_id": episode_id, "status": "completed"}

    async def regenerate_single_utterance_audio(self, job: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
        payload = job["payload"]
        episode_id = payload["episode_id"]
        utterance_id = payload["utterance_id"]
        ep = self.repo.get_episode(episode_id)
        if not ep:
            raise KeyError(f"Episode not found: {episode_id}")
        ep_dir = Path(ep["episode_dir"])
        script = PodcastScript.model_validate_json((ep_dir / "script" / "script.json").read_text(encoding="utf-8"))
        u = next((x for x in script.dialogue if x.id == utterance_id), None)
        if not u:
            raise KeyError(f"Utterance not found: {utterance_id}")
        host = self.repo.get_host(u.speaker)
        if not host:
            raise KeyError(f"Host not found: {u.speaker}")
        engine = self.tts_engines[host["tts_engine"]]
        spoken = apply_pronunciation_dict(u.text, host.get("pronunciation_dict", {}))
        out_wav = ep_dir / "audio" / host["id"] / f"{u.id}_{host['voice_id']}.wav"
        res = await engine.synthesize(
            TTSRequest(
                text=spoken,
                voice_id=host["voice_id"],
                emotion=u.emotion,
                backend=self.repo.get_setting("orpheus_backend", "vulkan"),
            ),
            out_wav,
        )
        self.repo.upsert_utterance_asset(
            {
                "id": f"utt_{episode_id}_{u.id}",
                "episode_id": episode_id,
                "utterance_id": u.id,
                "host_id": host["id"],
                "voice_id": res.voice_id,
                "tts_engine": res.tts_engine,
                "model_version": res.model_version,
                "text_hash": _sha256_text(f"{host['tts_engine']}:{host['voice_id']}:{spoken}"),
                "audio_path": str(res.audio_path),
                "duration_ms": res.duration_ms,
                "sample_rate": res.sample_rate,
                "approved": False,
                "settings": res.settings,
            }
        )
        ana = await self.analyzer.analyze_utterance(ep_dir, u.id, res.audio_path, u.text)
        return {"utterance_id": u.id, "duration_ms": res.duration_ms, "issues": ana.get("issues", [])}
