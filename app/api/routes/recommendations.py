from __future__ import annotations

import json
import socket
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.api.auth import _user_id_from_header
from app.api.dependencies import db_session, serialize_article
from app.api.routes.articles import (
    _attach_semantic_fallback_images,
    _dedupe_display_representatives,
    _is_display_worthy_article,
    cluster_feed_items,
    diversify_by_source,
)
from app.config import get_settings
from app.core.encryption import decrypt_secret, encrypt_secret
from app.ingestion.periods import resolve_parse_period
from app.models.news import Article, DedupCluster
from app.models.recommendations import UserFeedItem, UserSourceSubscription, UserTelegramSession
from app.models.source import Source
from app.models.user import User
from app.personalization.user_profile_service import UserProfileService
from app.platform.remote_cache import feed_cache_client


router = APIRouter(prefix="/recommendations", tags=["recommendations"])

try:
    from telethon import TelegramClient
    from telethon.errors import PhoneCodeExpiredError, PhoneCodeInvalidError, RPCError, SessionPasswordNeededError
    from telethon.sessions import StringSession
except Exception:  # pragma: no cover
    TelegramClient = None
    PhoneCodeExpiredError = PhoneCodeInvalidError = RPCError = SessionPasswordNeededError = None
    StringSession = None


class SourceSelectionUpdate(BaseModel):
    source_ids: list[int] = Field(default_factory=list, max_length=500)


class TelegramSessionSave(BaseModel):
    string_session: str = Field(min_length=20, max_length=10000)
    phone_masked: str | None = Field(default=None, max_length=64)
    telegram_user_id: int | None = None


class TelegramStartRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=32)


class TelegramConfirmRequest(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    password: str | None = Field(default=None, max_length=128)


@router.get("/status")
def recommendations_status(
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _optional_user_id(authorization)
    if user_id is None or not db.get(User, user_id):
        return {
            "authenticated": False,
            "telegram_connected": False,
            "selected_sources_count": 0,
            "mode": "global_preview",
        }
    selected_count = db.scalar(
        select(func.count(UserSourceSubscription.id)).where(
            UserSourceSubscription.user_id == user_id,
            UserSourceSubscription.enabled.is_(True),
        )
    ) or 0
    telegram_session = db.scalar(
        select(UserTelegramSession).where(
            UserTelegramSession.user_id == user_id,
            UserTelegramSession.is_active.is_(True),
        )
    )
    return {
        "authenticated": True,
        "telegram_connected": bool(telegram_session),
        "selected_sources_count": selected_count,
        "mode": "personalized" if selected_count else "global_preview",
    }


@router.get("/sources")
def list_recommendation_sources(
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=120, ge=1, le=300),
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _optional_user_id(authorization)
    if not _active_telegram_session(db, user_id):
        return {"items": [], "selected_source_ids": [], "requires_telegram": True}
    selected_ids = _selected_source_ids(db, user_id) if user_id else set()
    filters = [Source.is_active.is_(True), Source.type.in_(["telegram", "rss", "website"])]
    if q:
        like = f"%{q.strip()}%"
        filters.append(
            or_(
                Source.title.ilike(like),
                Source.name.ilike(like),
                Source.username.ilike(like),
            )
        )
    sources = db.scalars(
        select(Source)
        .where(and_(*filters))
        .order_by(Source.trust_score.desc(), Source.last_success_at.desc().nullslast(), Source.title.asc())
        .limit(limit)
    ).all()
    article_counts = _recent_article_counts(db, [source.id for source in sources])
    return {
        "items": [
            {
                "id": source.id,
                "title": source.title,
                "name": source.name,
                "username": source.username,
                "type": source.type,
                "language": source.language,
                "trust_score": source.trust_score,
                "last_success_at": source.last_success_at,
                "selected": source.id in selected_ids,
                "recent_articles": article_counts.get(source.id, 0),
            }
            for source in sources
        ],
        "selected_source_ids": sorted(selected_ids),
    }


@router.post("/sources")
def update_recommendation_sources(
    payload: SourceSelectionUpdate,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    source_ids = _valid_source_ids(db, payload.source_ids)
    existing = db.scalars(
        select(UserSourceSubscription).where(UserSourceSubscription.user_id == user_id)
    ).all()
    by_source_id = {item.source_id: item for item in existing}
    selected = set(source_ids)
    for item in existing:
        item.enabled = item.source_id in selected
    for source_id in source_ids:
        if source_id in by_source_id:
            by_source_id[source_id].enabled = True
            by_source_id[source_id].weight = max(by_source_id[source_id].weight or 1.0, 1.0)
            continue
        db.add(UserSourceSubscription(user_id=user_id, source_id=source_id, enabled=True, weight=1.0))
    db.commit()
    return {"ok": True, "selected_source_ids": source_ids, "selected_sources_count": len(source_ids)}


@router.post("/telegram/session")
def save_telegram_session(
    payload: TelegramSessionSave,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    db.query(UserTelegramSession).filter(UserTelegramSession.user_id == user_id).update({"is_active": False})
    session = UserTelegramSession(
        user_id=user_id,
        telegram_user_id=payload.telegram_user_id,
        phone_masked=payload.phone_masked,
        session_encrypted=encrypt_secret(payload.string_session),
        status="active",
        is_active=True,
        last_used_at=datetime.now(tz=UTC),
    )
    db.add(session)
    db.commit()
    return {"ok": True, "telegram_connected": True}


@router.post("/telegram/start")
async def start_user_telegram_auth(
    payload: TelegramStartRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    _ensure_telethon_configured()
    phone = _normalize_phone(payload.phone)
    client = _telegram_client("")
    try:
        db.query(UserTelegramSession).filter(
            UserTelegramSession.user_id == user_id,
            UserTelegramSession.status == "pending",
        ).update({"is_active": False, "status": "expired"})
        db.commit()
        await client.connect()
        sent = await client.send_code_request(phone)
        db.add(
            UserTelegramSession(
                user_id=user_id,
                phone_masked=_mask_phone(phone),
                session_encrypted=encrypt_secret(
                    json.dumps(
                        {"phone": phone, "phone_code_hash": sent.phone_code_hash},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                ),
                status="pending",
                is_active=False,
                last_used_at=datetime.now(tz=UTC),
            )
        )
        db.commit()
        return {"ok": True, "phone_masked": _mask_phone(phone), "message": "Код отправлен в Telegram. Используйте самый новый код."}
    except (TimeoutError, ConnectionError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Не удалось соединиться с Telegram. Включите VPN или проверьте, что VPN работает для приложений Windows, затем попробуйте снова.",
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Telegram не отправил код: {exc.__class__.__name__}") from exc
    finally:
        await client.disconnect()


@router.post("/telegram/confirm")
async def confirm_user_telegram_auth(
    payload: TelegramConfirmRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    pending_session = db.scalar(
        select(UserTelegramSession)
        .where(UserTelegramSession.user_id == user_id, UserTelegramSession.status == "pending")
        .order_by(UserTelegramSession.created_at.desc())
    )
    if not pending_session:
        raise HTTPException(status_code=400, detail="Сначала отправьте код на номер")
    pending = _load_pending_telegram_auth(pending_session.session_encrypted)
    if not pending:
        pending_session.status = "expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Код устарел, отправьте новый")
    _ensure_telethon_configured()
    client = _telegram_client("")
    try:
        await client.connect()
        try:
            await client.sign_in(
                pending["phone"],
                payload.code.strip(),
                phone_code_hash=pending["phone_code_hash"],
            )
        except SessionPasswordNeededError:
            if not payload.password:
                return {"ok": False, "password_required": True, "message": "Нужен пароль 2FA Telegram"}
            await client.sign_in(password=payload.password)
        except PhoneCodeExpiredError as exc:
            pending_session.status = "expired"
            db.commit()
            raise HTTPException(status_code=400, detail="Код Telegram устарел. Нажмите «Получить код» еще раз и введите новый код.") from exc
        except PhoneCodeInvalidError as exc:
            raise HTTPException(status_code=400, detail="Код Telegram неверный. Проверьте самый новый код в приложении Telegram.") from exc
        if not await client.is_user_authorized():
            raise HTTPException(status_code=400, detail="Telegram не авторизовал аккаунт")
        me = await client.get_me()
        session_string = client.session.save()
        db.query(UserTelegramSession).filter(UserTelegramSession.user_id == user_id).update({"is_active": False})
        pending_session.status = "used"
        db.add(
            UserTelegramSession(
                user_id=user_id,
                telegram_user_id=int(getattr(me, "id", 0) or 0) or None,
                phone_masked=_mask_phone(getattr(me, "phone", None) or pending["phone"]),
                session_encrypted=encrypt_secret(session_string),
                status="active",
                is_active=True,
                last_used_at=datetime.now(tz=UTC),
            )
        )
        db.commit()
        return {
            "ok": True,
            "telegram_connected": True,
            "phone_masked": _mask_phone(getattr(me, "phone", None) or pending["phone"]),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Не удалось подтвердить Telegram: {exc.__class__.__name__}") from exc
    finally:
        await client.disconnect()


@router.get("/telegram/dialogs")
async def list_user_telegram_dialogs(
    limit: int = Query(default=150, ge=1, le=300),
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    session = db.scalar(
        select(UserTelegramSession).where(
            UserTelegramSession.user_id == user_id,
            UserTelegramSession.is_active.is_(True),
        )
    )
    if not session:
        raise HTTPException(status_code=400, detail="Telegram аккаунт еще не подключен")
    session_string = decrypt_secret(session.session_encrypted)
    if not session_string:
        raise HTTPException(status_code=400, detail="Telegram сессия повреждена, подключите аккаунт заново")
    _ensure_telethon_configured()
    selected_ids = _selected_source_ids(db, user_id)
    client = _telegram_client(session_string)
    items: list[dict] = []
    try:
        await client.connect()
        if not await client.is_user_authorized():
            session.status = "expired"
            session.is_active = False
            db.commit()
            raise HTTPException(status_code=401, detail="Telegram сессия истекла, подключите аккаунт заново")
        async for dialog in client.iter_dialogs(limit=limit):
            entity = getattr(dialog, "entity", None)
            if not _is_public_news_dialog(entity):
                continue
            username = (getattr(entity, "username", None) or "").strip()
            if not username:
                continue
            title = (getattr(dialog, "name", None) or getattr(entity, "title", None) or username).strip()
            source = _ensure_telegram_source(db, username=username, title=title)
            items.append(
                {
                    "id": source.id,
                    "title": source.title,
                    "username": source.username,
                    "type": source.type,
                    "selected": source.id in selected_ids,
                    "telegram_channel_id": int(getattr(entity, "id", 0) or 0) or None,
                }
            )
        session.last_used_at = datetime.now(tz=UTC)
        session.last_error = None
        db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        session.last_error = exc.__class__.__name__
        db.commit()
        raise HTTPException(status_code=400, detail=f"Не удалось прочитать подписки Telegram: {exc.__class__.__name__}") from exc
    finally:
        await client.disconnect()
    return {"items": items, "selected_source_ids": sorted(selected_ids)}


@router.get("/feed")
def recommendation_feed(
    period: str = Query(default="last_24h", pattern="^(today|last_24h|last_7d|all)$"),
    summary_size: str = Query(default="short", pattern="^(short|medium|detailed)$"),
    limit: int = Query(default=40, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _optional_user_id(authorization)
    if not _active_telegram_session(db, user_id):
        return {
            "total": 0,
            "limit": limit,
            "offset": offset,
            "mode": "telegram_required",
            "selected_sources_count": 0,
            "items": [],
        }
    selected_ids = _selected_source_ids(db, user_id) if user_id else set()
    if not selected_ids:
        return {
            "total": 0,
            "limit": limit,
            "offset": offset,
            "mode": "setup_required",
            "selected_sources_count": 0,
            "items": [],
        }
    cache_key = f"recommendations:{user_id or 'anon'}:{period}:{summary_size}:{limit}:{offset}:{','.join(map(str, sorted(selected_ids)))}"
    cache = feed_cache_client()
    cached = cache.get(cache_key) if cache else None
    if cached is not None:
        return cached

    filters = [Article.status == "processed"]
    if selected_ids:
        filters.append(Article.source_id.in_(selected_ids))
    if period != "all":
        resolved = resolve_parse_period("last_24h" if period == "last_24h" else period)
        filters.append(Article.published_at >= resolved.date_from)
        filters.append(Article.published_at < resolved.date_to)
    else:
        filters.append(Article.published_at >= datetime.now(tz=UTC) - timedelta(days=14))

    load_options = [
        selectinload(Article.source),
        selectinload(Article.media_assets),
        selectinload(Article.dedup_cluster).selectinload(DedupCluster.articles).selectinload(Article.source),
        selectinload(Article.dedup_cluster).selectinload(DedupCluster.articles).selectinload(Article.media_assets),
    ]
    items = db.scalars(
        select(Article)
        .options(*load_options)
        .where(and_(*filters))
        .order_by(Article.final_score.desc(), Article.published_at.desc())
        .limit(800)
    ).all()
    clusters = diversify_by_source(cluster_feed_items(items), max_per_source=5)
    reasons: dict[int, str] = {}
    if user_id:
        clusters, reasons = UserProfileService().personalize_clusters(clusters, user_id=user_id)
    representatives = [cluster[0] for cluster in clusters]
    representatives = _dedupe_display_representatives(representatives)
    representatives = [article for article in representatives if _is_display_worthy_article(article)]
    paged = representatives[offset : offset + limit]
    _attach_semantic_fallback_images(paged, representatives, db)
    cluster_by_id = {cluster[0].id: cluster for cluster in clusters}
    if user_id:
        _store_user_feed_items(db, user_id, representatives[:200], reasons)
    response = jsonable_encoder(
        {
            "total": len(representatives),
            "limit": limit,
            "offset": offset,
            "mode": "personalized" if selected_ids else "global_preview",
            "selected_sources_count": len(selected_ids),
            "items": [
                serialize_article(
                    article,
                    cluster_articles=cluster_by_id.get(article.id, [article]),
                    summary_size=summary_size,
                    personalization_reason=reasons.get(article.id),
                    db=db,
                )
                for article in paged
            ],
        }
    )
    if cache:
        cache.set(cache_key, response, ttl_seconds=120)
    return response


def _optional_user_id(authorization: str | None) -> int | None:
    return _user_id_from_header(authorization)


def _require_user_id(authorization: str | None, db: Session) -> int:
    user_id = _optional_user_id(authorization)
    if user_id is None or not db.get(User, user_id):
        raise HTTPException(status_code=401, detail="Нужно войти в аккаунт")
    return user_id


def _selected_source_ids(db: Session, user_id: int | None) -> set[int]:
    if user_id is None:
        return set()
    return set(
        db.scalars(
            select(UserSourceSubscription.source_id).where(
                UserSourceSubscription.user_id == user_id,
                UserSourceSubscription.enabled.is_(True),
            )
        )
    )


def _active_telegram_session(db: Session, user_id: int | None) -> UserTelegramSession | None:
    if user_id is None:
        return None
    return db.scalar(
        select(UserTelegramSession).where(
            UserTelegramSession.user_id == user_id,
            UserTelegramSession.is_active.is_(True),
            UserTelegramSession.status == "active",
        )
    )


def _valid_source_ids(db: Session, source_ids: list[int]) -> list[int]:
    unique_ids = sorted({int(source_id) for source_id in source_ids if int(source_id) > 0})
    if not unique_ids:
        return []
    valid = set(
        db.scalars(
            select(Source.id).where(
                Source.id.in_(unique_ids),
                Source.is_active.is_(True),
            )
        )
    )
    return [source_id for source_id in unique_ids if source_id in valid]


def _recent_article_counts(db: Session, source_ids: list[int]) -> dict[int, int]:
    if not source_ids:
        return {}
    since = datetime.now(tz=UTC) - timedelta(days=7)
    rows = db.execute(
        select(Article.source_id, func.count(Article.id))
        .where(Article.source_id.in_(source_ids), Article.status == "processed", Article.published_at >= since)
        .group_by(Article.source_id)
    ).all()
    return {int(source_id): int(count) for source_id, count in rows}


def _store_user_feed_items(db: Session, user_id: int, articles: list[Article], reasons: dict[int, str]) -> None:
    if not articles:
        return
    now = datetime.now(tz=UTC)
    rows = [
        {
            "user_id": user_id,
            "article_id": article.id,
            "score": float(article.final_score or 0),
            "rank": index + 1,
            "reason": reasons.get(article.id, article.why_in_feed or ""),
            "inserted_at": now,
        }
        for index, article in enumerate(articles)
    ]
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(UserFeedItem).values(rows)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_user_feed_item",
            set_={
                "score": stmt.excluded.score,
                "rank": stmt.excluded.rank,
                "reason": stmt.excluded.reason,
                "inserted_at": stmt.excluded.inserted_at,
            },
        )
        db.execute(stmt)
    else:
        for row in rows:
            item = db.scalar(
                select(UserFeedItem).where(
                    UserFeedItem.user_id == row["user_id"],
                    UserFeedItem.article_id == row["article_id"],
                )
            )
            if item:
                item.score = row["score"]
                item.rank = row["rank"]
                item.reason = row["reason"]
                item.inserted_at = row["inserted_at"]
            else:
                db.add(UserFeedItem(**row))
    db.commit()


def _ensure_telethon_configured() -> None:
    settings = get_settings()
    if not TelegramClient or not StringSession or not settings.telegram_api_id or not settings.telegram_api_hash:
        raise HTTPException(status_code=503, detail="Telegram API_ID/API_HASH не настроены")


def _telegram_client(session_string: str):
    settings = get_settings()
    return TelegramClient(
        StringSession(session_string),
        settings.telegram_api_id,
        settings.telegram_api_hash,
        timeout=8,
        connection_retries=1,
        retry_delay=1,
        proxy=_telegram_proxy(settings.telegram_proxy),
    )


def _telegram_proxy(value: str | None):
    proxy_url = value or _autodetect_local_proxy()
    if not proxy_url:
        return None
    try:
        import socks
    except ImportError:
        return None
    parsed = urlparse(proxy_url)
    if not parsed.hostname or not parsed.port:
        return None
    proxy_type = socks.SOCKS5 if parsed.scheme in {"", "socks5", "socks5h"} else socks.HTTP
    username = parsed.username or None
    password = parsed.password or None
    rdns = parsed.scheme == "socks5h"
    return (proxy_type, parsed.hostname, int(parsed.port), rdns, username, password)


def _autodetect_local_proxy() -> str | None:
    for port in (10808, 1080, 7890, 7891, 2080, 9050):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                return f"socks5://127.0.0.1:{port}"
        except OSError:
            continue
    return None


def _load_pending_telegram_auth(encrypted_payload: str) -> dict[str, str] | None:
    raw = decrypt_secret(encrypted_payload)
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    phone = str(payload.get("phone") or "")
    phone_code_hash = str(payload.get("phone_code_hash") or "")
    if not phone or not phone_code_hash:
        return None
    return {"phone": phone, "phone_code_hash": phone_code_hash}


def _normalize_phone(value: str) -> str:
    value = value.strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if value.startswith("8") and len(value) == 11:
        value = "+7" + value[1:]
    if not value.startswith("+"):
        value = "+" + value
    return value


def _mask_phone(value: str | None) -> str | None:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    if not digits:
        return None
    if len(digits) <= 4:
        return "***"
    return f"+{digits[:1]}***{digits[-2:]}"


def _is_public_news_dialog(entity) -> bool:
    if entity is None:
        return False
    if getattr(entity, "bot", False):
        return False
    username = getattr(entity, "username", None)
    if not username:
        return False
    return bool(getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False))


def _ensure_telegram_source(db: Session, *, username: str, title: str) -> Source:
    username = username.lstrip("@").strip()
    source = db.scalar(select(Source).where(Source.username == username))
    if source:
        source.title = source.title or title
        source.name = source.name or title
        source.type = "telegram"
        source.is_active = True
        db.flush()
        return source
    source = Source(
        title=title or username,
        name=title or username,
        username=username,
        type="telegram",
        is_active=True,
        trust_score=9.0,
        language="ru",
    )
    db.add(source)
    db.flush()
    return source
