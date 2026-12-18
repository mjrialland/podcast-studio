"""Authoritative structured script JSON schema and validator."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


ConversationalFunction = Literal[
    "hook",
    "introduce_topic",
    "explain",
    "question",
    "challenge",
    "agree",
    "joke",
    "react",
    "interrupt",
    "tangent",
    "return_to_topic",
    "summarize",
    "transition",
    "closing",
]

EventType = Literal[
    "interruption",
    "reaction",
    "overlap_laugh",
    "backchannel",
    "tangent_start",
    "tangent_return",
    "dramatic_pause",
]


class DialogueEvent(BaseModel):
    type: str
    target: str | None = None
    anchor: str | None = None
    offset_ms: int = 0
    duration_ms: int | None = None
    note: str = ""

    @field_validator("type")
    @classmethod
    def normalize_event_type(cls, v: str) -> str:
        s = v.strip().lower()
        aliases = {
            "interrupt": "interruption",
            "laugh": "overlap_laugh",
            "laughter": "overlap_laugh",
            "chuckle": "overlap_laugh",
            "react": "reaction",
            "pause": "dramatic_pause",
        }
        return aliases.get(s, s)


class Utterance(BaseModel):
    id: str
    speaker: str  # Host ID
    speaker_name: str = ""  # Custom display name (e.g., "Alice")
    text: str
    emotion: str = "conversational"
    tags: list[str] = Field(default_factory=list)
    conversational_function: str = "explain"
    events: list[DialogueEvent] = Field(default_factory=list)
    pause_before_ms: int = 180
    pause_after_ms: int = 120
    background_audio: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    claim_type: str = "interpretation"
    approved: bool = False

    @field_validator("text")
    @classmethod
    def text_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Utterance text must not be empty")
        return v.strip()

    @field_validator("conversational_function")
    @classmethod
    def normalize_function(cls, v: str) -> str:
        s = (v or "explain").strip().lower()
        aliases = {
            "response": "react",
            "answer": "explain",
            "rebuttal": "challenge",
            "counter": "challenge",
            "disagree": "challenge",
            "clarify": "explain",
            "intro": "introduce_topic",
            "outro": "closing",
        }
        return aliases.get(s, s)

    @field_validator("claim_type")
    @classmethod
    def normalize_claim_type(cls, v: str) -> str:
        s = (v or "interpretation").strip().lower()
        valid = {"documented_fact", "interpretation", "inference", "speculation", "external"}
        return s if s in valid else "interpretation"


class EpisodeScriptMetadata(BaseModel):
    title: str
    hosts: list[str]
    host_names: dict[str, str] = Field(default_factory=dict)
    style_preset: str = "conversational_educational"
    script_directions: str = ""
    script_model_id: str = ""
    research_mode: str = "document_only"
    target_duration_minutes: int = 8


class ScriptSection(BaseModel):
    id: str
    title: str
    summary: str = ""
    utterance_ids: list[str] = Field(default_factory=list)


class SourceAppendixEntry(BaseModel):
    ref_id: str = ""
    document_id: str | None = None
    document_title: str = ""
    page_number: int | None = None
    section: str = ""
    excerpt: str = ""
    claim_type: str = "documented_fact"


class PodcastScript(BaseModel):
    schema_version: str = "1.0"
    episode: EpisodeScriptMetadata
    sections: list[ScriptSection] = Field(default_factory=list)
    dialogue: list[Utterance]
    source_appendix: list[SourceAppendixEntry] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("dialogue")
    @classmethod
    def validate_unique_ids_and_hosts(cls, dialogue: list[Utterance]) -> list[Utterance]:
        seen: set[str] = set()
        for u in dialogue:
            if u.id in seen:
                raise ValueError(f"Duplicate utterance id: {u.id}")
            seen.add(u.id)
        return dialogue
