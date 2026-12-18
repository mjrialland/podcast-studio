"""Engine-agnostic music generation interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class MusicRequest:
    prompt: str
    duration_s: int = 12
    role: str = "intro"  # intro | outro | transition | bed
    instrumental: bool = True
    seed: int = 42
    backend: str = "vulkan"


@dataclass
class MusicResult:
    audio_path: Path
    duration_ms: int
    engine: str
    model_version: str
    backend: str
    settings: dict[str, Any] = field(default_factory=dict)


class MusicEngine(ABC):
    engine_id: str = "base"

    @abstractmethod
    async def generate(self, request: MusicRequest, output_wav: Path) -> MusicResult:
        """Generate a music asset WAV."""

    @abstractmethod
    async def health(self) -> dict[str, Any]:
        """Check availability of music engine and weights."""
