from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.config import get_settings


class CacheWrite(BaseModel):
    value: Any
    ttl_seconds: int | None = None


class CacheEntry(BaseModel):
    value: Any
    expires_at: datetime | None = None


def create_cache_app(namespace: str) -> FastAPI:
    app = FastAPI(title=f"PixelNews {namespace} cache", version="0.1.0")
    store: dict[str, CacheEntry] = {}

    def cleanup() -> None:
        now = datetime.now(tz=UTC)
        expired = [key for key, entry in store.items() if entry.expires_at and entry.expires_at <= now]
        for key in expired:
            store.pop(key, None)

    @app.get("/health")
    def health() -> dict:
        cleanup()
        return {"status": "ok", "namespace": namespace, "items": len(store)}

    @app.get("/cache/{key:path}")
    def get_cache_item(key: str) -> dict:
        cleanup()
        entry = store.get(key)
        if entry is None:
            raise HTTPException(status_code=404, detail="Cache key not found")
        return {"key": key, "value": entry.value, "expires_at": entry.expires_at}

    @app.put("/cache/{key:path}")
    @app.post("/cache/{key:path}")
    def set_cache_item(key: str, payload: CacheWrite) -> dict:
        ttl = payload.ttl_seconds or get_settings().service_cache_ttl_seconds
        expires_at = datetime.now(tz=UTC) + timedelta(seconds=max(ttl, 1))
        store[key] = CacheEntry(value=payload.value, expires_at=expires_at)
        return {"ok": True, "key": key, "expires_at": expires_at}

    @app.delete("/cache/{key:path}")
    def delete_cache_item(key: str) -> dict:
        existed = key in store
        store.pop(key, None)
        return {"ok": True, "existed": existed}

    @app.post("/cache/clear")
    def clear_cache() -> dict:
        count = len(store)
        store.clear()
        return {"ok": True, "cleared": count}

    return app
