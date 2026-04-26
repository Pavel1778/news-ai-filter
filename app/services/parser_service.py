from __future__ import annotations

from sqlalchemy.orm import Session

from app.ingestion.loader import IngestionLoader


class ParserService:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def run(self, limit: int | None = None) -> dict:
        return await IngestionLoader(self.db).run(limit=limit)
