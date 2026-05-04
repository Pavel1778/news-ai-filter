from __future__ import annotations

from app.db.session import SessionLocal
from app.ingestion.parsers.telegram_parser import TelegramParser
from app.ingestion.rss.rss_pipeline import RSSPipeline


def main() -> None:
    with SessionLocal() as db:
        RSSPipeline(db).ensure_default_sources()
        TelegramParser(db).ensure_default_sources()
        print({"ok": True, "seeded": "sources"})


if __name__ == "__main__":
    main()
