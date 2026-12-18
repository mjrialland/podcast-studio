"""Post-mix Episode Quality Control and Director's Cut editorial reviewer."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from podcast_studio.audio_prod.mixer import AudioMixer
from podcast_studio.backends.llm_client import LLMClient
from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.scriptwriter.schema import PodcastScript
from podcast_studio.timeline.schema import ProductionTimeline


class EpisodeQCReviewer:
    """Evaluates technical audio metrics, alignment flags, and editorial flow."""

    def __init__(self, settings: Settings, backend_manager: BackendManager, mixer: AudioMixer) -> None:
        self.settings = settings
        self.backend_manager = backend_manager
        self.mixer = mixer

    async def review_episode(
        self,
        episode: dict[str, Any],
        script: PodcastScript,
        timeline: ProductionTimeline,
        analyses: dict[str, dict[str, Any]],
        master_wav: Path,
    ) -> dict[str, Any]:
        loudness = self.mixer.probe_loudness(master_wav)
        utterance_flags: list[dict[str, Any]] = []
        for u in script.dialogue:
            ana = analyses.get(u.id, {})
            if ana.get("issues"):
                utterance_flags.append(
                    {
                        "utterance_id": u.id,
                        "speaker": u.speaker_name or u.speaker,
                        "issues": ana["issues"],
                        "transcript_match_ratio": ana.get("transcript_match_ratio"),
                        "proposed_fix": f"Regenerate audio for {u.id} or tweak pronunciation/tags.",
                    }
                )

        # Check overlap density & long pauses
        timing_flags: list[dict[str, Any]] = []
        speech_events = [e for e in timeline.events if e.type in ("SPEECH", "INTERRUPTION", "REACTION", "LAUGHTER")]
        for prev, curr in zip(speech_events, speech_events[1:]):
            gap = curr.start_ms - prev.end_ms
            if gap > 2200:
                timing_flags.append(
                    {
                        "event_id": curr.id,
                        "issue": f"Long silence gap ({gap} ms) before {curr.utterance_id}",
                        "proposed_fix": "Tighten pause_before_ms in timeline without regenerating TTS.",
                    }
                )

        # Editorial / Director's Cut review via local LLM (Gemma 4 E4B or configured review model)
        directors_cut: dict[str, Any] = {
            "summary": "Automated technical & pacing audit complete.",
            "suggestions": [],
        }
        try:
            review_model = self.settings.default_review_model
            if self.backend_manager.resolve_model_file(review_model):
                worker = await self.backend_manager.ensure_llama_worker(
                    role="qc_reviewer",
                    model_filename=review_model,
                    port=self.settings.script_llm_port,
                    backend="vulkan",
                    ctx_size=16384,
                    mmproj_filename=self.settings.default_review_mmproj,
                    reasoning=False,
                )
                client = LLMClient(worker.base_url)
                digest = "\n".join(
                    f"{u.id} [{u.speaker_name or u.speaker}] ({u.emotion}): {u.text}" for u in script.dialogue[:40]
                )
                resp = await client.chat_completion(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are a podcast Director's Cut editor. Review the dialogue flow and technical flags "
                                "and return JSON: {\"overall_rating\": 1-10, \"summary\": \"...\", "
                                "\"suggestions\": [{\"target\": \"u003\", \"type\": \"timing|delivery|dialogue\", \"suggestion\": \"...\"}]}"
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Loudness: {loudness}\nUtterance flags: {utterance_flags}\nTiming flags: {timing_flags}\n\nDialogue:\n{digest}",
                        },
                    ],
                    temperature=0.4,
                    max_tokens=1024,
                )
                raw = resp["choices"][0]["message"]["content"]
                start, end = raw.find("{"), raw.rfind("}")
                if start != -1 and end > start:
                    directors_cut = json.loads(raw[start : end + 1])
                await self.backend_manager.stop_worker("qc_reviewer")
        except Exception as exc:
            directors_cut["note"] = f"LLM editorial pass skipped: {exc}"

        report = {
            "id": f"qc_{uuid.uuid4().hex[:10]}",
            "episode_id": episode["id"],
            "model_id": self.settings.default_review_model,
            "report": {
                "loudness": loudness,
                "utterance_flags": utterance_flags,
                "timing_flags": timing_flags,
                "total_utterances": len(script.dialogue),
                "flagged_count": len(utterance_flags) + len(timing_flags),
            },
            "directors_cut": directors_cut,
        }
        out_path = Path(episode["episode_dir"]) / "reports" / "qc_report.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
