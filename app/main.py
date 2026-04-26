from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import auth, health, news, onboarding, user
from app.config import get_settings
from app.core.db import SessionLocal, init_db
from app.ingestion.loader import IngestionLoader
from app.models.news import Article


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.demo_data_enabled:
        with SessionLocal() as db:
            has_articles = db.scalar(select(Article.id).limit(1))
            if not has_articles:
                await IngestionLoader(db).run()
    yield


app = FastAPI(title="News AI Filter MVP", version="0.1.0", lifespan=lifespan)
settings = get_settings()

settings.media_storage_path.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(settings.media_storage_path)), name="media")

app.include_router(auth.router)
app.include_router(news.router)
app.include_router(user.router)
app.include_router(onboarding.router)
app.include_router(health.router)


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "frontend" / "minimal_feed_page.html")


