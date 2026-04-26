from __future__ import annotations

import base64
import hashlib
import hmac
import json
from time import time
from typing import Any

from app.config import get_settings


def create_session_token(payload: dict[str, Any], ttl_seconds: int = 86400) -> str:
    body = {**payload, "exp": int(time()) + ttl_seconds}
    encoded = base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":")).encode()).decode()
    signature = _sign(encoded)
    return f"{encoded}.{signature}"


def verify_session_token(token: str) -> dict[str, Any] | None:
    try:
        encoded, signature = token.rsplit(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(_sign(encoded), signature):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(encoded.encode()))
    except (json.JSONDecodeError, ValueError):
        return None
    if int(payload.get("exp", 0)) < int(time()):
        return None
    return payload


def _sign(value: str) -> str:
    settings = get_settings()
    secret = settings.telegram_api_hash or settings.database_url
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()
