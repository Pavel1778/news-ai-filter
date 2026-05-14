from __future__ import annotations

import json
import re
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.api.auth import _user_id_from_header
from app.api.dependencies import db_session, direct_article_image_url, serialize_article
from app.api.routes.articles import (
    IMPORTANT_SCORE_THRESHOLD,
    TOP_SCORE_THRESHOLD,
    _attach_semantic_fallback_images,
    _dedupe_display_representatives,
    _interesting_article_score,
    _is_display_worthy_article,
    cluster_feed_items,
    diversify_by_source,
)
from app.config import get_settings
from app.core.encryption import decrypt_secret, encrypt_secret
from app.ingestion.periods import resolve_parse_period
from app.ingestion.parsers.telegram_parser import TelegramParser
from app.models.news import Article, DedupCluster
from app.models.recommendations import UserFeedItem, UserSourceSubscription, UserTelegramSession
from app.models.source import Source
from app.models.user import User
from app.personalization.presets import get_preset
from app.personalization.user_profile_service import UserProfileService
from app.platform.remote_cache import feed_cache_client
from app.processing.clickbait import is_clickbait
from app.processing.news_quality import reject_reason_for_text
from app.processing.similarity import news_similarity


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
        select(func.count(UserSourceSubscription.id))
        .join(Source, Source.id == UserSourceSubscription.source_id)
        .where(
            UserSourceSubscription.user_id == user_id,
            UserSourceSubscription.enabled.is_(True),
            Source.type == "telegram",
            _telegram_source_has_identifier(),
            Source.is_active.is_(True),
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
        "telegram_phone_masked": telegram_session.phone_masked if telegram_session else None,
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
    filters = [
        UserSourceSubscription.user_id == user_id,
        Source.is_active.is_(True),
        Source.type == "telegram",
        _telegram_source_has_identifier(),
    ]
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
        .join(UserSourceSubscription, UserSourceSubscription.source_id == Source.id)
        .where(and_(*filters))
        .order_by(
            UserSourceSubscription.enabled.desc(),
            Source.last_success_at.desc().nullslast(),
            Source.title.asc(),
        )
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
async def update_recommendation_sources(
    payload: SourceSelectionUpdate,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    source_ids = _valid_source_ids(db, user_id, payload.source_ids)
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
    warmup = await _warm_user_recommendation_sources(db, user_id=user_id, source_ids=source_ids)
    return {
        "ok": True,
        "selected_source_ids": source_ids,
        "selected_sources_count": len(source_ids),
        "warmup": warmup,
    }


@router.post("/telegram/session")
def save_telegram_session(
    payload: TelegramSessionSave,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    db.query(UserTelegramSession).filter(UserTelegramSession.user_id == user_id).update({"is_active": False})
    _reset_user_recommendation_scope(db, user_id)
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


@router.post("/telegram/logout")
def logout_user_telegram(
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    sessions = db.scalars(
        select(UserTelegramSession).where(UserTelegramSession.user_id == user_id)
    ).all()
    for session in sessions:
        session.is_active = False
        session.status = "expired"
        session.last_error = None
    subscriptions = db.scalars(
        select(UserSourceSubscription).where(UserSourceSubscription.user_id == user_id)
    ).all()
    for subscription in subscriptions:
        subscription.enabled = False
    db.query(UserFeedItem).filter(UserFeedItem.user_id == user_id).delete(synchronize_session=False)
    db.commit()
    return {
        "ok": True,
        "telegram_connected": False,
        "selected_sources_count": 0,
    }


@router.post("/telegram/start")
async def start_user_telegram_auth(
    payload: TelegramStartRequest,
    authorization: str | None = Header(default=None),
    db: Session = Depends(db_session),
) -> dict:
    user_id = _require_user_id(authorization, db)
    _ensure_telethon_configured()
    phone = _normalize_phone(payload.phone)
    auth_session_name = _telegram_auth_session_name(user_id)
    _remove_telegram_auth_session(auth_session_name)
    client = _telegram_client_for_session(auth_session_name)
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
                        {
                            "phone": phone,
                            "phone_code_hash": sent.phone_code_hash,
                            "auth_session_name": auth_session_name,
                        },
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
    pending_created_at = pending_session.created_at
    if pending_created_at and pending_created_at.tzinfo is None:
        pending_created_at = pending_created_at.replace(tzinfo=UTC)
    if pending_created_at and pending_created_at < datetime.now(tz=UTC) - timedelta(minutes=10):
        pending_session.status = "expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Код Telegram устарел. Нажмите «Получить код» еще раз.")
    pending = _load_pending_telegram_auth(pending_session.session_encrypted)
    if not pending:
        pending_session.status = "expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Код устарел, отправьте новый")
    _ensure_telethon_configured()
    auth_session_name = pending.get("auth_session_name") or ""
    if not auth_session_name:
        pending_session.status = "expired"
        db.commit()
        raise HTTPException(status_code=400, detail="Код устарел. Нажмите «Получить код» еще раз.")
    client = _telegram_client_for_session(auth_session_name)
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
            _remove_telegram_auth_session(auth_session_name)
            raise HTTPException(status_code=400, detail="Код Telegram устарел. Нажмите «Получить код» еще раз и введите новый код.") from exc
        except PhoneCodeInvalidError as exc:
            raise HTTPException(status_code=400, detail="Код Telegram неверный. Проверьте самый новый код в приложении Telegram.") from exc
        if not await client.is_user_authorized():
            raise HTTPException(status_code=400, detail="Telegram не авторизовал аккаунт")
        me = await client.get_me()
        session_string = StringSession.save(client.session)
        if not session_string:
            raise HTTPException(status_code=500, detail="Не удалось сохранить Telegram сессию")
        db.query(UserTelegramSession).filter(UserTelegramSession.user_id == user_id).update({"is_active": False})
        _reset_user_recommendation_scope(db, user_id)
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
        _remove_telegram_auth_session(pending.get("auth_session_name") or "")
        return {
            "ok": True,
            "telegram_connected": True,
            "phone_masked": _mask_phone(getattr(me, "phone", None) or pending["phone"]),
        }
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        if exc.__class__.__name__ == "DataError":
            pending_session.status = "expired"
            db.commit()
            _remove_telegram_auth_session(auth_session_name)
            raise HTTPException(status_code=400, detail="Кодовая сессия Telegram сломалась. Нажмите «Получить код» еще раз и введите новый код.") from exc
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
    current_source_ids: set[int] = set()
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
            username = (getattr(entity, "username", None) or "").strip() or None
            entity_id = int(getattr(entity, "id", 0) or 0) or None
            if not username and not entity_id:
                continue
            title = (getattr(dialog, "name", None) or getattr(entity, "title", None) or username or f"Telegram {entity_id}").strip()
            source = _ensure_telegram_source(db, username=username, title=title, entity_id=entity_id)
            current_source_ids.add(int(source.id))
            _ensure_user_source_catalog_entry(db, user_id=user_id, source_id=source.id)
            items.append(
                {
                    "id": source.id,
                    "title": source.title,
                    "username": source.username,
                    "type": source.type,
                    "selected": source.id in selected_ids,
                    "recent_articles": 0,
                    "last_success_at": source.last_success_at,
                    "telegram_channel_id": entity_id,
                }
            )
        _sync_user_telegram_source_catalog(db, user_id=user_id, current_source_ids=current_source_ids)
        selected_ids = _selected_source_ids(db, user_id)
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
    article_counts = _recent_article_counts(db, [int(item["id"]) for item in items])
    for item in items:
        item["recent_articles"] = article_counts.get(int(item["id"]), 0)
    return {"items": items, "selected_source_ids": sorted(selected_ids)}


@router.get("/feed")
def recommendation_feed(
    period: str = Query(default="last_24h", pattern="^(today|last_24h|last_7d|all)$"),
    q: str | None = Query(default=None, max_length=300),
    summary_size: str = Query(default="short", pattern="^(short|medium|detailed)$"),
    preset: str | None = Query(default=None, max_length=64),
    feed_mode: str = Query(default="all", pattern="^(all|important|interesting|top)$"),
    topic: str | None = Query(default=None, max_length=64),
    remove_clickbait: bool = Query(default=True),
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
            "selected_source_ids": [],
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
            "selected_source_ids": [],
            "items": [],
        }
    preset_config = get_preset(preset)
    preset_topics = [value for value in (preset_config or {}).get("topics", []) if value]
    normalized_q = _normalize_recommendation_query(q)
    source_version_token = _selected_source_version_token(db, selected_ids)
    cache_key = (
        f"recommendations:{user_id or 'anon'}:{period}:{normalized_q}:{summary_size}:{preset or ''}:"
        f"{feed_mode}:{topic or ''}:{int(remove_clickbait)}:{limit}:{offset}:"
        f"{','.join(map(str, sorted(selected_ids)))}:{source_version_token}"
    )
    cache = feed_cache_client()
    cached = cache.get(cache_key) if cache else None
    if cached is not None and int(cached.get("total") or 0) > 0:
        return cached

    filters = [
        Article.status == "processed",
        or_(Article.language.is_(None), Article.language == "", Article.language == "ru"),
    ]
    if selected_ids:
        filters.append(Article.source_id.in_(selected_ids))
    if period != "all":
        resolved = resolve_parse_period("last_24h" if period == "last_24h" else period)
        filters.append(Article.published_at >= resolved.date_from)
        filters.append(Article.published_at < resolved.date_to)
    else:
        filters.append(Article.published_at >= datetime.now(tz=UTC) - timedelta(days=14))
    if topic:
        filters.append(Article.topic == topic)
    min_importance = int((preset_config or {}).get("min_importance") or 0)
    if feed_mode == "top":
        filters.append(Article.importance_score >= max(TOP_SCORE_THRESHOLD, min_importance))
    elif feed_mode == "important" or (preset_config or {}).get("only_important"):
        filters.append(Article.importance_score >= max(IMPORTANT_SCORE_THRESHOLD, min_importance))
    elif min_importance:
        filters.append(Article.importance_score >= min_importance)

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
    representatives = [
        article
        for article in representatives
        if _is_display_worthy_article(article)
        and _article_matches_recommendation_query(article, normalized_q)
        and _passes_recommendation_filters(
            article,
            feed_mode=feed_mode,
            preset_config=preset_config,
            preset_topics=preset_topics,
            remove_clickbait=remove_clickbait,
        )
    ]
    representatives = _interleave_recommendations_by_source(representatives)
    paged = representatives[offset : offset + limit]
    # In personal recommendations, fallback images must stay inside the selected
    # source scope. Borrowing a global Lenta/RBC image makes a Telegram post look
    # like it came from another feed.
    _attach_semantic_fallback_images(paged, representatives)
    _assign_unique_recommendation_images(paged, representatives)
    cluster_by_id = {cluster[0].id: cluster for cluster in clusters}
    if user_id:
        _store_user_feed_items(db, user_id, representatives[:200], reasons)
    response = jsonable_encoder(
        {
            "total": len(representatives),
            "limit": limit,
            "offset": offset,
            "mode": "personalized" if selected_ids else "global_preview",
            "preset": preset or None,
            "feed_mode": feed_mode,
            "topic": topic or None,
            "selected_sources_count": len(selected_ids),
            "selected_source_ids": sorted(selected_ids),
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
    if cache and response["total"] > 0:
        cache.set(cache_key, response, ttl_seconds=120)
    return response


def _passes_recommendation_filters(
    article: Article,
    *,
    feed_mode: str,
    preset_config: dict | None,
    preset_topics: list[str],
    remove_clickbait: bool,
) -> bool:
    text = " ".join(
        str(part or "")
        for part in (
            article.title,
            article.summary,
            article.clean_text,
        )
    )
    if preset_config and not _article_matches_recommendation_preset(article, text, preset_config, preset_topics):
        return False
    if reject_reason_for_text(text, views=int(article.views_count or 0), reactions=int(article.reactions_count or 0)):
        return False
    if remove_clickbait and is_clickbait(article.title or "", text):
        return False
    if feed_mode == "interesting" and _interesting_article_score(article) < 2.2:
        return False
    return True


def _normalize_recommendation_query(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _article_matches_recommendation_query(article: Article, normalized_q: str) -> bool:
    if not normalized_q:
        return True
    terms = [
        term
        for term in re.split(r"[^0-9a-zа-яё]+", normalized_q, flags=re.IGNORECASE)
        if len(term) >= 2
    ]
    if not terms:
        return True
    haystack = " ".join(
        str(part or "")
        for part in (
            article.title,
            article.summary,
            article.clean_text,
            article.raw_text,
            article.keywords,
            article.entities,
            article.topic,
        )
    ).lower()
    return all(term in haystack for term in dict.fromkeys(terms[:8]))


def _article_matches_recommendation_preset(
    article: Article,
    text: str,
    preset_config: dict,
    preset_topics: list[str],
) -> bool:
    if (article.topic or "") in preset_topics:
        return True
    instruction_terms = [
        token.strip(" ,.;:!?()[]{}\"'«»").lower()
        for token in str(preset_config.get("instruction") or "").replace("\n", " ").split()
    ]
    meaningful_terms = [
        token
        for token in instruction_terms
        if len(token) >= 4 and not token.startswith(("http", "www"))
    ]
    if not meaningful_terms:
        return not preset_topics
    haystack = f"{article.title or ''} {article.summary or ''} {article.clean_text or ''} {article.keywords or ''} {article.entities or ''} {text}".lower()
    hits = sum(1 for token in dict.fromkeys(meaningful_terms[:36]) if token in haystack)
    return hits >= 1


def _assign_unique_recommendation_images(paged: list[Article], pool: list[Article]) -> None:
    used: set[str] = set()
    candidates = [
        article
        for article in pool
        if direct_article_image_url(article)
    ]
    for article in paged:
        current = direct_article_image_url(article) or getattr(article, "_fallback_image_url", None)
        if not current:
            continue
        key = _image_identity(current)
        if key not in used:
            used.add(key)
            continue
        replacement = _replacement_recommendation_image(article, candidates, used)
        if replacement:
            setattr(article, "_display_image_url_override", replacement)
            used.add(_image_identity(replacement))
        else:
            setattr(article, "_suppress_display_image", True)


def _replacement_recommendation_image(article: Article, candidates: list[Article], used: set[str]) -> str | None:
    ranked: list[tuple[float, str]] = []
    for candidate in candidates:
        if candidate.id == article.id:
            continue
        url = direct_article_image_url(candidate)
        if not url:
            continue
        key = _image_identity(url)
        if key in used:
            continue
        score = 0.0
        if article.topic and article.topic == candidate.topic:
            score += 25
        score += min(news_similarity(article.title, article.summary, candidate.title, candidate.summary) * 60, 60)
        if score >= 22:
            ranked.append((score, url))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1]


def _image_identity(url: str) -> str:
    return str(url or "").split("?", 1)[0].strip().lower()


def _interleave_recommendations_by_source(items: list[Article]) -> list[Article]:
    if len({article.source_id for article in items}) <= 1:
        return items
    buckets: dict[int, list[Article]] = {}
    source_order: list[int] = []
    for article in items:
        source_id = int(article.source_id)
        if source_id not in buckets:
            buckets[source_id] = []
            source_order.append(source_id)
        buckets[source_id].append(article)

    result: list[Article] = []
    index = 0
    while True:
        added = False
        for source_id in source_order:
            bucket = buckets[source_id]
            if index >= len(bucket):
                continue
            result.append(bucket[index])
            added = True
        if not added:
            break
        index += 1
    return result


def _telegram_source_has_identifier():
    return or_(
        Source.username.is_not(None),
        Source.invite_link.like("tgid:%"),
    )


def _selected_source_version_token(db: Session, selected_ids: set[int]) -> str:
    if not selected_ids:
        return "none"
    rows = db.execute(
        select(Source.id, Source.last_success_at, Source.last_message_id)
        .where(Source.id.in_(selected_ids))
        .order_by(Source.id)
    ).all()
    parts: list[str] = []
    for source_id, last_success_at, last_message_id in rows:
        timestamp = 0
        if last_success_at:
            if last_success_at.tzinfo is None:
                last_success_at = last_success_at.replace(tzinfo=UTC)
            timestamp = int(last_success_at.timestamp())
        parts.append(f"{int(source_id)}:{int(last_message_id or 0)}:{timestamp}")
    return "|".join(parts)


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
            select(UserSourceSubscription.source_id)
            .join(Source, Source.id == UserSourceSubscription.source_id)
            .where(
                UserSourceSubscription.user_id == user_id,
                UserSourceSubscription.enabled.is_(True),
                Source.type == "telegram",
                _telegram_source_has_identifier(),
                Source.is_active.is_(True),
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


def _valid_source_ids(db: Session, user_id: int, source_ids: list[int]) -> list[int]:
    unique_ids = sorted({int(source_id) for source_id in source_ids if int(source_id) > 0})
    if not unique_ids:
        return []
    valid = set(
        db.scalars(
            select(Source.id).join(UserSourceSubscription, UserSourceSubscription.source_id == Source.id).where(
                UserSourceSubscription.user_id == user_id,
                Source.id.in_(unique_ids),
                Source.type == "telegram",
                _telegram_source_has_identifier(),
                Source.is_active.is_(True),
            )
        )
    )
    return [source_id for source_id in unique_ids if source_id in valid]


def _ensure_user_source_catalog_entry(db: Session, *, user_id: int, source_id: int) -> UserSourceSubscription:
    subscription = db.scalar(
        select(UserSourceSubscription).where(
            UserSourceSubscription.user_id == user_id,
            UserSourceSubscription.source_id == source_id,
        )
    )
    if subscription:
        return subscription
    subscription = UserSourceSubscription(user_id=user_id, source_id=source_id, enabled=False, weight=1.0)
    db.add(subscription)
    db.flush()
    return subscription


def _sync_user_telegram_source_catalog(db: Session, *, user_id: int, current_source_ids: set[int]) -> None:
    subscriptions = db.scalars(
        select(UserSourceSubscription)
        .join(Source, Source.id == UserSourceSubscription.source_id)
        .where(UserSourceSubscription.user_id == user_id)
    ).all()
    for subscription in subscriptions:
        if subscription.source_id not in current_source_ids:
            db.delete(subscription)
    db.query(UserFeedItem).filter(UserFeedItem.user_id == user_id).delete(synchronize_session=False)


def _reset_user_recommendation_scope(db: Session, user_id: int) -> None:
    db.query(UserFeedItem).filter(UserFeedItem.user_id == user_id).delete(synchronize_session=False)
    db.query(UserSourceSubscription).filter(UserSourceSubscription.user_id == user_id).delete(synchronize_session=False)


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


async def _warm_user_recommendation_sources(db: Session, *, user_id: int, source_ids: list[int]) -> dict:
    if not source_ids:
        return {"skipped": True, "reason": "no_sources"}
    session = _active_telegram_session(db, user_id)
    if not session:
        return {"skipped": True, "reason": "telegram_not_connected"}
    session_string = decrypt_secret(session.session_encrypted)
    if not session_string:
        return {"skipped": True, "reason": "telegram_session_unreadable"}

    telegram_source_ids = list(
        db.scalars(
            select(Source.id).where(
                Source.id.in_(source_ids),
                Source.type == "telegram",
                _telegram_source_has_identifier(),
                Source.is_active.is_(True),
            )
        )
    )
    source_ids_to_fetch = telegram_source_ids
    if not source_ids_to_fetch:
        return {"skipped": True, "reason": "no_telegram_sources"}

    source_ids_to_fetch = source_ids_to_fetch[:20]
    try:
        parser_stats = await TelegramParser(db, session_string=session_string).run(
            limit=get_settings().telegram_recommendation_backfill_limit,
            source_ids=source_ids_to_fetch,
            backfill=True,
        )
        return {
            "skipped": False,
            "source_ids": source_ids_to_fetch,
            "parser": parser_stats,
            "processing": {"deferred": True, "reason": "telegram_parser_processes_selected_posts_inline"},
        }
    except Exception as exc:
        db.rollback()
        session.last_error = exc.__class__.__name__
        db.commit()
        return {"skipped": True, "reason": exc.__class__.__name__}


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
    return _telegram_client_for_session(StringSession(session_string))


def _telegram_client_for_session(session):
    settings = get_settings()
    return TelegramClient(
        session,
        settings.telegram_api_id,
        settings.telegram_api_hash,
        timeout=8,
        connection_retries=1,
        retry_delay=1,
        proxy=_telegram_proxy(settings.telegram_proxy),
    )


def _telegram_auth_session_name(user_id: int) -> str:
    session_dir = Path("data/telegram_auth")
    session_dir.mkdir(parents=True, exist_ok=True)
    return str(session_dir / f"user_{user_id}_login")


def _remove_telegram_auth_session(session_name: str) -> None:
    if not session_name:
        return
    path = Path(session_name)
    candidates = {path, path.with_suffix(".session"), path.with_suffix(".session-journal")}
    for candidate in candidates:
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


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
    auth_session_string = str(payload.get("auth_session_string") or "")
    auth_session_name = str(payload.get("auth_session_name") or "")
    if not phone or not phone_code_hash:
        return None
    return {
        "phone": phone,
        "phone_code_hash": phone_code_hash,
        "auth_session_string": auth_session_string,
        "auth_session_name": auth_session_name,
    }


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
    if entity.__class__.__name__.lower() == "user":
        return False
    if getattr(entity, "bot", False):
        return False
    return bool(getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False))


def _ensure_telegram_source(db: Session, *, username: str | None, title: str, entity_id: int | None = None) -> Source:
    username = username.lstrip("@").strip() if username else None
    invite_link = f"tgid:{entity_id}" if entity_id else None
    source = None
    if username:
        source = db.scalar(select(Source).where(Source.username == username))
    if source is None and invite_link:
        source = db.scalar(select(Source).where(Source.invite_link == invite_link))
    if source:
        source.title = source.title or title
        source.name = source.name or title
        if username:
            source.username = username
        if invite_link:
            source.invite_link = invite_link
        source.type = "telegram"
        source.is_active = True
        db.flush()
        return source
    source = Source(
        title=title or username or f"Telegram {entity_id}",
        name=title or username or f"Telegram {entity_id}",
        username=username,
        invite_link=invite_link,
        type="telegram",
        is_active=True,
        trust_score=9.0,
        language="ru",
    )
    db.add(source)
    db.flush()
    return source
