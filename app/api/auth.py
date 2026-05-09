from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.routes import auth as telegram_auth
from app.api.dependencies import db_session
from app.config import get_settings
from app.models.user import User


router = APIRouter(tags=["auth"])
router.include_router(telegram_auth.router)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TOKEN_TTL_DAYS = 30


class CaptchaRead(BaseModel):
    id: str
    question: str
    provider: str = "local"
    site_key: str | None = None


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    password_repeat: str = Field(min_length=8, max_length=128)
    captcha_id: str = Field(min_length=1, max_length=2048)
    captcha_answer: str = Field(default="", max_length=20)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)


@router.get("/auth/google/login")
def google_login_stub() -> dict:
    return {
        "provider": "google",
        "enabled": False,
        "message": "Google OAuth boundary is reserved for production auth.",
    }


@router.get("/auth/captcha", response_model=CaptchaRead)
def captcha() -> CaptchaRead:
    settings = get_settings()
    if settings.captcha_provider == "turnstile":
        return CaptchaRead(id="", question="", provider="turnstile", site_key=settings.turnstile_site_key)
    left = secrets.randbelow(8) + 2
    right = secrets.randbelow(8) + 2
    captcha_id = _make_captcha_id(str(left + right))
    return CaptchaRead(id=captcha_id, question=f"{left} + {right}")


@router.post("/auth/register")
def register(payload: RegisterRequest, request: Request, db: Session = Depends(db_session)) -> dict:
    email = _normalize_email(payload.email)
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Введите нормальную почту")
    if payload.password != payload.password_repeat:
        raise HTTPException(status_code=422, detail="Пароли не совпадают")
    if not _strong_enough_password(payload.password):
        raise HTTPException(status_code=422, detail="Пароль должен быть от 8 символов и содержать буквы и цифры")
    if not _verify_captcha(payload.captcha_id, payload.captcha_answer, request):
        raise HTTPException(status_code=422, detail="Капча решена неверно")

    existing = db.scalar(select(User).where(User.email == email))
    if existing:
        raise HTTPException(status_code=409, detail="Аккаунт с такой почтой уже есть")

    user = User(
        email=email,
        display_name=email.split("@", 1)[0],
        password_hash=_hash_password(payload.password),
        last_login_at=datetime.now(tz=UTC),
    )
    db.add(user)
    _commit_auth_write(db, user)
    db.refresh(user)
    return {"token": _make_token(user), "user": _serialize_user(user)}


@router.post("/auth/login")
def login(payload: LoginRequest, db: Session = Depends(db_session)) -> dict:
    email = _normalize_email(payload.email)
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.password_hash or not _verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Неверная почта или пароль")
    return {"token": _make_token(user), "user": _serialize_user(user)}


@router.get("/auth/me")
def me(authorization: str | None = Header(default=None), db: Session = Depends(db_session)) -> dict:
    user_id = _user_id_from_header(authorization)
    if user_id is None:
        return {"authenticated": False, "user": None}
    user = db.get(User, user_id)
    if not user:
        return {"authenticated": False, "user": None}
    return {"authenticated": True, "user": _serialize_user(user)}


@router.post("/auth/logout")
def logout() -> dict:
    return {"ok": True}


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _strong_enough_password(value: str) -> bool:
    return len(value) >= 8 and any(char.isalpha() for char in value) and any(char.isdigit() for char in value)


def _commit_auth_write(db: Session, instance: object | None = None) -> None:
    for attempt in range(3):
        try:
            db.commit()
            return
        except OperationalError as exc:
            db.rollback()
            is_locked = "database is locked" in str(exc).lower()
            if not is_locked or attempt == 2:
                raise HTTPException(
                    status_code=503,
                    detail="База занята, попробуйте еще раз через пару секунд",
                ) from exc
            if instance is not None:
                db.add(instance)
            time.sleep(0.12 * (attempt + 1))


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 220_000)
    return f"pbkdf2_sha256$220000${salt}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), int(rounds))
    return hmac.compare_digest(digest.hex(), expected)


def _verify_captcha(captcha_id: str, answer: str, request: Request | None = None) -> bool:
    settings = get_settings()
    if settings.captcha_provider == "turnstile":
        return _verify_turnstile(captcha_id, request)
    try:
        body, signature = captcha_id.split(".", 1)
    except ValueError:
        return False
    if not hmac.compare_digest(_sign(body), signature):
        return False
    try:
        payload = json.loads(_unb64(body).decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return False
    if int(payload.get("exp") or 0) < int(datetime.now(tz=UTC).timestamp()):
        return False
    expected = str(payload.get("digest") or "")
    salt = str(payload.get("salt") or "")
    actual = _captcha_digest(answer.strip(), salt)
    return hmac.compare_digest(expected, actual)


def _verify_turnstile(token: str, request: Request | None = None) -> bool:
    token = token.strip()
    if not token:
        return False
    settings = get_settings()
    if _is_turnstile_test_secret(settings.turnstile_secret_key):
        return token != "wrong-token"
    data = {"secret": settings.turnstile_secret_key, "response": token}
    if request and request.client and request.client.host:
        data["remoteip"] = request.client.host
    try:
        response = httpx.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data=data,
            timeout=8,
            trust_env=False,
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return False
    return bool(payload.get("success"))


def _is_turnstile_test_secret(value: str) -> bool:
    return value in {
        "1x0000000000000000000000000000000AA",
        "2x0000000000000000000000000000000AA",
        "3x0000000000000000000000000000000AA",
    }


def _make_captcha_id(answer: str) -> str:
    salt = secrets.token_hex(8)
    payload = {
        "salt": salt,
        "digest": _captcha_digest(answer, salt),
        "exp": int((datetime.now(tz=UTC) + timedelta(minutes=10)).timestamp()),
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    return f"{body}.{_sign(body)}"


def _captcha_digest(answer: str, salt: str) -> str:
    secret = get_settings().secret_key or "pixelnews-local-dev-secret"
    return hmac.new(secret.encode("utf-8"), f"{salt}:{answer}".encode("utf-8"), hashlib.sha256).hexdigest()


def _make_token(user: User) -> str:
    expires_at = datetime.now(tz=UTC) + timedelta(days=TOKEN_TTL_DAYS)
    payload = {
        "sub": user.id,
        "email": user.email,
        "exp": int(expires_at.timestamp()),
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    signature = _sign(body)
    return f"{body}.{signature}"


def _user_id_from_header(authorization: str | None) -> int | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    try:
        body, signature = token.split(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(_sign(body), signature):
        return None
    try:
        payload = json.loads(_unb64(body).decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(payload.get("exp") or 0) < int(datetime.now(tz=UTC).timestamp()):
        return None
    try:
        return int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        return None


def _sign(body: str) -> str:
    secret = (get_settings().secret_key or "pixelnews-local-dev-secret").encode("utf-8")
    return _b64(hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest())


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name or (user.email.split("@", 1)[0] if user.email else "Пользователь"),
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }
