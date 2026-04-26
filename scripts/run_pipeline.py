from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal, init_db
from app.models.news import Article
from app.processing.pipeline import ProcessingPipeline


def main() -> None:
    init_db()
    with SessionLocal() as db:
        pipeline = ProcessingPipeline(db)
        articles = db.scalars(select(Article).where(Article.status == "raw")).all()
        for article in articles:
            pipeline.process_article(article)
        db.commit()
        print({"processed": len(articles)})


if __name__ == "__main__":
    main()
