from __future__ import annotations

import httpx
from fastapi import APIRouter

from app.config import get_settings


router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/ai/status")
def ai_status() -> dict:
    settings = get_settings()
    provider = settings.ai_filter_provider.lower()
    result = {
        "enabled": settings.ai_post_editor_enabled,
        "background_enabled": settings.ai_post_editor_background_enabled,
        "provider": provider,
        "model": settings.ai_filter_model,
        "ready": False,
        "reason": "disabled",
    }
    if not settings.ai_post_editor_enabled and not settings.ai_post_editor_background_enabled:
        return result
    if provider == "ollama":
        try:
            response = httpx.get(f"{settings.ai_filter_base_url.rstrip('/')}/api/tags", timeout=1.5, trust_env=False)
            response.raise_for_status()
            models = {item.get("name") or item.get("model") for item in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError, KeyError):
            result["reason"] = "ollama_unavailable"
            return result
        if settings.ai_filter_model not in models:
            result["reason"] = "model_missing"
            result["available_models"] = sorted(model for model in models if model)
            return result
        result["ready"] = True
        result["reason"] = "ready"
        return result
    if provider in {"openai", "openai_compatible"}:
        result["ready"] = bool(settings.ai_filter_api_key)
        result["reason"] = "ready" if result["ready"] else "api_key_missing"
        return result
    result["reason"] = "rule_based"
    return result
