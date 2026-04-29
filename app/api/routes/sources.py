from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import db_session
from app.models.source import Source
from app.schemas.source import SourceCreate, SourceRead, SourceUpdate


router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=list[SourceRead])
def list_sources(db: Session = Depends(db_session)) -> list[Source]:
    return list(db.scalars(select(Source).order_by(Source.id)).all())


@router.post("", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
def create_source(payload: SourceCreate, db: Session = Depends(db_session)) -> Source:
    if payload.username:
        existing = db.scalar(select(Source).where(Source.username == payload.username))
        if existing:
            raise HTTPException(status_code=409, detail="Source username already exists")
    data = payload.model_dump()
    data["title"] = data.get("title") or data.get("name")
    data["name"] = data.get("name") or data.get("title")
    if data.get("rss_url") and not data.get("invite_link"):
        data["invite_link"] = data["rss_url"]
    source = Source(**data)
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


@router.patch("/{source_id}", response_model=SourceRead)
def update_source(source_id: int, payload: SourceUpdate, db: Session = Depends(db_session)) -> Source:
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and "title" not in data:
        data["title"] = data["name"]
    if "title" in data and "name" not in data:
        data["name"] = data["title"]
    if "rss_url" in data and "invite_link" not in data:
        data["invite_link"] = data["rss_url"]
    for key, value in data.items():
        setattr(source, key, value)
    db.commit()
    db.refresh(source)
    return source
