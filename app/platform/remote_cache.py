from __future__ import annotations

from typing import Any

import httpx

from app.config import get_settings


class RemoteCacheClient:
    def __init__(self, base_url: str, namespace: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.namespace = namespace
        self.timeout = min(get_settings().service_request_timeout_seconds, 1.5)

    def get(self, key: str) -> Any | None:
        try:
            response = httpx.get(f"{self.base_url}/cache/{key}", timeout=self.timeout, trust_env=False)
        except httpx.HTTPError:
            return None
        if response.status_code == 404:
            return None
        try:
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return payload.get("value")

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> bool:
        body = {"value": value}
        if ttl_seconds is not None:
            body["ttl_seconds"] = ttl_seconds
        try:
            response = httpx.put(f"{self.base_url}/cache/{key}", json=body, timeout=self.timeout, trust_env=False)
            response.raise_for_status()
        except httpx.HTTPError:
            return False
        return True

    def delete(self, key: str) -> bool:
        try:
            response = httpx.delete(f"{self.base_url}/cache/{key}", timeout=self.timeout, trust_env=False)
            response.raise_for_status()
        except httpx.HTTPError:
            return False
        return True


def feed_cache_client() -> RemoteCacheClient | None:
    settings = get_settings()
    if not settings.cache_services_enabled:
        return None
    return RemoteCacheClient(settings.feed_cache_url, "feed")


def user_cache_client() -> RemoteCacheClient | None:
    settings = get_settings()
    if not settings.cache_services_enabled:
        return None
    return RemoteCacheClient(settings.user_cache_url, "user")
