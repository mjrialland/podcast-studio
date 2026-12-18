"""Backend-agnostic worker lifecycle and model catalog manager."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx

from podcast_studio.backends.governor import ResourceGovernor
from podcast_studio.core.config import Settings
from podcast_studio.db.repositories import StudioRepository

logger = logging.getLogger("podcast_studio.backends")


BackendType = Literal["vulkan", "rocm", "cpu", "shared_http", "external_api"]


@dataclass
class ManagedWorker:
    role: str
    container_name: str
    port: int
    backend: BackendType
    model_id: str
    estimated_mb: int
    base_url: str
    extra: dict[str, Any] = field(default_factory=dict)


class BackendManager:
    """Manages ephemeral Podman GPU/CPU workers and external/shared endpoints."""

    def __init__(self, settings: Settings, repo: StudioRepository, governor: ResourceGovernor) -> None:
        self.settings = settings
        self.repo = repo
        self.governor = governor
        self._active_workers: dict[str, ManagedWorker] = {}
        self._lock = asyncio.Lock()

    def list_available_gguf_models(self) -> list[dict[str, Any]]:
        """Scan host GGUF directories and classify models by role without modifying files."""
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        for base_dir in (self.settings.gguf_dir, self.settings.models_dir):
            if not base_dir.exists():
                continue
            for p in sorted(base_dir.glob("*.gguf")):
                if p.name in seen:
                    continue
                seen.add(p.name)
                lower = p.name.lower()
                if any(tok in lower for tok in ("mmproj", "tokenizer", "vae", "mtp-", "voice-")):
                    continue
                role = "llm"
                if "orpheus" in lower:
                    role = "tts"
                elif "embedding" in lower:
                    role = "embedding"
                elif "reranker" in lower:
                    role = "reranker"
                elif "acestep" in lower:
                    role = "music"
                elif any(tok in lower for tok in ("flux", "stable-diffusion", "wan2", "vibevoice", "stable-audio")):
                    role = "media_other"

                size_mb = round(p.stat().st_size / (1024 * 1024), 1)
                models.append(
                    {
                        "id": p.name,
                        "path": str(p),
                        "size_mb": size_mb,
                        "role": role,
                        "source": "local_gguf",
                    }
                )
        return models

    def list_script_model_options(self) -> list[dict[str, Any]]:
        """Return selectable scriptwriting models: local GGUFs + shared endpoints + configured 3rd-party APIs."""
        options: list[dict[str, Any]] = []

        # Local GGUF LLMs (run via dedicated on-demand Vulkan/CPU llama-server)
        for m in self.list_available_gguf_models():
            if m["role"] == "llm":
                options.append(
                    {
                        "id": f"gguf:{m['id']}",
                        "label": f"{m['id']} ({m['size_mb']} MB · On-Demand Vulkan)",
                        "model_name": m["id"],
                        "mode": "dedicated_on_demand",
                        "backend": "vulkan",
                        "size_mb": m["size_mb"],
                    }
                )

        # Shared existing server endpoints
        options.append(
            {
                "id": "shared:reasoning",
                "label": f"Shared Reasoning LLM ({self.settings.shared_reasoning_llm_url})",
                "model_name": "default",
                "mode": "shared_http",
                "backend": "shared_http",
                "base_url": self.settings.shared_reasoning_llm_url,
                "size_mb": 0,
            }
        )
        options.append(
            {
                "id": "shared:fast",
                "label": f"Shared Fast Multimodal LLM ({self.settings.shared_fast_llm_url})",
                "model_name": "default",
                "mode": "shared_http",
                "backend": "shared_http",
                "base_url": self.settings.shared_fast_llm_url,
                "size_mb": 0,
            }
        )

        # Custom OpenAI-compatible 3rd-party / remote endpoints stored in settings
        custom_apis = self.repo.get_setting("external_llm_profiles", [])
        for prof in custom_apis:
            options.append(
                {
                    "id": f"api:{prof['id']}",
                    "label": f"{prof['name']} ({prof.get('model', 'custom')} · API)",
                    "model_name": prof.get("model", "gpt-4o"),
                    "mode": "external_api",
                    "backend": "external_api",
                    "base_url": prof["base_url"],
                    "api_key": prof.get("api_key", ""),
                    "size_mb": 0,
                }
            )
        return options

    def resolve_model_file(self, filename: str) -> Path | None:
        for d in (self.settings.gguf_dir, self.settings.models_dir):
            candidate = d / filename
            if candidate.exists():
                return candidate
        return None

    async def active_workers_status(self) -> list[dict[str, Any]]:
        out = []
        for role, w in self._active_workers.items():
            out.append(
                {
                    "role": role,
                    "container_name": w.container_name,
                    "port": w.port,
                    "backend": w.backend,
                    "model_id": w.model_id,
                    "estimated_mb": w.estimated_mb,
                    "base_url": w.base_url,
                }
            )
        return out

    async def stop_worker(self, role: str) -> None:
        async with self._lock:
            worker = self._active_workers.pop(role, None)
        if worker:
            logger.info("Stopping ephemeral worker role=%s container=%s", role, worker.container_name)
            await asyncio.to_thread(
                subprocess.run,
                ["podman", "rm", "-f", worker.container_name],
                capture_output=True,
                text=True,
            )

    async def stop_all_ephemeral(self, exclude_roles: set[str] | None = None) -> None:
        exclude = exclude_roles or set()
        roles = [r for r in list(self._active_workers.keys()) if r not in exclude]
        for r in roles:
            await self.stop_worker(r)

    async def ensure_llama_worker(
        self,
        role: str,
        model_filename: str,
        port: int,
        backend: Literal["vulkan", "cpu"] = "vulkan",
        ctx_size: int = 16384,
        mmproj_filename: str | None = None,
        embedding: bool = False,
        parallel: int = 1,
        reasoning: bool = False,
    ) -> ManagedWorker:
        """Start (or reuse) an ephemeral llama.cpp server container for a specific role."""
        existing = self._active_workers.get(role)
        if existing and existing.model_id == model_filename and existing.backend == backend:
            if await self._check_http_health(f"http://127.0.0.1:{port}/health"):
                return existing

        await self.stop_worker(role)

        model_path = self.resolve_model_file(model_filename)
        if model_path is None:
            raise FileNotFoundError(f"Model GGUF not found: {model_filename}")

        file_mb = int(model_path.stat().st_size / (1024 * 1024))
        estimated_mb = int(file_mb * 1.25) + 512

        can_fit, reason, _ = self.governor.can_fit(estimated_mb)
        if not can_fit:
            logger.info("Memory tight (%s); unloading other studio ephemeral workers", reason)
            await self.stop_all_ephemeral(exclude_roles={role})
            can_fit, reason, _ = self.governor.can_fit(estimated_mb)
            if not can_fit:
                raise MemoryError(reason)

        container_name = f"podcast-{role}-worker"
        # Clean up any leftover container with same name from prior crash
        await asyncio.to_thread(
            subprocess.run, ["podman", "rm", "-f", container_name], capture_output=True, text=True
        )

        mount_ggufs = f"{self.settings.gguf_dir}:/models_host:ro"
        mount_studio_models = f"{self.settings.models_dir}:/models_studio:ro"
        in_container_dir = "/models_host" if model_path.parent == self.settings.gguf_dir else "/models_studio"
        in_container_model = f"{in_container_dir}/{model_filename}"

        ngl = "99" if backend == "vulkan" else "0"
        cmd = [
            "podman",
            "run",
            "-d",
            "--rm",
            "--security-opt",
            "label=disable",
            "--name",
            container_name,
            "-p",
            f"127.0.0.1:{port}:8080",
            "--ipc=host",
            "-v",
            mount_ggufs,
            "-v",
            mount_studio_models,
            "-e",
            f"LLAMA_ARG_MODEL={in_container_model}",
            "-e",
            "LLAMA_ARG_HOST=0.0.0.0",
            "-e",
            "LLAMA_ARG_PORT=8080",
            "-e",
            f"LLAMA_ARG_CTX_SIZE={ctx_size}",
            "-e",
            f"LLAMA_ARG_N_GPU_LAYERS={ngl}",
            "-e",
            f"LLAMA_ARG_PARALLEL={parallel}",
            "-e",
            "LLAMA_ARG_FLASH_ATTN=on",
            "-e",
            "LLAMA_ARG_CACHE_TYPE_K=q8_0",
            "-e",
            "LLAMA_ARG_CACHE_TYPE_V=q8_0",
            "-e",
            "LLAMA_ARG_JINJA=true",
        ]
        if backend == "vulkan":
            cmd.extend(["--device", "/dev/dri", "--group-add", "keep-groups"])
        if mmproj_filename:
            mmproj_path = self.resolve_model_file(mmproj_filename)
            if mmproj_path:
                mm_dir = "/models_host" if mmproj_path.parent == self.settings.gguf_dir else "/models_studio"
                cmd.extend(["-e", f"LLAMA_ARG_MMPROJ={mm_dir}/{mmproj_filename}"])
        if embedding:
            cmd.extend(["-e", "LLAMA_ARG_EMBEDDINGS=true"])
        if not reasoning:
            cmd.extend(["-e", "LLAMA_ARG_REASONING=off"])

        cmd.append(self.settings.llama_vulkan_image)

        logger.info("Launching %s (%s) on 127.0.0.1:%s [%s]", container_name, model_filename, port, backend)
        proc = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to start {container_name}: {proc.stderr.strip()}")

        health_url = f"http://127.0.0.1:{port}/health"
        ready = await self._wait_for_health(health_url, timeout_s=180)
        if not ready:
            logs = await asyncio.to_thread(
                subprocess.run, ["podman", "logs", "--tail", "40", container_name], capture_output=True, text=True
            )
            await asyncio.to_thread(
                subprocess.run, ["podman", "rm", "-f", container_name], capture_output=True, text=True
            )
            raise RuntimeError(f"Worker {container_name} failed health check. Logs: {logs.stdout} {logs.stderr}")

        worker = ManagedWorker(
            role=role,
            container_name=container_name,
            port=port,
            backend=backend,
            model_id=model_filename,
            estimated_mb=estimated_mb,
            base_url=f"http://127.0.0.1:{port}/v1",
        )
        async with self._lock:
            self._active_workers[role] = worker
        return worker

    @staticmethod
    async def _check_http_health(url: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.get(url)
                return r.status_code == 200
        except Exception:
            return False

    async def _wait_for_health(self, url: str, timeout_s: int = 120) -> bool:
        for _ in range(timeout_s):
            if await self._check_http_health(url):
                return True
            await asyncio.sleep(1.0)
        return False
