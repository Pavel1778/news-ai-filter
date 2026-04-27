from __future__ import annotations

from time import monotonic

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dependencies import db_session
from app.config import get_settings
from app.ingestion.loader import IngestionLoader


router = APIRouter(prefix="/parser", tags=["parser"])
_last_parser_run: float = 0


class ParserRunRequest(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=100)
    preset: str | None = Field(default=None, max_length=64)
    instruction: str | None = Field(default=None, max_length=500)
    source_usernames: list[str] | None = Field(default=None, max_length=50)


@router.post("/run")
async def run_parser(payload: ParserRunRequest | None = None, db: Session = Depends(db_session)) -> dict:
    global _last_parser_run
    settings = get_settings()
    now = monotonic()
    if now - _last_parser_run < settings.parser_run_min_interval_seconds:
        raise HTTPException(status_code=429, detail="Parser run is rate limited")
    _last_parser_run = now
    limit = payload.limit if payload else None
    preset = payload.preset if payload else None
    instruction = payload.instruction if payload else None
    source_usernames = payload.source_usernames if payload else None
    if not preset and not instruction and not source_usernames:
        return await IngestionLoader(db).run_all_presets(limit=limit)
    return await IngestionLoader(db).run(
        limit=limit,
        preset=preset,
        instruction=instruction,
        source_usernames=source_usernames,
    )
