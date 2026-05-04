from __future__ import annotations

import httpx

from app.config import Settings, get_settings


class LLMClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def is_available(self) -> bool:
        provider = self.settings.ai_filter_provider.lower()
        if provider == "ollama":
            return True
        if provider in {"openai", "openai_compatible"}:
            return bool(self.settings.ai_filter_api_key)
        return False

    def complete_sync(self, prompt: str) -> str:
        provider = self.settings.ai_filter_provider.lower()
        if provider == "ollama":
            with httpx.Client(timeout=self.settings.ai_filter_timeout_seconds, trust_env=False) as client:
                response = client.post(
                    f"{self.settings.ai_filter_base_url.rstrip('/')}/api/generate",
                    json={"model": self.settings.ai_filter_model, "prompt": prompt, "stream": False},
                )
                response.raise_for_status()
                return response.json().get("response", "").strip()
        if provider in {"openai", "openai_compatible"}:
            if not self.settings.ai_filter_api_key:
                raise RuntimeError("OpenAI-compatible API key is not configured")
            with httpx.Client(timeout=self.settings.ai_filter_timeout_seconds, trust_env=False) as client:
                response = client.post(
                    f"{self.settings.ai_filter_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.ai_filter_api_key}"},
                    json={
                        "model": self.settings.ai_filter_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                    },
                )
                response.raise_for_status()
                return response.json()["choices"][0]["message"]["content"].strip()
        raise RuntimeError("LLM client is not configured")

    async def complete(self, prompt: str) -> str:
        return self.complete_sync(prompt)
