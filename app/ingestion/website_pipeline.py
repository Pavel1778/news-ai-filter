from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingestion.article_extractor import extract_article, extract_article_links
from app.ingestion.article_store import ArticleStore
from app.ingestion.dto import ParsedArticle
from app.models.news import Article
from app.ingestion.rss.rss_client import RSSClient
from app.models.source import Source
from app.utils.logger import get_logger


logger = get_logger(__name__)


class WebsitePipeline:
    def __init__(self, db: Session, client: RSSClient | None = None) -> None:
        self.db = db
        self.client = client or RSSClient()

    async def run(
        self,
        limit: int | None = None,
        source_usernames: list[str] | None = None,
        source_ids: list[int] | None = None,
        date_range: Any | None = None,
    ) -> dict[str, Any]:
        query = select(Source).where(Source.type == "website").where(Source.is_active.is_(True))
        if source_usernames:
            query = query.where(Source.username.in_(source_usernames))
        if source_ids:
            query = query.where(Source.id.in_(source_ids))
        sources = self.db.scalars(query).all()
        stats: dict[str, Any] = {
            "sources": len(sources),
            "sources_processed": 0,
            "posts_found": 0,
            "new_saved": 0,
            "articles_found": 0,
            "articles_created": 0,
            "articles_skipped_duplicates": 0,
            "articles_rejected": 0,
            "errors_count": 0,
            "raw_saved": 0,
            "queued_processing": 0,
            "duplicates": 0,
            "media_found": 0,
            "media_downloaded": 0,
            "media_selected": 0,
            "errors": [],
            "mode": "website",
        }
        if not sources:
            return stats

        async with self.client:
            for source in sources:
                await self._ingest_source(source, limit or 20, stats, date_range)
        return stats

    async def _ingest_source(
        self,
        source: Source,
        limit: int,
        stats: dict[str, Any],
        date_range: Any | None,
    ) -> None:
        if not source.url:
            return
        try:
            home_html = await self.client.fetch(source.url)
            links = extract_article_links(home_html, source.url)[:limit]
            stats["sources_processed"] += 1
            links, skipped_duplicates = self._split_new_links(links)
            if skipped_duplicates:
                stats["duplicates"] += skipped_duplicates
                stats["articles_skipped_duplicates"] += skipped_duplicates
            store = ArticleStore(self.db)
            now = datetime.now(tz=UTC)
            extracted_items = await self._extract_links_limited(links)
            for link, extracted in extracted_items:
                try:
                    if isinstance(extracted, Exception):
                        raise extracted
                    published_at = extracted.published_at or now
                    estimated = extracted.published_at is None
                    if date_range and not date_range.contains(published_at):
                        continue
                    if estimated and not _looks_like_news(extracted.title, extracted.text):
                        stats["articles_rejected"] += 1
                        continue
                    stats["posts_found"] += 1
                    stats["articles_found"] += 1
                    parsed = ParsedArticle(
                        source_id=source.id,
                        external_id=extracted.canonical_url or link,
                        url=link,
                        canonical_url=extracted.canonical_url,
                        title=extracted.title,
                        raw_text=f"{extracted.title}\n{extracted.text}".strip(),
                        clean_text=extracted.text,
                        image_url=extracted.image_url,
                        published_at=published_at,
                        published_at_is_estimated=estimated,
                        author=extracted.author,
                        language=source.language,
                    )
                    article, state = store.save(parsed)
                    if state == "duplicate":
                        stats["duplicates"] += 1
                        stats["articles_skipped_duplicates"] += 1
                    elif state.startswith("rejected"):
                        stats["articles_rejected"] += 1
                    else:
                        stats["new_saved"] += 1
                        stats["articles_created"] += 1
                        stats["raw_saved"] += 1
                        stats["queued_processing"] += 1
                        source.last_parsed_at = max(
                            source.last_parsed_at or published_at,
                            published_at,
                        )
                except Exception as exc:
                    stats["errors_count"] += 1
                    stats["errors"].append(
                        {
                            "source_id": source.id,
                            "source": source.title,
                            "url": link,
                            "error_type": exc.__class__.__name__,
                            "error": str(exc),
                        }
                    )
            source.last_success_at = datetime.now(tz=UTC)
            source.last_error = None
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            source.error_count = (source.error_count or 0) + 1
            source.last_error = str(exc)
            self.db.add(source)
            self.db.commit()
            stats["errors_count"] += 1
            stats["errors"].append(
                {
                    "source_id": source.id,
                    "source": source.title,
                    "url": source.url,
                    "error_type": exc.__class__.__name__,
                    "error": str(exc),
                }
            )
            logger.exception("Website ingestion failed for %s", source.title)

    def _split_new_links(self, links: list[str]) -> tuple[list[str], int]:
        if not links:
            return [], 0

        existing_links: set[str] = set()
        rows = self.db.execute(
            select(Article.url, Article.source_url, Article.canonical_url).where(
                (Article.url.in_(links))
                | (Article.source_url.in_(links))
                | (Article.canonical_url.in_(links))
            )
        )
        for row in rows:
            existing_links.update(value for value in row if value)

        new_links = [link for link in links if link not in existing_links]
        return new_links, len(links) - len(new_links)

    async def _extract_links_limited(
        self,
        links: list[str],
        concurrency: int = 6,
    ) -> list[tuple[str, Any | Exception]]:
        semaphore = asyncio.Semaphore(concurrency)

        async def extract_one(link: str) -> tuple[str, Any | Exception]:
            async with semaphore:
                try:
                    article_html = await self.client.fetch(link)
                    return link, extract_article(article_html, link)
                except Exception as exc:
                    return link, exc

        return await asyncio.gather(*(extract_one(link) for link in links))


def _looks_like_news(title: str, text: str) -> bool:
    combined = f"{title} {text}".strip()
    if len(combined) < 120:
        return False
    lowered = combined.lower()
    news_markers = ("сегодня", "заявил", "сообщил", "опубликовал", "today", "said", "reported", "announced")
    return any(marker in lowered for marker in news_markers) or bool(title and len(text) >= 300)
