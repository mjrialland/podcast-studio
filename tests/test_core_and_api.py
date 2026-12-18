"""Tests for Milestone 1 & 2: DB, security, governor, hosts/voice-casting, documents, episodes, and API."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from podcast_studio.api.app import create_app
from podcast_studio.core.config import Settings
from podcast_studio.core.security import safe_resolve_child, sanitize_filename, validate_document_extension
from podcast_studio.hosts.service import apply_pronunciation_dict
from podcast_studio.tts.orpheus import format_orpheus_prompt, parse_orpheus_custom_tokens


@pytest.fixture()
def test_client(tmp_path: Path):
    cfg = Settings(
        code_dir=Path("/home/mrialland/podcast-studio"),
        data_dir=tmp_path / "data",
        scratch_dir=tmp_path / "scratch",
        gguf_dir=tmp_path / "ggufs",
        auth_enabled=True,
        auth_username="studio",
        auth_password="test-password-123",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        yield client


def test_security_guards(tmp_path: Path):
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert validate_document_extension("paper.PDF") == ".pdf"
    with pytest.raises(ValueError):
        validate_document_extension("malware.exe")
    with pytest.raises(ValueError):
        safe_resolve_child(tmp_path, "..", "escape")


def test_orpheus_prompt_and_token_parsing():
    p = format_orpheus_prompt("Hello <laugh> world", "leah")
    assert p.startswith("<custom_token_3>leah: Hello <laugh> world<|eot_id|>")
    # Control tokens (<10) must not advance the 7-phase counter
    raw = "<custom_token_5><custom_token_1><custom_token_110><custom_token_4206><custom_token_8302>"
    assert parse_orpheus_custom_tokens(raw) == [100, 100, 100]


def test_pronunciation_dict():
    out = apply_pronunciation_dict("We run SQLite and ROCm locally.", {"SQLite": "sequel-ite", "ROCm": "rock-em"})
    assert "sequel-ite" in out
    assert "rock-em" in out


def test_api_auth_hosts_docs_episodes(test_client: TestClient):
    # Unauthenticated request rejected
    assert test_client.get("/api/hosts").status_code == 401

    # Login
    r = test_client.post("/api/auth/login", json={"username": "studio", "password": "test-password-123"})
    assert r.status_code == 200

    # Seeded hosts exist, plus create custom-named host 'Alice' mapped to voice 'leah'
    r = test_client.get("/api/hosts")
    assert r.status_code == 200
    assert len(r.json()["hosts"]) >= 2

    r = test_client.post(
        "/api/hosts",
        json={
            "name": "Alice",
            "voice_id": "leah",
            "tts_engine": "orpheus",
            "personality": "Sharp and skeptical",
        },
    )
    assert r.status_code == 200
    alice = r.json()["host"]
    assert alice["name"] == "Alice"
    assert alice["voice_id"] == "leah"

    # Available voices
    v_res = test_client.get("/api/hosts/voices/available")
    assert v_res.status_code == 200
    assert len(v_res.json()["voices"]) == 8

    # Upload markdown document
    md_bytes = b"# Quantum Memo\n\n## Findings\nLocal unified memory speeds up small models.\n"
    up = test_client.post(
        "/api/documents/upload",
        files={"file": ("memo.md", io.BytesIO(md_bytes), "text/markdown")},
    )
    assert up.status_code == 200
    doc = up.json()["document"]
    assert doc["status"] == "ready"
    assert doc["metadata"]["chunk_count"] >= 1

    # Create episode with custom model & script directions
    ep_res = test_client.post(
        "/api/episodes",
        json={
            "title": "Exec Brief Test",
            "style_preset": "executive_tech_brief",
            "script_directions": "Pitch this concisely to executive leadership.",
            "script_model_id": "shared:reasoning",
            "host_ids": [alice["id"], "host_mike"],
            "document_ids": [doc["id"]],
        },
    )
    assert ep_res.status_code == 200
    ep = ep_res.json()["episode"]
    assert ep["script_model_id"] == "shared:reasoning"
    assert "executive leadership" in ep["script_directions"]
