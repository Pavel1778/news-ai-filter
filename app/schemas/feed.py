from __future__ import annotations

from pydantic import BaseModel


class FeedFilters(BaseModel):
    topic: str | None = None
    period: str = "24h"
    only_important: bool = False
    source_id: int | None = None
    language: str | None = None
    limit: int = 30
    offset: int = 0

