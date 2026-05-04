from __future__ import annotations

import asyncio

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.ingestion.loader import IngestionLoader
from app.ingestion.periods import resolve_parse_period
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401


def test_run_period_keeps_rss_results_when_telegram_fails(monkeypatch):
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()

    async def fake_rss_run(self, **kwargs):
        return {
            "sources_processed": 1,
            "articles_found": 2,
            "articles_created": 1,
            "articles_skipped_duplicates": 1,
            "articles_rejected": 0,
            "errors_count": 0,
            "errors": [],
        }

    async def fake_website_run(self, **kwargs):
        return {
            "sources_processed": 0,
            "articles_found": 0,
            "articles_created": 0,
            "articles_skipped_duplicates": 0,
            "articles_rejected": 0,
            "errors_count": 0,
            "errors": [],
        }

    async def failing_telegram_run(self, **kwargs):
        raise ConnectionError("telegram offline")

    monkeypatch.setattr("app.ingestion.loader.RSSPipeline.run", fake_rss_run)
    monkeypatch.setattr("app.ingestion.loader.WebsitePipeline.run", fake_website_run)
    monkeypatch.setattr("app.ingestion.loader.TelegramParser.run", failing_telegram_run)

    stats = asyncio.run(IngestionLoader(db).run_period(period=resolve_parse_period("today"), preset="sports"))

    assert stats["articles_created"] == 1
    assert stats["articles_found"] == 2
    assert stats["errors_count"] == 1
    assert stats["telegram"]["errors"][0]["error_type"] == "ConnectionError"
