"""Central configuration for the Local AI Podcast Production Studio."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_prefix="PODCAST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server & Network
    host: str = "0.0.0.0"
    port: int = 8686
    app_title: str = "Local AI Podcast Studio"
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])

    # Paths
    code_dir: Path = Path("/home/mrialland/podcast-studio")
    data_dir: Path = Path("/var/ai/podcast-studio")
    scratch_dir: Path = Path("/scratch/podcast-studio")
    gguf_dir: Path = Path("/var/ai/ggufs")
    podman_socket: Path = Path("/run/user/1000/podman/podman.sock")

    # Security & Authentication
    auth_enabled: bool = True
    auth_username: str = "studio"
    # Default initial password hash can be overridden via PODCAST_AUTH_PASSWORD_HASH or setup endpoint
    auth_password: str = "podcast-local-studio"
    session_secret: str = Field(
        default_factory=lambda: os.environ.get("PODCAST_SESSION_SECRET", "local-podcast-studio-secret-change-me")
    )
    session_ttl_hours: int = 72
    max_upload_bytes: int = 100 * 1024 * 1024  # 100 MB per file

    # Resource Governance (Unified Memory Safety)
    min_free_ram_mb: int = 6144  # Keep at least 6 GiB free RAM for host & existing services
    min_free_gtt_mb: int = 4096  # Keep at least 4 GiB free GTT
    residency_policy: Literal["dedicated_on_demand", "shared_when_idle"] = "dedicated_on_demand"

    # Inference Endpoints & Worker Ports (127.0.0.1 internal only)
    llama_vulkan_image: str = "ghcr.io/ggml-org/llama.cpp:server-vulkan"
    ml_worker_image: str = "localhost/podcast-ml-worker:py312"
    acestep_image: str = "localhost/podcast-acestep:vulkan"

    orpheus_worker_port: int = 18680
    snac_worker_port: int = 18681
    script_llm_port: int = 18682
    analysis_worker_port: int = 18683
    acestep_worker_port: int = 18684
    embed_worker_port: int = 18685

    # Optional Shared / 3rd-Party OpenAI-Compatible Endpoints
    shared_fast_llm_url: str = "http://127.0.0.1:8080/v1"
    shared_reasoning_llm_url: str = "http://127.0.0.1:8081/v1"

    # Default Models
    default_script_model: str = "Qwen3-14B-Uncensored.Q4_K_M.gguf"
    default_review_model: str = "gemma-4-E4B_q4_0-it.gguf"
    default_review_mmproj: str = "gemma-4-E4B-it-mmproj.gguf"
    default_embed_model: str = "Qwen3-Embedding-0.6B-Q8_0.gguf"
    default_orpheus_gguf: str = "orpheus-3b-0.1-ft.Q8_0.gguf"
    default_tts_engine: str = "orpheus"

    # External research disabled by default (strict local privacy)
    allow_external_research: bool = False

    # Media Tools
    ffmpeg_bin: str = "/home/mrialland/.local/bin/ffmpeg"
    ffprobe_bin: str = "/home/mrialland/.local/bin/ffprobe"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "studio.db"

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def hosts_dir(self) -> Path:
        return self.data_dir / "hosts"

    @property
    def voice_samples_dir(self) -> Path:
        return self.data_dir / "voice_samples"

    @property
    def episodes_dir(self) -> Path:
        return self.data_dir / "episodes"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_directories(self) -> None:
        for d in (
            self.data_dir,
            self.db_path.parent,
            self.documents_dir,
            self.hosts_dir,
            self.voice_samples_dir,
            self.episodes_dir,
            self.models_dir,
            self.backups_dir,
            self.logs_dir,
            self.scratch_dir,
            self.scratch_dir / "tmp",
            self.scratch_dir / "cache",
        ):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
