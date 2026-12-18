"""OpenAI-compatible HTTP LLM and embedding client."""

from __future__ import annotations

from typing import Any

import httpx


class LLMClient:
    """Async client compatible with llama-server, shared endpoints, and external OpenAI APIs."""

    def __init__(self, base_url: str, api_key: str = "local", timeout: float = 300.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or "local"
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def health(self) -> bool:
        # llama-server exposes /health at root, OpenAI endpoints expose /v1/models
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        async with httpx.AsyncClient(timeout=5.0) as client:
            for url in (f"{root}/health", f"{self.base_url}/models"):
                try:
                    resp = await client.get(url, headers=self._headers())
                    if resp.status_code == 200:
                        return True
                except Exception:
                    continue
        return False

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{self.base_url}/models", headers=self._headers())
            resp.raise_for_status()
            data = resp.json()
            return [m["id"] for m in data.get("data", []) if "id" in m]

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        model: str = "default",
        temperature: float = 0.7,
        max_tokens: int = 4096,
        response_format: dict[str, Any] | None = None,
        presence_penalty: float | None = None,
        frequency_penalty: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        if presence_penalty is not None:
            payload["presence_penalty"] = presence_penalty
        if frequency_penalty is not None:
            payload["frequency_penalty"] = frequency_penalty

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            return resp.json()

    async def raw_completion(
        self,
        prompt: str,
        temperature: float = 0.6,
        top_p: float = 0.95,
        repeat_penalty: float = 1.1,
        n_predict: int = 2048,
        stop: list[str] | None = None,
    ) -> dict[str, Any]:
        """Call llama-server /completion endpoint directly (needed for custom TTS tokens)."""
        root = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        payload: dict[str, Any] = {
            "prompt": prompt,
            "temperature": temperature,
            "top_p": top_p,
            "repeat_penalty": repeat_penalty,
            "n_predict": n_predict,
        }
        if stop:
            payload["stop"] = stop
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(f"{root}/completion", headers=self._headers(), json=payload)
            resp.raise_for_status()
            return resp.json()

    async def embed(self, texts: list[str], model: str = "default") -> list[list[float]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/embeddings",
                headers=self._headers(),
                json={"model": model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json()
            items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
            return [item["embedding"] for item in items]
