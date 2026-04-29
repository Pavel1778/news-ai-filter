from __future__ import annotations

from sqlalchemy.orm import Session

from app.api.routes.articles import list_articles


class FeedService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_feed(
        self,
        topic: str | None = None,
        period: str = "24h",
        only_important: bool = False,
        source_id: int | None = None,
        language: str | None = None,
        preset: str | None = None,
        search: str | None = None,
        instruction: str | None = None,
        summary_size: str = "medium",
        remove_clickbait: bool = True,
        diversify: bool = True,
        limit: int = 30,
        offset: int = 0,
    ) -> dict:
        return list_articles(
            topic=topic,
            period=period,
            only_important=only_important,
            source_id=source_id,
            language=language,
            preset=preset,
            search=search,
            instruction=instruction,
            summary_size=summary_size,
            remove_clickbait=remove_clickbait,
            diversify=diversify,
            limit=limit,
            offset=offset,
            db=self.db,
        )
