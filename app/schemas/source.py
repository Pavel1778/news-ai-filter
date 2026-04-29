from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator


class SourceBase(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=1024)
    rss_url: str | None = Field(default=None, max_length=1024)
    invite_link: str | None = Field(default=None, max_length=512)
    type: str = "telegram"
    is_active: bool = True
    trust_score: float = Field(default=10.0, ge=0, le=100)
    language: str = "ru"

    @model_validator(mode="after")
    def validate_identifier(self) -> "SourceBase":
        if not self.title and self.name:
            self.title = self.name
        if not self.name and self.title:
            self.name = self.title
        if self.type == "rss" and not self.rss_url and self.invite_link:
            self.rss_url = self.invite_link
        if self.type == "rss" and not self.invite_link and self.rss_url:
            self.invite_link = self.rss_url
        if self.type == "telegram" and not self.username and not self.invite_link:
            raise ValueError("username or invite_link is required for Telegram source")
        if self.type == "rss" and not self.rss_url and not self.invite_link:
            raise ValueError("rss_url or invite_link must contain RSS feed URL for RSS source")
        if self.type == "website" and not self.url:
            raise ValueError("url is required for website source")
        return self


class SourceCreate(SourceBase):
    pass


class SourceUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, max_length=255)
    url: str | None = Field(default=None, max_length=1024)
    rss_url: str | None = Field(default=None, max_length=1024)
    invite_link: str | None = Field(default=None, max_length=512)
    is_active: bool | None = None
    trust_score: float | None = Field(default=None, ge=0, le=100)
    language: str | None = None


class SourceRead(SourceBase):
    id: int
    last_parsed_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    error_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
