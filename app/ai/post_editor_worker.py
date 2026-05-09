from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.ai.llm_client import LLMClient
from app.ai.post_editor import PostEditorService
from app.api.dependencies import serialize_article
from app.config import Settings, get_settings
from app.models.news import Article


class BackgroundPostEditor:
    def __init__(
        self,
        db: Session,
        settings: Settings | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.service = PostEditorService(
            db,
            settings=self.settings,
            llm_client=llm_client,
            enabled_override=True,
        )

    def process_pending(
        self,
        *,
        limit: int | None = None,
        summary_sizes: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        if not force and not self.settings.ai_post_editor_background_enabled:
            return {"enabled": False, "reason": "background_disabled", "picked": 0, "attempted": 0, "generated": 0}
        if not self.service.is_available():
            return {"enabled": True, "reason": "llm_unavailable", "picked": 0, "attempted": 0, "generated": 0}

        sizes = summary_sizes or self.settings.ai_post_editor_summary_size_list
        variant_limit = max(limit or self.settings.ai_post_editor_background_batch_size, 1)
        candidates = self._candidate_articles(scan_limit=max(variant_limit * 12, 50))
        stats: dict[str, Any] = {
            "enabled": True,
            "reason": "ok",
            "summary_sizes": sizes,
            "picked": 0,
            "attempted": 0,
            "generated": 0,
            "cached": 0,
            "failed": 0,
        }

        for article in candidates:
            missing_sizes = [size for size in sizes if not self.service.has_cached(article, size)]
            if not missing_sizes:
                stats["cached"] += 1
                continue
            stats["picked"] += 1
            for size in missing_sizes:
                if stats["attempted"] >= variant_limit:
                    return stats
                stats["attempted"] += 1
                display = serialize_article(article, summary_size=size, ai_edit=False, db=self.db)
                edited = self.service.edit(
                    article,
                    title=display["title"],
                    summary=display["summary"],
                    bullet_points=display["bullet_points"],
                    summary_size=size,
                )
                if edited:
                    stats["generated"] += 0 if edited.cached else 1
                    stats["cached"] += 1 if edited.cached else 0
                else:
                    stats["failed"] += 1
        return stats

    def _candidate_articles(self, *, scan_limit: int) -> list[Article]:
        return list(
            self.db.scalars(
                select(Article)
                .options(
                    selectinload(Article.source),
                    selectinload(Article.media_assets),
                    selectinload(Article.dedup_cluster),
                )
                .where(Article.status == "processed")
                .order_by(Article.published_at.desc(), Article.id.desc())
                .limit(scan_limit)
            )
        )
