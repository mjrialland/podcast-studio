"""Temporal conversational direction and timeline solver."""

from __future__ import annotations

import re
from typing import Any

from podcast_studio.scriptwriter.schema import PodcastScript
from podcast_studio.timeline.schema import ProductionTimeline, TimelineEvent, TimelineTrack


def _find_anchor_time_ms(analysis: dict[str, Any], anchor_word: str | None) -> int | None:
    """Locate the start timestamp (ms) of an anchor word in forced-aligned word data."""
    if not anchor_word:
        return None
    target = re.sub(r"[^a-z0-9]", "", anchor_word.lower())
    if not target:
        return None
    words = analysis.get("words") or []
    for w in reversed(words):
        cleaned = re.sub(r"[^a-z0-9]", "", str(w.get("word", "")).lower())
        if cleaned == target or target in cleaned:
            return int(w["start_ms"])
    return None


class TemporalDirector:
    """Computes natural overlaps, interruptions, reactions, and music cues from real audio analysis."""

    def build_timeline(
        self,
        episode: dict[str, Any],
        script: PodcastScript,
        analyses: dict[str, dict[str, Any]],
        music_assets: list[dict[str, Any]],
    ) -> ProductionTimeline:
        tracks: list[TimelineTrack] = []
        seen_speakers: set[str] = set()
        for u in script.dialogue:
            if u.speaker not in seen_speakers:
                seen_speakers.add(u.speaker)
                tracks.append(TimelineTrack(id=u.speaker, kind="speech", label=u.speaker_name or u.speaker))
        if music_assets:
            tracks.append(TimelineTrack(id="music", kind="music", label="Music Bed / Intro & Outro"))

        events: list[TimelineEvent] = []
        speech_placement: dict[str, tuple[int, int]] = {}  # utterance_id -> (start_ms, end_ms)

        intro_asset = next((m for m in music_assets if m["role"] == "intro"), None)
        outro_asset = next((m for m in music_assets if m["role"] == "outro"), None)

        cursor_ms = 0
        if intro_asset:
            intro_dur = int(intro_asset.get("duration_ms") or 10000)
            speech_entry_ms = min(max(2500, int(intro_dur * 0.45)), max(2500, intro_dur - 2000))
            events.append(
                TimelineEvent(
                    id="ev_music_intro",
                    type="MUSIC",
                    start_ms=0,
                    end_ms=intro_dur,
                    track_id="music",
                    source_ref=intro_asset["audio_path"],
                    volume_db=-6.0,
                    fade_in_ms=300,
                    fade_out_ms=2500,
                    rationale=f"Intro theme plays at full level until {speech_entry_ms}ms, then ducks under opening host.",
                )
            )
            events.append(
                TimelineEvent(
                    id="ev_music_intro_duck",
                    type="MUSIC_DUCK",
                    start_ms=speech_entry_ms,
                    end_ms=intro_dur,
                    track_id="music",
                    volume_db=-18.0,
                    fade_in_ms=600,
                    fade_out_ms=1200,
                    rationale="Duck intro music under opening speech onset.",
                )
            )
            cursor_ms = speech_entry_ms

        ev_counter = 1
        for u in script.dialogue:
            ana = analyses.get(u.id)
            if not ana:
                continue
            raw_dur = int(ana.get("duration_ms") or 1500)
            onset = int(ana.get("onset_ms") or 0)
            offset = int(ana.get("offset_ms") or raw_dur)
            active_dur = max(250, offset - onset)

            start_ms = cursor_ms + int(u.pause_before_ms)
            ev_type = "SPEECH"
            volume_db = 0.0
            rationale = "Sequential conversational turn."
            overlap_targets: list[str] = []

            for se in u.events:
                if se.target and se.target in speech_placement:
                    t_start, t_end = speech_placement[se.target]
                    target_ana = analyses.get(se.target, {})
                    anchor_rel = _find_anchor_time_ms(target_ana, se.anchor)

                    if se.type == "interruption":
                        ev_type = "INTERRUPTION"
                        if anchor_rel is not None:
                            start_ms = max(t_start + 300, t_start + anchor_rel + int(se.offset_ms))
                            rationale = f"Interrupts {se.target} anchored near word '{se.anchor}' ({anchor_rel}ms + {se.offset_ms}ms)."
                        else:
                            start_ms = max(t_start + 400, t_end + (int(se.offset_ms) if se.offset_ms < 0 else -750))
                            rationale = f"Interrupts {se.target} {t_end - start_ms}ms before completion."
                        overlap_targets.append(se.target)
                    elif se.type in ("overlap_laugh", "reaction", "backchannel"):
                        ev_type = "LAUGHTER" if se.type == "overlap_laugh" else "REACTION"
                        rel = anchor_rel if anchor_rel is not None else int((t_end - t_start) * 0.5)
                        start_ms = max(0, t_start + rel + int(se.offset_ms))
                        volume_db = -3.0
                        overlap_targets.append(se.target)
                        rationale = f"Overlapping {ev_type.lower()} over {se.target} at {start_ms}ms (attenuated -3 dB)."

            end_ms = start_ms + raw_dur
            speech_placement[u.id] = (start_ms, end_ms)

            events.append(
                TimelineEvent(
                    id=f"ev_{ev_counter:04d}",
                    type=ev_type,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    track_id=u.speaker,
                    utterance_id=u.id,
                    source_ref=ana["audio_path"],
                    volume_db=volume_db,
                    fade_in_ms=20,
                    fade_out_ms=35,
                    overlap_with=overlap_targets,
                    confidence=0.92,
                    rationale=rationale,
                )
            )
            ev_counter += 1

            # Advance cursor unless this was a brief backchannel reaction completely underneath another speaker
            if ev_type in ("LAUGHTER", "REACTION") and overlap_targets:
                cursor_ms = max(cursor_ms, start_ms + min(active_dur, 400))
            else:
                cursor_ms = max(cursor_ms, end_ms + int(u.pause_after_ms))

        if outro_asset:
            outro_dur = int(outro_asset.get("duration_ms") or 12000)
            outro_start = max(0, cursor_ms - 1800)
            events.append(
                TimelineEvent(
                    id="ev_music_outro",
                    type="MUSIC",
                    start_ms=outro_start,
                    end_ms=outro_start + outro_dur,
                    track_id="music",
                    source_ref=outro_asset["audio_path"],
                    volume_db=-7.0,
                    fade_in_ms=1800,
                    fade_out_ms=3000,
                    rationale="Outro swells softly beneath final closing remarks and fades out cleanly.",
                )
            )
            total_ms = outro_start + outro_dur
        else:
            total_ms = cursor_ms + 500

        return ProductionTimeline(
            episode_id=episode["id"],
            total_duration_ms=total_ms,
            tracks=tracks,
            events=events,
        )
