"""First-class Production Timeline schema and persistence."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


TimelineEventType = Literal[
    "SPEECH",
    "INTERRUPTION",
    "LAUGHTER",
    "CHUCKLE",
    "REACTION",
    "PAUSE",
    "MUSIC",
    "MUSIC_DUCK",
    "MUSIC_RISE",
    "CROSSFADE",
    "SILENCE",
]


class TimelineTrack(BaseModel):
    id: str
    kind: Literal["speech", "music", "sfx"]
    label: str


class TimelineEvent(BaseModel):
    id: str
    type: TimelineEventType
    start_ms: int
    end_ms: int
    track_id: str
    utterance_id: str | None = None
    source_ref: str | None = None
    volume_db: float = 0.0
    fade_in_ms: int = 20
    fade_out_ms: int = 30
    overlap_with: list[str] = Field(default_factory=list)
    confidence: float = 1.0
    rationale: str = ""


class ProductionTimeline(BaseModel):
    schema_version: str = "1.0"
    episode_id: str
    total_duration_ms: int
    tracks: list[TimelineTrack]
    events: list[TimelineEvent]
