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


@router.post("/run")
async def run_parser(payload: ParserRunRequest | None = None, db: Session = Depends(db_session)) -> dict:
    global _last_parser_run
    settings = get_settings()
    now = monotonic()
    if now - _last_parser_run < settings.parser_run_min_interval_seconds:
        raise HTTPException(status_code=429, detail="Parser run is rate limited")
    _last_parser_run = now
    limit = payload.limit if payload else None
    return await IngestionLoader(db).run(limit=limit)

