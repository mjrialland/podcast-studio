"""ACE-Step 1.5 Turbo integration via acestep.cpp (Vulkan / CPU container)."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import wave
from pathlib import Path
from typing import Any

from podcast_studio.backends.manager import BackendManager
from podcast_studio.core.config import Settings
from podcast_studio.music.base import MusicEngine, MusicRequest, MusicResult

logger = logging.getLogger("podcast_studio.music.acestep")


class ACEStepEngine(MusicEngine):
    """Runs ACE-Step 1.5 Turbo GGUFs via acestep.cpp inside an isolated Podman container."""

    engine_id = "acestep_1_5_turbo"

    REQUIRED_GGUFS = (
        "acestep-v15-turbo-Q8_0.gguf",
        "acestep-5Hz-lm-0.6B-Q8_0.gguf",
        "Qwen3-Embedding-0.6B-Q8_0.gguf",
        "vae-BF16.gguf",
    )

    def __init__(self, settings: Settings, backend_manager: BackendManager) -> None:
        self.settings = settings
        self.backend_manager = backend_manager

    def _check_weights(self) -> tuple[bool, list[str]]:
        missing = [f for f in self.REQUIRED_GGUFS if not self.backend_manager.resolve_model_file(f)]
        return len(missing) == 0, missing

    async def health(self) -> dict[str, Any]:
        weights_ok, missing = self._check_weights()
        image_ok = subprocess.run(
            ["podman", "image", "exists", self.settings.acestep_image],
            capture_output=True,
        ).returncode == 0
        return {
            "engine": self.engine_id,
            "weights_ready": weights_ok,
            "missing_weights": missing,
            "container_image_ready": image_ok,
        }

    async def generate(self, request: MusicRequest, output_wav: Path) -> MusicResult:
        weights_ok, missing = self._check_weights()
        if not weights_ok:
            raise FileNotFoundError(f"Missing ACE-Step GGUF weights: {missing}")

        # Unload heavy LLM/TTS workers first to stay safely under memory limit (~4.5-8 GB needed)
        can_fit, reason, _ = self.backend_manager.governor.can_fit(5500)
        if not can_fit:
            await self.backend_manager.stop_all_ephemeral()
            can_fit, reason, _ = self.backend_manager.governor.can_fit(5500)
            if not can_fit:
                raise MemoryError(reason)

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        scratch_job = self.settings.scratch_dir / "tmp" / f"acestep_{output_wav.stem}"
        scratch_job.mkdir(parents=True, exist_ok=True)

        req_json = scratch_job / "request.json"
        req_payload = {
            "caption": request.prompt,
            "lyrics": "[Instrumental]" if request.instrumental else "",
            "duration": request.duration_s,
            "seed": request.seed,
            "lm_model": "acestep-5Hz-lm-0.6B-Q8_0.gguf",
            "synth_model": "acestep-v15-turbo-Q8_0.gguf",
            "text_encoder_model": "Qwen3-Embedding-0.6B-Q8_0.gguf",
            "vae_model": "vae-BF16.gguf",
            "infer_method": "ode",
            "inference_steps": 8,
        }
        req_json.write_text(json.dumps(req_payload, indent=2), encoding="utf-8")

        use_vulkan = request.backend != "cpu"
        device_flag = "Vulkan0" if use_vulkan else "CPU"
        cmd = [
            "podman",
            "run",
            "--rm",
            "--userns=keep-id",
            "--security-opt",
            "label=disable",
            "-v",
            f"{self.settings.gguf_dir}:/models:ro",
            "-v",
            f"{scratch_job}:/work:rw",
        ]
        if use_vulkan:
            cmd.extend(["--device", "/dev/dri", "--group-add", "keep-groups"])

        cmd.extend(
            [
                self.settings.acestep_image,
                "bash",
                "-lc",
                (
                    f"cd /work && ace-lm --models /models --request /work/request.json --device {device_flag} && "
                    f"ace-synth --models /models --request /work/request0.json --device {device_flag}"
                ),
            ]
        )

        proc = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True)
        wavs = sorted(scratch_job.glob("*.wav"))
        mp3s = sorted(scratch_job.glob("*.mp3"))
        if proc.returncode != 0 or (not wavs and not mp3s):
            raise RuntimeError(f"ACE-Step failed: {proc.stderr[-1000:] or proc.stdout[-1000:]}")
        if wavs:
            output_wav.write_bytes(wavs[0].read_bytes())
        else:
            conv = subprocess.run(
                [self.settings.ffmpeg_bin, "-y", "-i", str(mp3s[0]), "-ar", "48000", "-ac", "2", str(output_wav)],
                capture_output=True,
                text=True,
            )
            if conv.returncode != 0:
                raise RuntimeError(f"FFmpeg WAV conversion failed for ACE-Step output: {conv.stderr[-500:]}")
        with wave.open(str(output_wav), "rb") as wf:
            dur_ms = int((wf.getnframes() / max(1, wf.getframerate())) * 1000)

        return MusicResult(
            audio_path=output_wav,
            duration_ms=dur_ms,
            engine=self.engine_id,
            model_version="acestep-v15-turbo-Q8_0",
            backend="vulkan" if use_vulkan else "cpu",
            settings=req_payload,
        )
