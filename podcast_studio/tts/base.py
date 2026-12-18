"""Engine-agnostic TTS abstraction supporting Orpheus and future engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class VoiceSpec:
    voice_id: str
    display_name: str
    gender: str
    description: str
    engine: str
    recommended_for: str = ""


@dataclass
class TTSRequest:
    text: str
    voice_id: str
    emotion: str = "conversational"
    temperature: float = 0.6
    top_p: float = 0.95
    repeat_penalty: float = 1.1
    max_tokens: int = 2048
    pronunciation_dict: dict[str, str] = field(default_factory=dict)
    backend: str = "vulkan"


@dataclass
class TTSResult:
    audio_path: Path
    duration_ms: int
    sample_rate: int
    tts_engine: str
    voice_id: str
    model_version: str
    backend: str
    settings: dict[str, Any] = field(default_factory=dict)


class TTSEngine(ABC):
    """Abstract base class for all local TTS engines (Orpheus, Qwen3-TTS, MOSS-TTS, etc.)."""

    engine_id: str = "base"
    display_name: str = "Base TTS"

    @abstractmethod
    def list_voices(self) -> list[VoiceSpec]:
        """Return all built-in voices available for casting."""

    @abstractmethod
    def supported_tags(self) -> list[str]:
        """Return inline expressive tags supported by this engine."""

    @abstractmethod
    async def synthesize(self, request: TTSRequest, output_wav: Path) -> TTSResult:
        """Synthesize a single utterance to a PCM WAV file."""

    @abstractmethod
    async def health(self) -> dict[str, Any]:
        """Check readiness and backend availability."""
