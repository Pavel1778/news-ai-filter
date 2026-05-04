from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies import db_session
from app.api.routes.articles import list_articles
from app.personalization.presets import list_presets


router = APIRouter(prefix="/feed", tags=["feed"])


@router.get("")
def get_feed(
    topic: str | None = None,
    period: str = Query(default="24h", pattern="^(24h|7d|all)$"),
    only_important: bool = False,
    source_id: int | None = None,
    language: str | None = None,
    preset: str | None = Query(default=None, max_length=64),
    search: str | None = Query(default=None, max_length=300),
    instruction: str | None = Query(default=None, max_length=500),
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    ai_edit: bool = False,
    remove_clickbait: bool = True,
    diversify: bool = True,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    return list_articles(
        topic=topic,
        period=period,
        only_important=only_important,
        source_id=source_id,
        language=language,
        preset=preset,
        search=search,
        instruction=instruction,
        summary_size=summary_size,
        ai_edit=ai_edit,
        remove_clickbait=remove_clickbait,
        diversify=diversify,
        limit=limit,
        offset=offset,
        db=db,
    )


@router.get("/presets")
def get_presets() -> dict:
    return {"items": list_presets()}
