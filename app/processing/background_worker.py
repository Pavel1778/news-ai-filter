from __future__ import annotations

import json
from hashlib import sha1
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.ingestion.rss.rss_client import RSSClient
from app.models.news import Article
from app.processing.media_selector import MediaCandidate
from app.processing.pipeline import ProcessingPipeline
from app.utils.logger import get_logger


logger = get_logger(__name__)


class BackgroundArticleProcessor:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def process_pending(self, limit: int = 20, *, ignore_parser_lock: bool = False) -> dict[str, Any]:
        articles = list(
            self.db.scalars(
                select(Article)
                .options(selectinload(Article.source))
                .where(Article.status == "raw")
                .order_by(Article.published_at.desc())
                .limit(limit)
            )
        )
        stats = {"picked": len(articles), "processed": 0, "failed": 0, "media_found": 0, "media_selected": 0}
        if not articles:
            return stats

        pipeline = ProcessingPipeline(self.db)
        async with RSSClient() as rss_client:
            for article in articles:
                try:
                    candidates = await self._media_candidates(article, rss_client)
                    stats["media_found"] += len(candidates)
                    pipeline.process_article(article, candidates)
                    stats["media_selected"] += 1 if article.selected_media_id else 0
                    stats["processed"] += 1
                    self.db.commit()
                except Exception:
                    self.db.rollback()
                    stats["failed"] += 1
                    logger.exception("Background processing failed for article %s", article.id)
        return stats

    async def _media_candidates(self, article: Article, rss_client: RSSClient) -> list[MediaCandidate]:
        payload = _raw_payload(article)
        urls = [url for url in payload.get("media_urls", []) if isinstance(url, str)][:4]
        if not urls:
            return []

        candidates: list[MediaCandidate] = []
        for index, url in enumerate(urls):
            probe = await rss_client.probe_image(url)
            candidates.append(
                MediaCandidate(
                    telegram_message_id=article.telegram_message_id,
                    source_id=article.source_id,
                    local_path=url,
                    original_filename=f"rss-image-{index}.jpg",
                    mime_type=probe.mime_type or _mime_from_url(url),
                    width=probe.width,
                    height=probe.height,
                    file_size=probe.file_size,
                    media_kind="rss_image",
                    perceptual_hash=sha1(url.encode("utf-8")).hexdigest()[:24],
                    has_caption=bool(article.raw_text),
                    from_web_preview=True,
                )
            )
        return candidates


def _raw_payload(article: Article) -> dict[str, Any]:
    if not article.raw_payload:
        return {}
    try:
        payload = json.loads(article.raw_payload)
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _mime_from_url(url: str) -> str | None:
    lowered = url.split("?", 1)[0].lower()
    if lowered.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lowered.endswith(".png"):
        return "image/png"
    if lowered.endswith(".webp"):
        return "image/webp"
    return None


def _parser_is_running() -> bool:
    lock_path = get_settings().queue_dir / "parser-run.lock"
    if not lock_path.exists():
        return False
    try:
        age_seconds = lock_path.stat().st_mtime
    except OSError:
        return False
    # Parser lock TTL is intentionally duplicated here to avoid importing API routes
    # into the background worker and creating a circular dependency.
    import time

    if time.time() - age_seconds > 45 * 60:
        try:
            lock_path.unlink()
        except OSError:
            pass
        return False
    return True
