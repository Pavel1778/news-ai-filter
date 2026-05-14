from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.ingestion.parsers.telegram_parser import TelegramClientService


router = APIRouter(prefix="/auth/telegram", tags=["telegram-auth"])


class TelegramCodeConfirm(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    password: str | None = Field(default=None, min_length=1, max_length=128)
    session_string: str = Field(min_length=1)


@router.post("/start")
async def telegram_auth_start() -> dict:
    state = await TelegramClientService().start_auth()
    return {
        "configured": state.configured,
        "authorized": state.authorized,
        "phone_code_hash": state.phone_code_hash,
        "session_string": state.session_string,
        "message": state.message,
    }


@router.post("/confirm")
async def telegram_auth_confirm(payload: TelegramCodeConfirm) -> dict:
    state = await TelegramClientService().confirm_auth(payload.code, payload.password, payload.session_string)
    return {
        "configured": state.configured,
        "authorized": state.authorized,
        "message": state.message,
    }
