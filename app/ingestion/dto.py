from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(slots=True)
class IngestStats:
    sources_processed: int = 0
    articles_found: int = 0
    articles_created: int = 0
    articles_skipped_duplicates: int = 0
    articles_rejected: int = 0
    errors_count: int = 0
    logs: list[dict] = field(default_factory=list)

    def add(self, other: "IngestStats") -> None:
        self.sources_processed += other.sources_processed
        self.articles_found += other.articles_found
        self.articles_created += other.articles_created
        self.articles_skipped_duplicates += other.articles_skipped_duplicates
        self.articles_rejected += other.articles_rejected
        self.errors_count += other.errors_count
        self.logs.extend(other.logs)

    def as_dict(self) -> dict:
        return {
            "sources_processed": self.sources_processed,
            "articles_found": self.articles_found,
            "articles_created": self.articles_created,
            "articles_skipped_duplicates": self.articles_skipped_duplicates,
            "articles_rejected": self.articles_rejected,
            "errors_count": self.errors_count,
        }


@dataclass(slots=True)
class ParsedArticle:
    source_id: int
    external_id: str | None
    url: str | None
    canonical_url: str | None
    title: str
    raw_text: str
    clean_text: str
    summary: str = ""
    image_url: str | None = None
    published_at: datetime | None = None
    published_at_is_estimated: bool = False
    author: str | None = None
    topic: str | None = None
    language: str = "ru"
    telegram_channel_id: int | None = None
    telegram_message_id: int | None = None
    views_count: int = 0
    reactions_count: int = 0
    forwards_count: int = 0
    raw_payload: dict | None = None
