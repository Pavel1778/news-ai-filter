from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class MediaAssetRead(BaseModel):
    id: int
    article_id: int
    telegram_message_id: int | None
    source_id: int
    local_path: str | None
    original_filename: str | None
    mime_type: str | None
    width: int | None
    height: int | None
    file_size: int | None
    media_kind: str
    grouped_id: str | None
    perceptual_hash: str | None
    is_selected: bool
    media_score: float
    reject_reason: str | None
    selection_reason: str | None
    confidence: float
    created_at: datetime
    public_url: str | None = None

    model_config = {"from_attributes": True}


class ManualMediaSelect(BaseModel):
    media_id: int

