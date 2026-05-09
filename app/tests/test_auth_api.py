from __future__ import annotations

import re

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import db_session
from app.db.base import Base
from app.main import app
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401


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


def test_register_login_and_me_with_captcha():
    client, _db = _client_with_db()
    try:
        captcha = client.get("/auth/captcha")
        assert captcha.status_code == 200
        captcha_payload = captcha.json()
        assert captcha_payload["provider"] == "local"
        match = re.match(r"(\d+) \+ (\d+)", captcha_payload["question"])
        assert match
        captcha_answer = str(int(match.group(1)) + int(match.group(2)))

        response = client.post(
            "/auth/register",
            json={
                "email": "USER@example.com",
                "password": "Password123",
                "password_repeat": "Password123",
                "captcha_id": captcha_payload["id"],
                "captcha_answer": captcha_answer,
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["token"]
        assert payload["user"]["email"] == "user@example.com"

        me = client.get("/auth/me", headers={"authorization": f"Bearer {payload['token']}"})
        assert me.status_code == 200
        assert me.json()["authenticated"] is True

        login = client.post("/auth/login", json={"email": "user@example.com", "password": "Password123"})
        assert login.status_code == 200
        assert login.json()["token"]
    finally:
        app.dependency_overrides.clear()


def test_register_rejects_wrong_captcha():
    client, _db = _client_with_db()
    try:
        captcha = client.get("/auth/captcha").json()
        response = client.post(
            "/auth/register",
            json={
                "email": "bad@example.com",
                "password": "Password123",
                "password_repeat": "Password123",
                "captcha_id": captcha["id"],
                "captcha_answer": "999",
            },
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.clear()
