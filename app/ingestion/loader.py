from __future__ import annotations

from sqlalchemy.orm import Session

from app.ingestion.parsers.telegram_parser import TelegramClientService, TelegramParser
from app.ingestion.rss.rss_pipeline import RSSPipeline


class IngestionLoader:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def run(self, limit: int | None = None) -> dict:
        rss_stats = await RSSPipeline(self.db).run(limit=limit)
        telegram_service = TelegramClientService()
        telegram_stats = None
        if telegram_service.is_configured():
            telegram_stats = await TelegramParser(self.db).run(limit=limit)
        return {
            "mode": "rss" if telegram_stats is None else "rss+telegram",
            "rss": rss_stats,
            "telegram": telegram_stats or {"skipped": True, "reason": "telegram_credentials_not_configured"},
            "sources": rss_stats.get("sources", 0) + (telegram_stats or {}).get("sources", 0),
            "posts_found": rss_stats.get("posts_found", 0) + (telegram_stats or {}).get("posts_found", 0),
            "new_saved": rss_stats.get("new_saved", 0) + (telegram_stats or {}).get("new_saved", 0),
            "duplicates": rss_stats.get("duplicates", 0) + (telegram_stats or {}).get("duplicates", 0),
            "media_found": rss_stats.get("media_found", 0) + (telegram_stats or {}).get("media_found", 0),
            "media_downloaded": rss_stats.get("media_downloaded", 0) + (telegram_stats or {}).get("media_downloaded", 0),
            "media_selected": rss_stats.get("media_selected", 0) + (telegram_stats or {}).get("media_selected", 0),
            "errors": [*rss_stats.get("errors", []), *(telegram_stats or {}).get("errors", [])],
        }
