from __future__ import annotations

from contextlib import asynccontextmanager
from itertools import cycle

import httpx
from fastapi import FastAPI, Request, Response

from app.config import get_settings


def _backend_urls() -> list[str]:
    configured = get_settings().load_balancer_backends
    urls = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    return urls or ["http://127.0.0.1:8001"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client = httpx.AsyncClient(
        timeout=180.0,
        follow_redirects=False,
        trust_env=False,
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=80),
    )
    try:
        yield
    finally:
        await app.state.client.aclose()


app = FastAPI(title="PixelNews gateway/load balancer", version="0.1.0", lifespan=lifespan)
_backends = _backend_urls()
_round_robin = cycle(_backends)


@app.get("/_lb/health")
def health() -> dict:
    return {"status": "ok", "backends": _backends}


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def proxy(path: str, request: Request) -> Response:
    backend = next(_round_robin)
    url = f"{backend}/{path}" if path else backend
    if request.url.query:
        url = f"{url}?{request.url.query}"
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in {"host", "content-length", "connection"}
    }
    headers["x-pixelnews-gateway"] = "1"
    try:
        upstream = await request.app.state.client.request(
            request.method,
            url,
            content=await request.body(),
            headers=headers,
        )
    except httpx.HTTPError as exc:
        return Response(content=f"Upstream unavailable: {exc}", status_code=502)
    excluded = {"content-encoding", "transfer-encoding", "connection"}
    response_headers = {
        key: value for key, value in upstream.headers.items() if key.lower() not in excluded
    }
    response_headers["x-pixelnews-backend"] = backend
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )
