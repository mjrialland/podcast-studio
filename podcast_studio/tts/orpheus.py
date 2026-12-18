"""Orpheus TTS engine implementation (llama.cpp GGUF + SNAC 24kHz decoder)."""

from __future__ import annotations

import logging
import re
import subprocess
import wave
from pathlib import Path
from typing import Any

import httpx

from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.tts.base import TTSEngine, TTSRequest, TTSResult, VoiceSpec

logger = logging.getLogger("podcast_studio.tts.orpheus")

CUSTOM_TOKEN_RE = re.compile(r"<custom_token_(\d+)>")

ORPHEUS_VOICES: list[VoiceSpec] = [
    VoiceSpec("tara", "Tara", "female", "Warm, natural, expressive conversational primary voice.", "orpheus", "Lead host / storytelling"),
    VoiceSpec("leah", "Leah", "female", "Clear, bright, quick-witted conversational tone.", "orpheus", "Co-host / interviewer"),
    VoiceSpec("jess", "Jess", "female", "Energetic, lively, expressive reactions.", "orpheus", "Dynamic co-host / humor"),
    VoiceSpec("mia", "Mia", "female", "Smooth, articulate, calm and engaging.", "orpheus", "Explainer / narrator"),
    VoiceSpec("zoe", "Zoe", "female", "Playful, modern conversational cadence.", "orpheus", "Casual debate / banter"),
    VoiceSpec("leo", "Leo", "male", "Grounded, analytical, confident conversational baritone.", "orpheus", "Technical explainer / lead"),
    VoiceSpec("dan", "Dan", "male", "Relaxed, dry wit, natural pacing.", "orpheus", "Skeptic / banter"),
    VoiceSpec("zac", "Zac", "male", "Upbeat, curious, enthusiastic delivery.", "orpheus", "Curious co-host / reactions"),
]

ORPHEUS_TAGS: list[str] = [
    "<laugh>",
    "<chuckle>",
    "<sigh>",
    "<gasp>",
    "<groan>",
    "<yawn>",
    "<sniffle>",
    "<cough>",
]


def parse_orpheus_custom_tokens(raw_text: str) -> list[int]:
    """Extract SNAC token IDs from Orpheus <custom_token_N> completion output.

    Control tokens (<custom_token_0>..<custom_token_9>) are skipped without advancing
    the 7-codebook frame phase counter.
    """
    ids: list[int] = []
    phase_idx = 0
    for match in CUSTOM_TOKEN_RE.finditer(raw_text):
        raw_num = int(match.group(1))
        if raw_num < 10:
            continue
        code_id = raw_num - 10 - ((phase_idx % 7) * 4096)
        if 0 <= code_id < 4096:
            ids.append(code_id)
            phase_idx += 1
    return ids


def format_orpheus_prompt(text: str, voice_id: str) -> str:
    """Format prompt using Orpheus finetune-prod special tokens."""
    valid_ids = {v.voice_id for v in ORPHEUS_VOICES}
    speaker = voice_id if voice_id in valid_ids else "tara"
    clean = " ".join(text.strip().splitlines())
    return f"<custom_token_3>{speaker}: {clean}<|eot_id|><custom_token_4><custom_token_5><custom_token_1>"


class OrpheusEngine(TTSEngine):
    """Orpheus 3B Speech-LLM via llama.cpp (Vulkan/CPU) + SNAC 24kHz decoder container."""

    engine_id = "orpheus"
    display_name = "Orpheus 3B (0.1-ft)"

    def __init__(self, settings: Settings, backend_manager: BackendManager) -> None:
        self.settings = settings
        self.backend_manager = backend_manager

    def list_voices(self) -> list[VoiceSpec]:
        return list(ORPHEUS_VOICES)

    def supported_tags(self) -> list[str]:
        return list(ORPHEUS_TAGS)

    def _resolve_orpheus_model(self) -> str:
        for candidate in (
            self.settings.default_orpheus_gguf,
            "orpheus-3b-0.1-ft.Q8_0.gguf",
            "orpheus-3b-0.1-ft-Q8_0.gguf",
            "orpheus-3b-0.1-ft.Q4_K_M.gguf",
            "orpheus-3b-0.1-ft-Q4_K_M.gguf",
            "orpheus-3b-0.1-ft-q4_k_m.gguf",
        ):
            if self.backend_manager.resolve_model_file(candidate):
                return candidate
        raise FileNotFoundError(
            "Orpheus GGUF weights not found in /var/ai/ggufs or /var/ai/podcast-studio/models. "
            "Run the Orpheus model setup step in Settings or Milestone 3."
        )

    async def _ensure_snac_worker(self) -> str:
        """Ensure the isolated Python 3.12 ML worker (hosting SNAC 24kHz) is running."""
        port = self.settings.snac_worker_port
        health_url = f"http://127.0.0.1:{port}/health"
        if await self.backend_manager._check_http_health(health_url):
            return f"http://127.0.0.1:{port}"

        container_name = "podcast-ml-worker"
        subprocess.run(["podman", "rm", "-f", container_name], capture_output=True, text=True)
        cmd = [
            "podman",
            "run",
            "-d",
            "--rm",
            "--userns=keep-id",
            "--security-opt",
            "label=disable",
            "--name",
            container_name,
            "-p",
            f"127.0.0.1:{port}:8090",
            "-v",
            f"{self.settings.data_dir}:/data:rw",
            "-v",
            f"{self.settings.models_dir}:/models:rw",
            self.settings.ml_worker_image,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(
                f"Failed to start {container_name} ({self.settings.ml_worker_image}): {proc.stderr.strip()}"
            )
        ok = await self.backend_manager._wait_for_health(health_url, timeout_s=90)
        if not ok:
            raise RuntimeError(f"ML worker container {container_name} did not become healthy on port {port}")
        return f"http://127.0.0.1:{port}"

    async def health(self) -> dict[str, Any]:
        try:
            model_name = self._resolve_orpheus_model()
            model_ready = True
        except FileNotFoundError:
            model_name = self.settings.default_orpheus_gguf
            model_ready = False

        snac_image_ok = subprocess.run(
            ["podman", "image", "exists", self.settings.ml_worker_image],
            capture_output=True,
        ).returncode == 0
        return {
            "engine": self.engine_id,
            "model": model_name,
            "model_ready": model_ready,
            "snac_worker_image_ready": snac_image_ok,
            "voices_count": len(ORPHEUS_VOICES),
            "tags": ORPHEUS_TAGS,
        }

    async def synthesize(self, request: TTSRequest, output_wav: Path) -> TTSResult:
        model_name = self._resolve_orpheus_model()
        backend = "cpu" if request.backend == "cpu" else "vulkan"
        worker = await self.backend_manager.ensure_llama_worker(
            role="orpheus",
            model_filename=model_name,
            port=self.settings.orpheus_worker_port,
            backend=backend,
            ctx_size=4096,
            parallel=1,
            reasoning=False,
        )
        snac_url = await self._ensure_snac_worker()

        prompt = format_orpheus_prompt(request.text, request.voice_id)
        root_url = worker.base_url[:-3] if worker.base_url.endswith("/v1") else worker.base_url
        payload = {
            "prompt": prompt,
            "temperature": request.temperature,
            "top_p": request.top_p,
            "repeat_penalty": request.repeat_penalty,
            "n_predict": request.max_tokens,
            "special": True,
            "stop": ["<|eot_id|>", "<custom_token_2>"],
        }

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(f"{root_url}/completion", json=payload)
            resp.raise_for_status()
            comp = resp.json()

        raw_content = comp.get("content", "")
        token_ids = parse_orpheus_custom_tokens(raw_content)
        # Trim to complete 7-token SNAC frames
        usable_len = (len(token_ids) // 7) * 7
        token_ids = token_ids[:usable_len]
        if usable_len < 14:
            raise RuntimeError(
                f"Orpheus returned insufficient audio tokens ({len(token_ids)}) for voice '{request.voice_id}'."
            )

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=60.0) as client:
            dec_resp = await client.post(
                f"{snac_url}/snac/decode",
                json={"token_ids": token_ids},
            )
            dec_resp.raise_for_status()
            output_wav.write_bytes(dec_resp.content)

        duration_ms, sample_rate = inspect_wav(output_wav)
        if duration_ms < 150:
            raise RuntimeError(f"Generated WAV {output_wav.name} is corrupted or too short ({duration_ms} ms)")

        return TTSResult(
            audio_path=output_wav,
            duration_ms=duration_ms,
            sample_rate=sample_rate,
            tts_engine=self.engine_id,
            voice_id=request.voice_id,
            model_version=model_name,
            backend=backend,
            settings={
                "temperature": request.temperature,
                "top_p": request.top_p,
                "repeat_penalty": request.repeat_penalty,
                "tokens_generated": usable_len,
            },
        )


def inspect_wav(wav_path: Path) -> tuple[int, int]:
    """Validate WAV file integrity and return (duration_ms, sample_rate)."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        if rate <= 0:
            return 0, 24000
        return int((frames / rate) * 1000), rate
