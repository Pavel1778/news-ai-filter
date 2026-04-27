from __future__ import annotations

from sqlalchemy.orm import Session

from app.ingestion.parsers.telegram_parser import TelegramClientService, TelegramParser
from app.ingestion.rss.rss_pipeline import RSSPipeline
from app.personalization.presets import infer_preset_from_instruction, ingest_preset_keys, source_usernames_for_preset


class IngestionLoader:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def run(
        self,
        limit: int | None = None,
        preset: str | None = None,
        instruction: str | None = None,
        source_usernames: list[str] | None = None,
    ) -> dict:
        preset = preset or infer_preset_from_instruction(instruction)
        selected_sources = source_usernames or source_usernames_for_preset(preset)
        rss_stats = await RSSPipeline(self.db).run(limit=limit, source_usernames=selected_sources)
        telegram_service = TelegramClientService()
        telegram_stats = None
        if telegram_service.is_configured():
            try:
                telegram_stats = await TelegramParser(self.db).run(
                    limit=limit,
                    source_usernames=selected_sources,
                )
            except RuntimeError as exc:
                telegram_stats = {
                    "skipped": True,
                    "reason": str(exc),
                    "sources": 0,
                    "posts_found": 0,
                    "new_saved": 0,
                    "duplicates": 0,
                    "media_found": 0,
                    "media_downloaded": 0,
                    "media_selected": 0,
                    "errors": [{"source": "telegram", "error": str(exc)}],
                }
        return {
            "mode": "rss" if telegram_stats is None else "rss+telegram",
            "preset": preset,
            "source_usernames": selected_sources,
            "rss": rss_stats,
            "telegram": telegram_stats or {"skipped": True, "reason": "telegram_credentials_not_configured"},
            "sources": rss_stats.get("sources", 0) + (telegram_stats or {}).get("sources", 0),
            "posts_found": rss_stats.get("posts_found", 0) + (telegram_stats or {}).get("posts_found", 0),
            "new_saved": rss_stats.get("new_saved", 0) + (telegram_stats or {}).get("new_saved", 0),
            "raw_saved": rss_stats.get("raw_saved", 0) + (telegram_stats or {}).get("raw_saved", 0),
            "queued_processing": rss_stats.get("queued_processing", 0) + (telegram_stats or {}).get("queued_processing", 0),
            "duplicates": rss_stats.get("duplicates", 0) + (telegram_stats or {}).get("duplicates", 0),
            "media_found": rss_stats.get("media_found", 0) + (telegram_stats or {}).get("media_found", 0),
            "media_downloaded": rss_stats.get("media_downloaded", 0) + (telegram_stats or {}).get("media_downloaded", 0),
            "media_selected": rss_stats.get("media_selected", 0) + (telegram_stats or {}).get("media_selected", 0),
            "errors": [*rss_stats.get("errors", []), *(telegram_stats or {}).get("errors", [])],
        }

    async def run_all_presets(self, limit: int | None = None) -> dict:
        preset_stats: dict[str, dict] = {}
        totals = {
            "sources": 0,
            "posts_found": 0,
            "new_saved": 0,
            "raw_saved": 0,
            "queued_processing": 0,
            "duplicates": 0,
            "media_found": 0,
            "media_downloaded": 0,
            "media_selected": 0,
            "errors": [],
        }
        for preset in ingest_preset_keys():
            stats = await self.run(limit=limit, preset=preset)
            preset_stats[preset] = stats
            for key in (
                "sources",
                "posts_found",
                "new_saved",
                "raw_saved",
                "queued_processing",
                "duplicates",
                "media_found",
                "media_downloaded",
                "media_selected",
            ):
                totals[key] += stats.get(key, 0)
            totals["errors"].extend(stats.get("errors", []))
        return {
            "mode": "all_presets",
            "presets": preset_stats,
            **totals,
        }
