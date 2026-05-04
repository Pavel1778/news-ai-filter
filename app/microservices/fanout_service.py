from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

from app.config import get_settings
from app.platform.message_queue import QueueMessage, fanout_queue


class FanoutJobCreate(BaseModel):
    type: str = Field(default="parser.completed", max_length=80)
    payload: dict[str, Any] = Field(default_factory=dict)


app = FastAPI(title="PixelNews fanout service", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "queue_size": fanout_queue().size()}


@app.post("/fanout/jobs")
def create_job(payload: FanoutJobCreate) -> dict:
    message = fanout_queue().publish(payload.type, payload.payload)
    return {"id": message.id, "queue_size": fanout_queue().size()}


@app.post("/fanout/run-once")
def run_once() -> dict:
    message = fanout_queue().pop()
    if message is None:
        return {"ok": True, "processed": 0, "queue_size": 0}
    result = _process_message(message)
    fanout_queue().ack(message, result)
    return {"ok": True, "processed": 1, "message_id": message.id, "result": result, "queue_size": fanout_queue().size()}


def _process_message(message: QueueMessage) -> dict:
    if message.type != "parser.completed":
        return {"skipped": True, "reason": "unknown_message_type"}
    settings = get_settings()
    presets = message.payload.get("presets") or [
        "important",
        "ai",
        "business",
        "politics",
        "technology",
        "games",
        "sports",
        "science",
        "culture",
        "crypto",
    ]
    warmed: list[str] = []
    backend = (message.payload.get("backend_url") or settings.backend_url).rstrip("/")
    feed_cache = settings.feed_cache_url.rstrip("/")
    with httpx.Client(timeout=settings.service_request_timeout_seconds, trust_env=False) as client:
        for preset in presets:
            params = {
                "preset": preset,
                "period": "last_24h",
                "limit": "20",
                "feed_mode": "all",
                "diversify": "false",
            }
            try:
                response = client.get(f"{backend}/articles", params=params)
                response.raise_for_status()
                cache_key = "fanout:" + preset
                cache_response = client.put(
                    f"{feed_cache}/cache/{cache_key}",
                    json={"value": response.json(), "ttl_seconds": settings.service_cache_ttl_seconds},
                )
                cache_response.raise_for_status()
                warmed.append(preset)
            except httpx.HTTPError:
                continue
    return {"warmed_presets": warmed}
