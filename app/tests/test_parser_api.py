from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.api.routes.parser as parser_routes
from app.api.dependencies import db_session
from app.db.base import Base
from app.main import app
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401


def test_parser_run_accepts_preset_and_passes_it_to_ingestion(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    captured = {}

    async def fake_run_period(self, *, period, source_ids=None, query=None, preset=None, limit=None):
        captured.update({"query": query, "preset": preset, "limit": limit, "period": period.name})
        return {
            "sources_processed": 1,
            "articles_found": 2,
            "articles_created": 1,
            "articles_skipped_duplicates": 1,
            "articles_rejected": 0,
            "errors_count": 0,
            "errors": [],
        }

    async def fake_process_pending(self, limit, *, ignore_parser_lock=False):
        return {"processed": 0, "limit": limit}

    def override_db():
        yield db

    monkeypatch.setattr(parser_routes.IngestionLoader, "run_period", fake_run_period)
    monkeypatch.setattr(parser_routes.BackgroundArticleProcessor, "process_pending", fake_process_pending)
    parser_routes._last_parser_run = 0
    parser_routes._release_parser_lock(parser_routes._parser_lock_path(parser_routes.get_settings()))
    app.dependency_overrides[db_session] = override_db
    try:
        with TestClient(app) as client:
            response = client.post("/parser/run", json={"preset": "games", "query": "Nintendo", "limit": 5})
        assert response.status_code == 200
        assert captured == {"query": "Nintendo", "preset": "games", "limit": 5, "period": "today"}
    finally:
        parser_routes._release_parser_lock(parser_routes._parser_lock_path(parser_routes.get_settings()))
        app.dependency_overrides.clear()
