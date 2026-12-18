"""Host Library and Voice Casting management."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from podcast_studio.core.config import Settings
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.tts.base import TTSEngine, TTSRequest


DEFAULT_CASTING_LINES: dict[str, str] = {
    "tara": "Welcome back to the studio! Wait <chuckle> did you actually read that whole report before coffee?",
    "leah": "Hold on, let me jump in there—because honestly, that part surprised me way more than I expected.",
    "jess": "Oh, totally! Wait <laugh> are you seriously telling me they shipped that on a Friday afternoon?",
    "leo": "Let's break down what's actually happening under the hood here, because the numbers tell a very different story.",
    "dan": "Alright, <sigh> look, I get the hype, I really do—but someone has to ask if this actually scales.",
    "mia": "Okay, pause for a second! That detail right there changes the entire conclusion we drew five minutes ago.",
    "zac": "Wait, no way! <gasp> I thought that benchmark was impossible on unified memory until I saw the logs.",
    "zoe": "Honestly, that's kind of brilliant—and slightly terrifying <chuckle> depending on who's running it.",
}


def apply_pronunciation_dict(text: str, pronunciation_dict: dict[str, str]) -> str:
    """Replace whole-word pronunciation entries while preserving expressive tags."""
    if not pronunciation_dict:
        return text
    result = text
    for term, phonetic in pronunciation_dict.items():
        term_clean = term.strip()
        if not term_clean or not phonetic:
            continue
        pattern = re.compile(rf"\b{re.escape(term_clean)}\b", re.IGNORECASE)
        result = pattern.sub(phonetic, result)
    return result


class HostService:
    """Manages persistent podcast host identities and voice casting WAV samples."""

    def __init__(self, repo: StudioRepository, settings: Settings, tts_engines: dict[str, TTSEngine]) -> None:
        self.repo = repo
        self.settings = settings
        self.tts_engines = tts_engines

    def list_hosts(self) -> list[dict[str, Any]]:
        return self.repo.list_hosts()

    def get_host(self, host_id: str) -> dict[str, Any] | None:
        return self.repo.get_host(host_id)

    def create_or_update_host(self, data: dict[str, Any], host_id: str | None = None) -> dict[str, Any]:
        hid = host_id or data.get("id") or f"host_{uuid.uuid4().hex[:8]}"
        existing = self.repo.get_host(hid)
        payload = {**(existing or {}), **data, "id": hid}
        return self.repo.upsert_host(payload)

    def delete_host(self, host_id: str) -> bool:
        return self.repo.delete_host(host_id)

    def list_available_voices(self, engine_id: str | None = None) -> list[dict[str, Any]]:
        voices: list[dict[str, Any]] = []
        samples = self.repo.list_voice_samples(tts_engine=engine_id)
        latest_by_voice: dict[tuple[str, str], dict[str, Any]] = {}
        for s in samples:
            key = (s["tts_engine"], s["voice_id"])
            if key not in latest_by_voice and Path(s["audio_path"]).exists():
                latest_by_voice[key] = s

        for eid, engine in self.tts_engines.items():
            if engine_id and eid != engine_id:
                continue
            for v in engine.list_voices():
                sample = latest_by_voice.get((eid, v.voice_id))
                voices.append(
                    {
                        "tts_engine": eid,
                        "voice_id": v.voice_id,
                        "display_name": v.display_name,
                        "gender": v.gender,
                        "description": v.description,
                        "recommended_for": v.recommended_for,
                        "default_casting_line": DEFAULT_CASTING_LINES.get(
                            v.voice_id,
                            f"Hi, this is {v.display_name} auditioning for the podcast studio.",
                        ),
                        "sample": sample,
                    }
                )
        return voices

    async def cast_voice_sample(
        self,
        voice_id: str,
        tts_engine: str = "orpheus",
        sample_text: str | None = None,
        tag: str = "",
        emotion: str = "conversational",
        backend: str = "vulkan",
    ) -> dict[str, Any]:
        """Generate and persist a short WAV audition clip for a specific TTS voice."""
        engine = self.tts_engines.get(tts_engine)
        if not engine:
            raise ValueError(f"Unknown TTS engine: {tts_engine}")

        text = (sample_text or "").strip() or DEFAULT_CASTING_LINES.get(
            voice_id,
            f"Hello! You're listening to {voice_id}, testing a natural podcast delivery.",
        )
        if tag and tag not in text:
            text = f"{tag} {text}"

        sample_dir = self.settings.voice_samples_dir / tts_engine
        sample_dir.mkdir(parents=True, exist_ok=True)
        sample_id = f"cast_{tts_engine}_{voice_id}_{uuid.uuid4().hex[:6]}"
        out_wav = sample_dir / f"{sample_id}.wav"

        res = await engine.synthesize(
            TTSRequest(text=text, voice_id=voice_id, emotion=emotion, backend=backend),
            out_wav,
        )

        record = self.repo.insert_voice_sample(
            {
                "id": sample_id,
                "tts_engine": tts_engine,
                "voice_id": voice_id,
                "tag": tag,
                "sample_text": text,
                "audio_path": str(res.audio_path),
                "duration_ms": res.duration_ms,
                "model_version": res.model_version,
                "backend": res.backend,
            }
        )
        return record

    async def audition_host(
        self,
        host_id: str,
        sample_text: str | None = None,
        backend: str = "vulkan",
    ) -> dict[str, Any]:
        """Generate a custom audition clip for a specific host using its assigned voice_id & pronunciation dict."""
        host = self.repo.get_host(host_id)
        if not host:
            raise KeyError(f"Host not found: {host_id}")
        engine = self.tts_engines.get(host["tts_engine"])
        if not engine:
            raise ValueError(f"Unsupported TTS engine '{host['tts_engine']}' on host '{host['name']}'")

        raw_text = (sample_text or "").strip() or (
            f"Hey, I'm {host['name']}. "
            + DEFAULT_CASTING_LINES.get(
                host["voice_id"],
                "Let's dive into today's topic and see what actually holds up.",
            )
        )
        spoken_text = apply_pronunciation_dict(raw_text, host.get("pronunciation_dict", {}))

        host_dir = self.settings.hosts_dir / host_id
        host_dir.mkdir(parents=True, exist_ok=True)
        out_wav = host_dir / f"audition_{uuid.uuid4().hex[:8]}.wav"

        res = await engine.synthesize(
            TTSRequest(
                text=spoken_text,
                voice_id=host["voice_id"],
                emotion=host.get("preferred_emotion", "conversational"),
                pronunciation_dict=host.get("pronunciation_dict", {}),
                backend=backend,
            ),
            out_wav,
        )
        self.repo.upsert_host({**host, "sample_audio_path": str(res.audio_path)})
        return {
            "host_id": host_id,
            "host_name": host["name"],
            "voice_id": host["voice_id"],
            "audio_path": str(res.audio_path),
            "duration_ms": res.duration_ms,
            "sample_text": spoken_text,
        }

    def seed_example_hosts_if_empty(self) -> None:
        """Create starter example hosts (editable/deletable by user) if library is empty."""
        if self.repo.list_hosts():
            return
        starters = [
            {
                "id": "host_mike",
                "name": "Mike",
                "description": "Analytical co-host who unpacks technical systems with dry wit.",
                "personality": "Knowledgeable, analytical, grounded, acknowledges uncertainty when evidence is thin.",
                "background": "Systems engineer and technical writer who loves translating jargon into clear mental models.",
                "speaking_style": "Measured cadence, clear analogies, occasional dry understatement.",
                "humor_style": "Dry, deadpan, occasionally sarcastic.",
                "habits": "Uses concrete numbers and real-world comparisons; pauses before delivering a punchline.",
                "opinions": "Skeptical of marketing buzzwords; respects well-engineered simplicity.",
                "tts_engine": "orpheus",
                "voice_id": "leo",
                "preferred_emotion": "thoughtful",
                "avatar_color": "#3b82f6",
            },
            {
                "id": "host_clara",
                "name": "Clara",
                "description": "Quick-witted, energetic co-host who challenges assumptions and keeps pace lively.",
                "personality": "Curious, sharp, energetic, impatient with hand-waving.",
                "background": "Investigative tech journalist and former product strategist.",
                "speaking_style": "Fast, expressive, conversational, asks pointed follow-up questions.",
                "humor_style": "Playful, sharp banter, quick reactions.",
                "habits": "Interrupts gently when a claim sounds too neat; laughs easily at absurd edge cases.",
                "opinions": "Always asks 'who actually benefits and what breaks in practice?'",
                "tts_engine": "orpheus",
                "voice_id": "leah",
                "preferred_emotion": "energetic",
                "avatar_color": "#ec4899",
            },
        ]
        for h in starters:
            self.repo.upsert_host(h)
