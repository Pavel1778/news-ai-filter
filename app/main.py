from __future__ import annotations

import asyncio
from contextlib import suppress
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, health, news, onboarding, user
from app.config import get_settings
from app.core.db import SessionLocal, init_db
from app.ingestion.loader import IngestionLoader
from app.processing.background_worker import BackgroundArticleProcessor


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    settings = get_settings()
    tasks: list[asyncio.Task] = []
    if settings.background_ingest_enabled:
        tasks.append(asyncio.create_task(_ingest_loop(settings.background_ingest_interval_seconds)))
    if settings.background_process_enabled:
        tasks.append(
            asyncio.create_task(
                _processing_loop(
                    settings.background_process_interval_seconds,
                    settings.background_process_batch_size,
                )
            )
        )
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="News AI Filter MVP", version="0.1.0", lifespan=lifespan)
settings = get_settings()

cors_origins = [origin for origin in {settings.frontend_url, settings.backend_url} if origin]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

settings.media_storage_path.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(settings.media_storage_path)), name="media")

app.include_router(auth.router)
app.include_router(news.router)
app.include_router(user.router)
app.include_router(onboarding.router)
app.include_router(health.router)


async def _ingest_loop(interval_seconds: int) -> None:
    await asyncio.sleep(3)
    while True:
        try:
            with SessionLocal() as db:
                await IngestionLoader(db).run_all_presets()
        except Exception:
            pass
        await asyncio.sleep(max(interval_seconds, 30))


async def _processing_loop(interval_seconds: int, batch_size: int) -> None:
    await asyncio.sleep(6)
    while True:
        try:
            with SessionLocal() as db:
                await BackgroundArticleProcessor(db).process_pending(limit=batch_size)
        except Exception:
            pass
        await asyncio.sleep(max(interval_seconds, 5))


@app.get("/", include_in_schema=False)
def index() -> HTMLResponse:
    html = (Path(__file__).parent / "frontend" / "minimal_feed_page.html").read_text(encoding="utf-8-sig")
    return HTMLResponse(
        content=html,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
