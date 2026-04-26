from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.config import get_settings

try:
    import redis
except Exception:  # pragma: no cover - redis is optional locally.
    redis = None


@lru_cache
def get_cache() -> Any | None:
    if redis is None:
        return None
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
