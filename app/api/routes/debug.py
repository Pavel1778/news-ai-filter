from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import db_session, serialize_media
from app.config import get_settings
from app.api.routes.parser import _expire_stale_parser_runs
from app.ingestion.parsers.telegram_parser import TelegramClientService
from app.models.news import Article, MediaAsset
from app.models.parser import ParserError, ParserRun
from app.models.source import Source
from app.schemas.media import ManualMediaSelect, MediaAssetRead


router = APIRouter(prefix="/debug", tags=["debug"])


@router.get("/db-status")
def db_status(db: Session = Depends(db_session)) -> dict:
    db.execute(text("select 1"))
    sources_count = db.scalar(select(func.count(Source.id))) or 0
    articles_count = db.scalar(select(func.count(Article.id))) or 0
    last_run = db.scalar(select(ParserRun).order_by(ParserRun.started_at.desc()).limit(1))
    return {
        "database": "ok",
        "sources": sources_count,
        "articles": articles_count,
        "last_parser_run": _serialize_parser_run(last_run),
    }


@router.get("/parser-status")
def parser_status(db: Session = Depends(db_session)) -> dict:
    settings = get_settings()
    _expire_stale_parser_runs(db, settings)
    latest_run = db.scalar(select(ParserRun).order_by(ParserRun.started_at.desc()).limit(1))
    latest_success = db.scalar(
        select(ParserRun)
        .where(ParserRun.status == "success")
        .order_by(ParserRun.finished_at.desc())
        .limit(1)
    )
    latest_error = db.scalar(select(ParserError).order_by(ParserError.created_at.desc()).limit(1))
    latest_processed_article = db.scalar(
        select(Article)
        .where(Article.status == "processed")
        .order_by(Article.updated_at.desc())
        .limit(1)
    )
    return {
        "worker": {
            "mode": "compose-service",
            "enabled": True,
            "last_successful_processing": latest_processed_article.updated_at if latest_processed_article else None,
        },
        "scheduler": {
            "mode": "compose-service",
            "enabled": True,
            "schedule_minutes": settings.parser_schedule_minutes,
            "default_period": settings.parser_default_period,
        },
        "latest_parser_run": _serialize_parser_run(latest_run),
        "last_successful_run": _serialize_parser_run(latest_success),
        "last_error": _serialize_parser_error(latest_error),
    }


@router.get("/telegram-status")
async def telegram_status() -> dict:
    try:
        import asyncio

        return await asyncio.wait_for(TelegramClientService().status(), timeout=15)
    except TimeoutError:
        return {
            "configured": TelegramClientService().is_configured(),
            "session_exists": TelegramClientService().session_exists(),
            "authorized": False,
            "active_account": None,
            "last_telegram_error": "TimeoutError",
        }


@router.get("/articles/{article_id}/media", response_model=list[MediaAssetRead])
def get_article_media(article_id: int, db: Session = Depends(db_session)) -> list[dict]:
    article = db.scalar(
        select(Article).options(selectinload(Article.media_assets)).where(Article.id == article_id)
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    return [serialize_media(asset) for asset in article.media_assets]


@router.post("/articles/{article_id}/media/select", response_model=MediaAssetRead)
def select_article_media(
    article_id: int,
    payload: ManualMediaSelect,
    db: Session = Depends(db_session),
) -> dict:
    article = db.scalar(
        select(Article).options(selectinload(Article.media_assets)).where(Article.id == article_id)
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    media = db.get(MediaAsset, payload.media_id)
    if not media or media.article_id != article.id:
        raise HTTPException(status_code=404, detail="Media asset not found for article")
    for asset in article.media_assets:
        if asset.id == media.id:
            asset.is_selected = True
            asset.selection_reason = "manual_override"
            asset.reject_reason = None
        elif asset.is_selected:
            asset.is_selected = False
            asset.reject_reason = "manual_override_changed_selection"
    article.selected_media_id = media.id
    db.commit()
    db.refresh(media)
    return serialize_media(media)


def _serialize_parser_run(item: ParserRun | None) -> dict | None:
    if not item:
        return None
    return {
        "id": item.id,
        "started_at": item.started_at,
        "finished_at": item.finished_at,
        "period": item.period,
        "status": item.status,
        "sources_processed": item.sources_processed,
        "articles_found": item.articles_found,
        "articles_created": item.articles_created,
        "errors_count": item.errors_count,
    }


def _serialize_parser_error(item: ParserError | None) -> dict | None:
    if not item:
        return None
    return {
        "id": item.id,
        "parser_run_id": item.parser_run_id,
        "source_id": item.source_id,
        "url": item.url,
        "error_type": item.error_type,
        "error_message": item.error_message,
        "created_at": item.created_at,
    }
