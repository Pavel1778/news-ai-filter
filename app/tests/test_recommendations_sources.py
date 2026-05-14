from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.auth import _make_token
from app.api.dependencies import db_session
from app.core.encryption import encrypt_secret
from app.db.base import Base
from app.main import app
from app.models import news, parser, preferences, recommendations, source, user, user_events  # noqa: F401
from app.models.recommendations import UserSourceSubscription, UserTelegramSession
from app.models.source import Source
from app.models.user import User


def _client_with_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()

    def override_db():
        yield db

    app.dependency_overrides[db_session] = override_db
    return TestClient(app), db


def test_recommendation_sources_are_limited_to_current_users_telegram_catalog(monkeypatch):
    client, db = _client_with_db()
    try:
        async def fake_warm(*args, **kwargs):
            return {"skipped": True, "reason": "test"}

        monkeypatch.setattr("app.api.routes.recommendations._warm_user_recommendation_sources", fake_warm)

        current_user = User(email="me@example.com", display_name="me")
        other_user = User(email="other@example.com", display_name="other")
        db.add_all([current_user, other_user])
        db.commit()
        db.refresh(current_user)
        db.refresh(other_user)
        token = _make_token(current_user)

        own_source = Source(title="My Channel", name="My Channel", username="my_channel", type="telegram")
        own_tgid_source = Source(
            title="Private Public Channel",
            name="Private Public Channel",
            username=None,
            invite_link="tgid:123456",
            type="telegram",
        )
        other_source = Source(title="Other Channel", name="Other Channel", username="other_channel", type="telegram")
        other_tgid_source = Source(
            title="Other Private Channel",
            name="Other Private Channel",
            username=None,
            invite_link="tgid:999999",
            type="telegram",
        )
        rss_source = Source(title="RBC", name="RBC", username="rss_rbc", type="rss")
        db.add_all([own_source, own_tgid_source, other_source, other_tgid_source, rss_source])
        db.commit()

        db.add(
            UserTelegramSession(
                user_id=current_user.id,
                session_encrypted=encrypt_secret("fake-session"),
                status="active",
                is_active=True,
            )
        )
        db.add(UserSourceSubscription(user_id=current_user.id, source_id=own_source.id, enabled=False))
        db.add(UserSourceSubscription(user_id=current_user.id, source_id=own_tgid_source.id, enabled=False))
        db.add(UserSourceSubscription(user_id=other_user.id, source_id=other_source.id, enabled=True))
        db.add(UserSourceSubscription(user_id=other_user.id, source_id=other_tgid_source.id, enabled=True))
        db.add(UserSourceSubscription(user_id=current_user.id, source_id=rss_source.id, enabled=True))
        db.commit()

        response = client.get("/recommendations/sources", headers={"authorization": f"Bearer {token}"})
        assert response.status_code == 200
        payload = response.json()
        assert {item["title"] for item in payload["items"]} == {"My Channel", "Private Public Channel"}
        assert payload["selected_source_ids"] == []

        update = client.post(
            "/recommendations/sources",
            headers={"authorization": f"Bearer {token}"},
            json={"source_ids": [own_source.id, own_tgid_source.id, other_source.id, other_tgid_source.id, rss_source.id]},
        )
        assert update.status_code == 200
        assert update.json()["selected_source_ids"] == [own_source.id, own_tgid_source.id]
    finally:
        app.dependency_overrides.clear()
