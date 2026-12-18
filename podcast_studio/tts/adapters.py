"""Extensible TTS engine registry & future engine adapters (Qwen3-TTS, MOSS-TTS)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from podcast_studio.tts.base import TTSEngine, TTSRequest, TTSResult, VoiceSpec


class PlannedExternalTTSEngine(TTSEngine):
    """Adapter placeholder for future engines (Qwen3-TTS, MOSS-TTS) behind TTSEngine ABC."""

    def __init__(self, engine_id: str, display_name: str, note: str) -> None:
        self.engine_id = engine_id
        self.display_name = display_name
        self._note = note

    def list_voices(self) -> list[VoiceSpec]:
        return []

    def supported_tags(self) -> list[str]:
        return []

    async def synthesize(self, request: TTSRequest, output_wav: Path) -> TTSResult:
        raise NotImplementedError(self._note)

    async def health(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "display_name": self.display_name, "installed": False, "note": self._note}
