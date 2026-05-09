from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from app.config import get_settings


class CacheWrite(BaseModel):
    value: Any
    ttl_seconds: int | None = None


class CacheEntry(BaseModel):
    value: Any
    expires_at: datetime | None = None


def _redis_client():
    try:
        import redis
    except ImportError:
        return None
    settings = get_settings()
    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=0.25,
            socket_timeout=0.75,
        )
        client.ping()
    except Exception:
        return None
    return client


def create_cache_app(namespace: str) -> FastAPI:
    app = FastAPI(title=f"PixelNews {namespace} cache", version="0.1.0")
    store: dict[str, CacheEntry] = {}
    redis_client = _redis_client()

    def namespaced_key(key: str) -> str:
        return f"pixelnews:cache:{namespace}:{key}"

    def redis_get(key: str) -> CacheEntry | None:
        if redis_client is None:
            return None
        try:
            raw = redis_client.get(namespaced_key(key))
        except Exception:
            return None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            expires_at = data.get("expires_at")
            return CacheEntry(
                value=data.get("value"),
                expires_at=datetime.fromisoformat(expires_at) if expires_at else None,
            )
        except (TypeError, ValueError):
            return None

    def redis_set(key: str, entry: CacheEntry, ttl: int) -> bool:
        if redis_client is None:
            return False
        payload = json.dumps(jsonable_encoder(entry), ensure_ascii=False)
        try:
            redis_client.set(namespaced_key(key), payload, ex=max(ttl, 1))
        except Exception:
            return False
        return True

    def redis_delete(key: str) -> bool | None:
        if redis_client is None:
            return None
        try:
            return bool(redis_client.delete(namespaced_key(key)))
        except Exception:
            return None

    def cleanup() -> None:
        if redis_client is not None:
            return
        now = datetime.now(tz=UTC)
        expired = [key for key, entry in store.items() if entry.expires_at and entry.expires_at <= now]
        for key in expired:
            store.pop(key, None)

    @app.get("/health")
    def health() -> dict:
        cleanup()
        if redis_client is not None:
            try:
                redis_client.ping()
                return {"status": "ok", "namespace": namespace, "backend": "redis"}
            except Exception:
                pass
        return {"status": "ok", "namespace": namespace, "backend": "memory", "items": len(store)}

    @app.get("/cache/{key:path}")
    def get_cache_item(key: str) -> dict:
        cleanup()
        entry = redis_get(key) if redis_client is not None else store.get(key)
        if entry is None:
            raise HTTPException(status_code=404, detail="Cache key not found")
        return {"key": key, "value": entry.value, "expires_at": entry.expires_at}

    @app.put("/cache/{key:path}")
    @app.post("/cache/{key:path}")
    def set_cache_item(key: str, payload: CacheWrite) -> dict:
        ttl = payload.ttl_seconds or get_settings().service_cache_ttl_seconds
        expires_at = datetime.now(tz=UTC) + timedelta(seconds=max(ttl, 1))
        entry = CacheEntry(value=payload.value, expires_at=expires_at)
        if not redis_set(key, entry, ttl):
            store[key] = entry
        return {"ok": True, "key": key, "expires_at": expires_at}

    @app.delete("/cache/{key:path}")
    def delete_cache_item(key: str) -> dict:
        redis_result = redis_delete(key)
        existed = bool(redis_result) if redis_result is not None else key in store
        if redis_result is None:
            store.pop(key, None)
        return {"ok": True, "existed": existed}

    @app.post("/cache/clear")
    def clear_cache() -> dict:
        if redis_client is not None:
            pattern = namespaced_key("*")
            cleared = 0
            try:
                for key in redis_client.scan_iter(match=pattern, count=200):
                    cleared += int(redis_client.delete(key))
                return {"ok": True, "cleared": cleared}
            except Exception:
                pass
        count = len(store)
        store.clear()
        return {"ok": True, "cleared": count}

    return app
