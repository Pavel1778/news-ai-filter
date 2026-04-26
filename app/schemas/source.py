from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class SourceBase(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    username: str | None = Field(default=None, max_length=255)
    invite_link: str | None = Field(default=None, max_length=512)
    type: str = "telegram"
    is_active: bool = True
    trust_score: float = Field(default=10.0, ge=0, le=100)
    language: str = "ru"

    @model_validator(mode="after")
    def validate_identifier(self) -> "SourceBase":
        if self.type == "telegram" and not self.username and not self.invite_link:
            raise ValueError("username or invite_link is required for Telegram source")
        if self.type == "rss" and not self.invite_link:
            raise ValueError("invite_link must contain RSS feed URL for RSS source")
        return self


class SourceCreate(SourceBase):
    pass


class SourceUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, max_length=255)
    invite_link: str | None = Field(default=None, max_length=512)
    is_active: bool | None = None
    trust_score: float | None = Field(default=None, ge=0, le=100)
    language: str | None = None


class SourceRead(SourceBase):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
