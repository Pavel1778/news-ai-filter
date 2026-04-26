from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.source import Source
from app.schemas.source import SourceCreate, SourceUpdate


class SourceService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_sources(self) -> list[Source]:
        return list(self.db.scalars(select(Source).order_by(Source.id)).all())

    def create_source(self, payload: SourceCreate) -> Source:
        source = Source(**payload.model_dump())
        self.db.add(source)
        self.db.commit()
        self.db.refresh(source)
        return source

    def update_source(self, source: Source, payload: SourceUpdate) -> Source:
        for key, value in payload.model_dump(exclude_unset=True).items():
            setattr(source, key, value)
        self.db.commit()
        self.db.refresh(source)
        return source
