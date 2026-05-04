from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.media import MediaAssetRead
from app.schemas.source import SourceRead


class ArticleRead(BaseModel):
    id: int
    source_id: int
    telegram_message_id: int | None
    telegram_channel_id: int | None
    title: str
    raw_text: str
    clean_text: str
    summary: str
    image_url: str | None = None
    fallback_image_url: str | None = None
    language: str
    topic: str
    published_at: datetime
    views_count: int
    reactions_count: int
    forwards_count: int
    source_url: str | None
    status: str
    importance_score: float
    relevance_score: float
    final_score: float
    dedup_cluster_id: int | None
    selected_media_id: int | None
    why_in_feed: str
    bullet_points: list[str] = Field(default_factory=list)
    fact_check: dict = Field(default_factory=dict)
    clickbait_score: int = 0
    is_clickbait: bool = False
    cluster_size: int = 1
    cluster_sources: list[str] = Field(default_factory=list)
    related_urls: list[str] = Field(default_factory=list)
    ai_filter_reason: str | None = None
    ai_editor: dict | None = None
    matched_reason: str | None = None
    selected_media: MediaAssetRead | None = None
    source: SourceRead | None = None

    model_config = {"from_attributes": True}


class ArticleListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ArticleRead]
