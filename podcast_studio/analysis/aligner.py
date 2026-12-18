"""Per-utterance speech recognition, forced word alignment, and acoustic inspection."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from podcast_studio.core.config import Settings
from podcast_studio.tts.orpheus import OrpheusEngine


def word_overlap_ratio(expected: str, transcript: str) -> float:
    clean_exp = set(re.findall(r"[a-z0-9']+", re.sub(r"<[^>]+>", " ", expected.lower())))
    clean_trn = set(re.findall(r"[a-z0-9']+", transcript.lower()))
    if not clean_exp:
        return 1.0
    return round(len(clean_exp & clean_trn) / len(clean_exp), 3)


class AudioAnalyzer:
    """Calls the Python 3.12 ML worker for Wav2Vec2 CTC + WhisperX alignment & VAD."""

    def __init__(self, settings: Settings, orpheus: OrpheusEngine) -> None:
        self.settings = settings
        self.orpheus = orpheus

    async def analyze_utterance(
        self,
        episode_dir: Path,
        utterance_id: str,
        audio_path: Path,
        expected_text: str,
    ) -> dict[str, Any]:
        worker_url = await self.orpheus._ensure_snac_worker()
        # Map host /var/ai/podcast-studio path to container /data path
        rel = audio_path.resolve().relative_to(self.settings.data_dir.resolve())
        container_audio_path = f"/data/{rel.as_posix()}"

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                f"{worker_url}/align/analyze",
                json={
                    "audio_path": container_audio_path,
                    "expected_text": re.sub(r"<[^>]+>", " ", expected_text).strip(),
                    "language": "en",
                },
            )
            resp.raise_for_status()
            data = resp.json()

        match_score = word_overlap_ratio(expected_text, data.get("transcript", ""))
        issues: list[str] = []
        if data.get("clipping_detected"):
            issues.append(f"clipping ({data.get('clipping_samples')} samples)")
        if match_score < 0.65 and len(expected_text.split()) >= 4:
            issues.append(f"low_transcript_match ({match_score})")
        if data.get("duration_ms", 0) < 250:
            issues.append("too_short")

        result = {
            "utterance_id": utterance_id,
            "audio_path": str(audio_path),
            "expected_text": expected_text,
            "transcript_match_ratio": match_score,
            "issues": issues,
            **data,
        }
        analysis_dir = episode_dir / "analysis"
        analysis_dir.mkdir(parents=True, exist_ok=True)
        (analysis_dir / f"{utterance_id}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result
