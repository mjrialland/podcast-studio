"""Regression tests for documents, script schema, temporal director, and FFmpeg mixer."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from podcast_studio.analysis.director import TemporalDirector
from podcast_studio.audio_prod.mixer import AudioMixer
from podcast_studio.core.config import Settings
from podcast_studio.db.database import Database
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.documents.service import DocumentService
from podcast_studio.research.service import ResearchService
from podcast_studio.scriptwriter.presets import get_preset
from podcast_studio.scriptwriter.schema import PodcastScript


def _write_sine_wav(path: Path, duration_ms: int = 1200, freq: float = 440.0, sr: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = int(sr * (duration_ms / 1000.0))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            val = int(0.25 * 32767 * math.sin(2.0 * math.pi * freq * i / sr))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))


def test_document_ingestion_and_research_bundle(tmp_path: Path):
    cfg = Settings(
        data_dir=tmp_path / "data",
        scratch_dir=tmp_path / "scratch",
        gguf_dir=tmp_path / "ggufs",
    )
    cfg.ensure_directories()
    db = Database(cfg.db_path)
    db.init_schema()
    repo = StudioRepository(db)
    doc_svc = DocumentService(cfg, repo)

    csv_doc = doc_svc.save_and_ingest(
        "metrics.csv",
        b"model,backend,rtf\norpheus-3b,vulkan,1.71\norpheus-3b,cpu,4.64\n",
    )
    html_doc = doc_svc.save_and_ingest(
        "brief.html",
        b"<html><head><title>Studio Brief</title></head><body><h1>Architecture</h1><p>Unified memory shares 48 GB GTT.</p></body></html>",
    )
    assert csv_doc["status"] == "ready"
    assert html_doc["title"] == "Studio Brief"

    ep_dir = cfg.episodes_dir / "ep_test"
    (ep_dir / "research").mkdir(parents=True, exist_ok=True)
    ep = repo.create_episode(
        {
            "id": "ep_test",
            "title": "Unified Memory & Vulkan",
            "host_ids": ["host_mike", "host_clara"],
            "episode_dir": str(ep_dir),
            "research_mode": "document_only",
        },
        document_ids=[csv_doc["id"], html_doc["id"]],
    )
    research = ResearchService(repo, doc_svc).build_evidence_bundle(ep)
    assert research["research_mode"] == "document_only"
    assert len(research["evidence_cards"]) >= 2


def test_presets_and_temporal_director_and_ffmpeg_mixer(tmp_path: Path):
    preset = get_preset("executive_tech_brief")
    assert preset is not None
    assert "executive leadership" in preset.directions.lower()

    ep_dir = tmp_path / "ep_mix"
    u1_wav = ep_dir / "audio" / "alice" / "u001.wav"
    u2_wav = ep_dir / "audio" / "mike" / "u002.wav"
    u3_wav = ep_dir / "audio" / "alice" / "u003.wav"
    intro_wav = ep_dir / "music" / "intro.wav"
    outro_wav = ep_dir / "music" / "outro.wav"

    _write_sine_wav(u1_wav, 3000, 330.0)
    _write_sine_wav(u2_wav, 1800, 440.0)
    _write_sine_wav(u3_wav, 1200, 520.0)
    _write_sine_wav(intro_wav, 6000, 220.0)
    _write_sine_wav(outro_wav, 5000, 260.0)

    script = PodcastScript.model_validate(
        {
            "episode": {"title": "Test Mix", "hosts": ["alice", "mike"]},
            "dialogue": [
                {"id": "u001", "speaker": "alice", "speaker_name": "Alice", "text": "Here is why local inference changes everything."},
                {
                    "id": "u002",
                    "speaker": "mike",
                    "speaker_name": "Mike",
                    "text": "Wait, hold on!",
                    "events": [{"type": "interruption", "target": "u001", "anchor": "changes", "offset_ms": -200}],
                },
                {
                    "id": "u003",
                    "speaker": "alice",
                    "speaker_name": "Alice",
                    "text": "<laugh> Fair point!",
                    "events": [{"type": "overlap_laugh", "target": "u002", "anchor": "hold", "offset_ms": 50}],
                },
            ],
        }
    )

    analyses = {
        "u001": {
            "duration_ms": 3000,
            "onset_ms": 50,
            "offset_ms": 2900,
            "audio_path": str(u1_wav),
            "words": [
                {"word": "changes", "start_ms": 1800, "end_ms": 2200},
                {"word": "everything", "start_ms": 2250, "end_ms": 2800},
            ],
        },
        "u002": {
            "duration_ms": 1800,
            "onset_ms": 40,
            "offset_ms": 1700,
            "audio_path": str(u2_wav),
            "words": [{"word": "hold", "start_ms": 600, "end_ms": 950}],
        },
        "u003": {
            "duration_ms": 1200,
            "onset_ms": 20,
            "offset_ms": 1100,
            "audio_path": str(u3_wav),
            "words": [],
        },
    }
    music_assets = [
        {"role": "intro", "audio_path": str(intro_wav), "duration_ms": 6000},
        {"role": "outro", "audio_path": str(outro_wav), "duration_ms": 5000},
    ]

    timeline = TemporalDirector().build_timeline({"id": "ep_mix"}, script, analyses, music_assets)
    ev_u1 = next(e for e in timeline.events if e.utterance_id == "u001")
    ev_u2 = next(e for e in timeline.events if e.utterance_id == "u002")
    ev_u3 = next(e for e in timeline.events if e.utterance_id == "u003")

    # Verify interruption lands before u001 finishes
    assert ev_u2.type == "INTERRUPTION"
    assert ev_u2.start_ms < ev_u1.end_ms
    # Verify overlap laugh lands over u002 and is attenuated
    assert ev_u3.type == "LAUGHTER"
    assert ev_u3.volume_db == -3.0

    # Render via FFmpeg and verify WAV + MP3 + LUFS probe
    cfg = Settings(data_dir=tmp_path / "data", scratch_dir=tmp_path / "scratch")
    mixer = AudioMixer(cfg)
    render_log = mixer.render_timeline(timeline, ep_dir, target_lufs=-16.0, true_peak_db=-1.5)
    assert Path(render_log["master_wav"]).exists()
    assert Path(render_log["dist_mp3"]).exists()
    assert render_log["measured"]["integrated_lufs"] is not None
