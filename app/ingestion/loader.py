from __future__ import annotations

from sqlalchemy.orm import Session

from app.ingestion.periods import ParsePeriod
from app.ingestion.parsers.telegram_parser import TelegramClientService, TelegramParser
from app.ingestion.rss.rss_pipeline import RSSPipeline
from app.ingestion.website_pipeline import WebsitePipeline
from app.personalization.presets import infer_preset_from_instruction, ingest_preset_keys, source_usernames_for_preset
from app.search.date_intent import DateRange


GENERAL_QUERY_SOURCE_USERNAMES = [
    "rss_lenta",
    "rss_interfax",
    "rss_rbc",
    "rss_kommersant",
    "rss_vedomosti",
    "rss_bbc_world_news",
    "rss_guardian_world",
]


class IngestionLoader:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def run(
        self,
        limit: int | None = None,
        preset: str | None = None,
        instruction: str | None = None,
        source_usernames: list[str] | None = None,
        date_range: DateRange | None = None,
    ) -> dict:
        inferred_preset = infer_preset_from_instruction(instruction)
        preset = preset or inferred_preset
        selected_sources = source_usernames or source_usernames_for_preset(preset)
        if instruction and not selected_sources and not inferred_preset:
            selected_sources = GENERAL_QUERY_SOURCE_USERNAMES
        rss_stats = await RSSPipeline(self.db).run(
            limit=limit,
            source_usernames=selected_sources,
            date_range=date_range,
        )
        telegram_service = TelegramClientService()
        telegram_stats = None
        if telegram_service.is_configured():
            try:
                telegram_stats = await TelegramParser(self.db).run(
                    limit=limit,
                    source_usernames=selected_sources,
                    date_range=date_range,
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
            "date_range": _serialize_date_range(date_range),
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

    async def run_period(
        self,
        period: ParsePeriod,
        limit: int | None = None,
        source_ids: list[int] | None = None,
        query: str | None = None,
        preset: str | None = None,
    ) -> dict:
        source_usernames = None if source_ids else self._source_scope_for_query(query, preset)
        rss_stats = await RSSPipeline(self.db).run(
            limit=limit,
            source_ids=source_ids,
            source_usernames=source_usernames,
            date_range=period,
        )
        website_stats = await WebsitePipeline(self.db).run(
            limit=limit,
            source_ids=source_ids,
            source_usernames=source_usernames,
            date_range=period,
        )
        try:
            telegram_stats = await TelegramParser(self.db).run(
                limit=limit,
                source_ids=source_ids,
                source_usernames=source_usernames,
                date_range=period,
            )
        except Exception as exc:
            telegram_stats = _failed_pipeline_stats("telegram", exc)
        stats = _combine_ingest_stats(rss_stats, website_stats, telegram_stats)
        stats.update(
            {
                "period": period.name,
                "date_from": period.date_from.isoformat(),
                "date_to": period.date_to.isoformat(),
                "rss": rss_stats,
                "website": website_stats,
                "telegram": telegram_stats,
                "query": query,
                "preset": preset,
                "source_usernames": source_usernames,
            }
        )
        return stats

    def _source_scope_for_query(self, query: str | None, preset: str | None = None) -> list[str] | None:
        if preset:
            selected = [
                *source_usernames_for_preset(preset),
                *GENERAL_QUERY_SOURCE_USERNAMES,
            ]
            return list(dict.fromkeys(selected)) or GENERAL_QUERY_SOURCE_USERNAMES
        if not query:
            return GENERAL_QUERY_SOURCE_USERNAMES
        inferred = infer_preset_from_instruction(query)
        if not inferred:
            return None
        selected = [
            *source_usernames_for_preset(inferred),
            *GENERAL_QUERY_SOURCE_USERNAMES,
        ]
        return list(dict.fromkeys(selected)) or GENERAL_QUERY_SOURCE_USERNAMES

    async def run_all_presets(self, limit: int | None = None, date_range: DateRange | None = None) -> dict:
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
            stats = await self.run(limit=limit, preset=preset, date_range=date_range)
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
            "date_range": _serialize_date_range(date_range),
            "presets": preset_stats,
            **totals,
        }


def _serialize_date_range(date_range: DateRange | None) -> dict | None:
    if date_range is None:
        return None
    return {
        "start": date_range.start.isoformat(),
        "end": date_range.end.isoformat(),
        "label": date_range.label,
    }


def _combine_ingest_stats(*items: dict) -> dict:
    totals = {
        "sources_processed": 0,
        "articles_found": 0,
        "articles_created": 0,
        "articles_skipped_duplicates": 0,
        "articles_rejected": 0,
        "errors_count": 0,
        "errors": [],
    }
    for stats in items:
        totals["sources_processed"] += int(stats.get("sources_processed", stats.get("sources", 0)) or 0)
        totals["articles_found"] += int(stats.get("articles_found", stats.get("posts_found", 0)) or 0)
        totals["articles_created"] += int(stats.get("articles_created", stats.get("new_saved", 0)) or 0)
        totals["articles_skipped_duplicates"] += int(
            stats.get("articles_skipped_duplicates", stats.get("duplicates", 0)) or 0
        )
        totals["articles_rejected"] += int(stats.get("articles_rejected", 0) or 0)
        totals["errors_count"] += int(stats.get("errors_count", len(stats.get("errors", []))) or 0)
        totals["errors"].extend(stats.get("errors", []))
    return totals


def _failed_pipeline_stats(name: str, exc: Exception) -> dict:
    return {
        "sources_processed": 0,
        "articles_found": 0,
        "articles_created": 0,
        "articles_skipped_duplicates": 0,
        "articles_rejected": 0,
        "errors_count": 1,
        "errors": [
            {
                "source": name,
                "error_type": exc.__class__.__name__,
                "error": str(exc),
            }
        ],
    }
