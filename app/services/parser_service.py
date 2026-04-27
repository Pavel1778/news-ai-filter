from __future__ import annotations

from sqlalchemy.orm import Session

from app.ingestion.loader import IngestionLoader


class ParserService:
    def __init__(self, db: Session) -> None:
        self.db = db

    async def run(
        self,
        limit: int | None = None,
        preset: str | None = None,
        instruction: str | None = None,
        source_usernames: list[str] | None = None,
    ) -> dict:
        return await IngestionLoader(self.db).run(
            limit=limit,
            preset=preset,
            instruction=instruction,
            source_usernames=source_usernames,
        )
