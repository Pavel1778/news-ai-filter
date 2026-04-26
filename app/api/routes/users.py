from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import db_session
from app.models.news import Article
from app.personalization.user_profile_service import UserProfileService


router = APIRouter(prefix="/users", tags=["users"])


class PreferenceUpdate(BaseModel):
    interests: list[str] | None = None
    language: str | None = None
    only_important: bool | None = None
    summary_length: str | None = Field(default=None, pattern="^(short|medium|detailed)$")
    disliked_source_ids: list[int] | None = None


class UserEventCreate(BaseModel):
    article_id: int = Field(ge=1)
    action: str = Field(pattern="^(open|save|unsave|hide|less_like|more_like)$")


@router.get("/me")
def get_current_user_stub() -> dict:
    profile = UserProfileService().get_profile()
    return {"id": 1, "display_name": "MVP user", "preferences": profile}


@router.get("/me/preferences")
def get_preferences() -> dict:
    return UserProfileService().get_profile()


@router.patch("/me/preferences")
def update_preferences(payload: PreferenceUpdate) -> dict:
    return UserProfileService().update_preferences(payload.model_dump(exclude_unset=True))


@router.post("/me/events")
def record_user_event(payload: UserEventCreate, db: Session = Depends(db_session)) -> dict:
    article = db.scalar(
        select(Article)
        .options(selectinload(Article.source))
        .where(Article.id == payload.article_id)
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    try:
        profile = UserProfileService().record_event(article, payload.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "profile": profile}
