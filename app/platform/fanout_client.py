from __future__ import annotations

import httpx

from app.config import get_settings
from app.platform.message_queue import fanout_queue


def enqueue_fanout_job(message_type: str, payload: dict) -> str | None:
    settings = get_settings()
    if settings.cache_services_enabled:
        try:
            response = httpx.post(
                f"{settings.fanout_service_url.rstrip('/')}/fanout/jobs",
                json={"type": message_type, "payload": payload},
                timeout=settings.service_request_timeout_seconds,
                trust_env=False,
            )
            response.raise_for_status()
            return str(response.json().get("id"))
        except httpx.HTTPError:
            pass
    return fanout_queue().publish(message_type, payload).id
