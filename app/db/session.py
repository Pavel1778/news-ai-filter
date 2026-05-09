from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.base import Base


settings = get_settings()

sqlite_timeout_seconds = max(settings.sqlite_busy_timeout_ms / 1000, 0.5)
connect_args = (
    {"check_same_thread": False, "timeout": sqlite_timeout_seconds}
    if settings.database_url.startswith("sqlite")
    else {}
)

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA busy_timeout={settings.sqlite_busy_timeout_ms}")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app.models import news, parser, preferences, source, user, user_events  # noqa: F401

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
            _add_column(connection, source_columns, "sources", "name", "VARCHAR(255)")
            _add_column(connection, source_columns, "sources", "url", "VARCHAR(1024)")
            _add_column(connection, source_columns, "sources", "rss_url", "VARCHAR(1024)")
            _add_column(connection, source_columns, "sources", "last_parsed_at", "DATETIME")
            _add_column(connection, source_columns, "sources", "last_success_at", "DATETIME")
            _add_column(connection, source_columns, "sources", "last_error", "TEXT")
            _add_column(connection, source_columns, "sources", "error_count", "INTEGER NOT NULL DEFAULT 0")
            _add_column(connection, source_columns, "sources", "last_message_id", "INTEGER")
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_sources_last_parsed_at ON sources (last_parsed_at)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_sources_last_message_id ON sources (last_message_id)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_sources_last_success_at ON sources (last_success_at)"))
        if "articles" in tables:
            article_columns = {column["name"] for column in inspector.get_columns("articles")}
            _add_column(connection, article_columns, "articles", "external_id", "VARCHAR(512)")
            _add_column(connection, article_columns, "articles", "url", "VARCHAR(1024)")
            _add_column(connection, article_columns, "articles", "canonical_url", "VARCHAR(1024)")
            _add_column(connection, article_columns, "articles", "image_url", "VARCHAR(1024)")
            _add_column(connection, article_columns, "articles", "search_vector", "TEXT NOT NULL DEFAULT ''")
            _add_column(connection, article_columns, "articles", "embedding", "TEXT")
            _add_column(connection, article_columns, "articles", "keywords", "TEXT NOT NULL DEFAULT ''")
            _add_column(connection, article_columns, "articles", "entities", "TEXT NOT NULL DEFAULT ''")
            _add_column(connection, article_columns, "articles", "author", "VARCHAR(255)")
            _add_column(connection, article_columns, "articles", "published_at_is_estimated", "BOOLEAN NOT NULL DEFAULT 0")
            _add_column(connection, article_columns, "articles", "reject_reason", "TEXT")
            _add_column(connection, article_columns, "articles", "content_hash", "VARCHAR(64)")
            _add_column(connection, article_columns, "articles", "raw_payload", "TEXT NOT NULL DEFAULT ''")
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_text_hash ON articles (text_hash)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_source_url ON articles (source_url)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_url ON articles (url)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_canonical_url ON articles (canonical_url)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_content_hash ON articles (content_hash)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_external_id ON articles (external_id)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_articles_source_status_published ON articles (source_id, status, published_at)"))
        if "article_edit_cache" in tables:
            cache_columns = {column["name"] for column in inspector.get_columns("article_edit_cache")}
            _add_column(connection, cache_columns, "article_edit_cache", "source_hash", "VARCHAR(64) NOT NULL DEFAULT ''")
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_article_edit_cache_article_id ON article_edit_cache (article_id)"))
        if "users" in tables:
            user_columns = {column["name"] for column in inspector.get_columns("users")}
            _add_column(connection, user_columns, "users", "password_hash", "VARCHAR(512)")
            _add_column(connection, user_columns, "users", "last_login_at", "DATETIME")


def _add_column(connection, existing_columns: set[str], table: str, column: str, ddl: str) -> None:
    if column in existing_columns:
        return
    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
    existing_columns.add(column)
