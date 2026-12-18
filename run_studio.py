"""Entrypoint for running the Local AI Podcast Production Studio."""

from __future__ import annotations

import uvicorn

from podcast_studio.api.app import create_app
from podcast_studio.core.config import settings

app = create_app()

if __name__ == "__main__":
    uvicorn.run(
        "podcast_studio.api.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_level="info",
    )
