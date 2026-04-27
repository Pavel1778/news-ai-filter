from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.base import Base


settings = get_settings()

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app.models import news, preferences, source, user, user_events  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_runtime_schema()


def _ensure_runtime_schema() -> None:
    if not settings.database_url.startswith("sqlite"):
        return
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        if "sources" in tables:
            source_columns = {column["name"] for column in inspector.get_columns("sources")}
            if "last_parsed_at" not in source_columns:
                connection.execute(text("ALTER TABLE sources ADD COLUMN last_parsed_at DATETIME"))
            if "last_message_id" not in source_columns:
                connection.execute(text("ALTER TABLE sources ADD COLUMN last_message_id INTEGER"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_sources_last_parsed_at ON sources (last_parsed_at)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_sources_last_message_id ON sources (last_message_id)"))
        if "articles" in tables:
            article_columns = {column["name"] for column in inspector.get_columns("articles")}
            if "raw_payload" not in article_columns:
                connection.execute(text("ALTER TABLE articles ADD COLUMN raw_payload TEXT NOT NULL DEFAULT ''"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_text_hash ON articles (text_hash)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_source_url ON articles (source_url)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_source_status_published ON articles (source_id, status, published_at)"))
