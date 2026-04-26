from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import db_session, serialize_media
from app.models.news import Article, MediaAsset
from app.schemas.media import ManualMediaSelect, MediaAssetRead


router = APIRouter(prefix="/debug", tags=["debug"])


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
