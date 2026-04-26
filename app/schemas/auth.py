from __future__ import annotations

from pydantic import BaseModel, Field


class TelegramCodeConfirm(BaseModel):
    code: str = Field(min_length=2, max_length=32)


class AuthStateRead(BaseModel):
    configured: bool
    authorized: bool
    message: str
    phone_code_hash: str | None = None
