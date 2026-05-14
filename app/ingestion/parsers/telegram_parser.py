from __future__ import annotations

import asyncio
import html
import json
import re
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.ingestion.parsers.telegram_sources import TELEGRAM_SOURCES
from app.models.news import Article
from app.models.source import Source
from app.processing.media_selector import MediaCandidate
from app.processing.pipeline import ProcessingPipeline
from app.ingestion.periods import ParsePeriod
from app.utils.logger import get_logger
from app.utils.text_utils import stable_text_hash

try:  # Telethon is optional unless Telegram sources are enabled.
    from telethon import TelegramClient
    from telethon.errors import FloodWaitError, RPCError, SessionPasswordNeededError
    from telethon.sessions import StringSession
except Exception:  # pragma: no cover - exercised when dependency is absent.
    TelegramClient = None
    FloodWaitError = RPCError = SessionPasswordNeededError = None
    StringSession = None


logger = get_logger(__name__)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _mask_phone(value: str | None) -> str | None:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    if not digits:
        return None
    if len(digits) <= 4:
        return "***"
    return f"{digits[:2]}***{digits[-2:]}"


@dataclass(slots=True)
class TelegramAuthState:
    configured: bool
    authorized: bool
    phone_code_hash: str | None = None
    session_string: str | None = None
    message: str = ""


class TelegramClientService:
    def __init__(self, settings: Settings | None = None, *, session_string: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.session_string = session_string
        self._client: Any | None = None
        self._phone_code_hash: str | None = None

    def is_configured(self) -> bool:
        return bool(TelegramClient and self.settings.telegram_ready)

    def _session_path(self) -> str:
        session_name = Path(self.settings.telegram_session_name)
        if session_name.is_absolute() or session_name.parent != Path("."):
            session_name.parent.mkdir(parents=True, exist_ok=True)
            return str(session_name)
        session_dir = Path("sessions")
        session_dir.mkdir(parents=True, exist_ok=True)
        return str(session_dir / session_name)

    def _get_client(self) -> Any:
        if not self.is_configured():
            raise RuntimeError("Telethon or Telegram credentials are not configured")
        if self._client is None:
            if self.session_string and StringSession:
                session = StringSession(self.session_string)
            elif self.settings.telegram_session_string and StringSession:
                session = StringSession(self.settings.telegram_session_string)
            else:
                session = self._session_path()
            self._client = TelegramClient(
                session,
                self.settings.telegram_api_id,
                self.settings.telegram_api_hash,
                **_telegram_client_options(self.settings),
            )
        return self._client

    def session_exists(self) -> bool:
        if self.session_string:
            return True
        if self.settings.telegram_session_string:
            return True
        session_path = Path(self._session_path())
        return session_path.exists() or session_path.with_suffix(".session").exists()

    async def status(self) -> dict[str, Any]:
        configured = self.is_configured()
        result: dict[str, Any] = {
            "configured": configured,
            "session_exists": self.session_exists(),
            "authorized": False,
            "active_account": None,
            "last_telegram_error": None,
        }
        if not configured:
            result["last_telegram_error"] = "Telegram credentials are not configured"
            return result
        client = self._get_client()
        try:
            await asyncio.wait_for(client.connect(), timeout=12)
            result["authorized"] = bool(await client.is_user_authorized())
            if result["authorized"]:
                me = await client.get_me()
                phone = str(getattr(me, "phone", "") or "")
                result["active_account"] = _mask_phone(phone)
        except Exception as exc:
            result["last_telegram_error"] = exc.__class__.__name__
        finally:
            await self.disconnect()
        return result

    async def start_auth(self) -> TelegramAuthState:
        if not self.is_configured():
            return TelegramAuthState(False, False, message="Telegram credentials are not configured")
        # Use a temporary StringSession for this auth flow
        client = TelegramClient(
            StringSession(),
            self.settings.telegram_api_id,
            self.settings.telegram_api_hash,
            **_telegram_client_options(self.settings),
        )
        await asyncio.wait_for(client.connect(), timeout=12)
        if await client.is_user_authorized():
            await client.disconnect()
            return TelegramAuthState(True, True, message="Telegram account is already authorized")
        sent = await client.send_code_request(self.settings.telegram_phone)
        phone_code_hash = sent.phone_code_hash
        session_string = client.session.save()
        await client.disconnect()
        return TelegramAuthState(
            True,
            False,
            phone_code_hash=phone_code_hash,
            session_string=session_string,
            message=f"Code sent to {_mask_phone(self.settings.telegram_phone)}",
        )

    async def confirm_auth(self, code: str, password: str | None = None, session_string: str | None = None) -> TelegramAuthState:
        if not self.is_configured():
            return TelegramAuthState(False, False, message="Telegram credentials are not configured")
        if not session_string:
            return TelegramAuthState(True, False, message="Session string is required for confirmation")
        client = TelegramClient(
            StringSession(session_string),
            self.settings.telegram_api_id,
            self.settings.telegram_api_hash,
            **_telegram_client_options(self.settings),
        )
        await asyncio.wait_for(client.connect(), timeout=12)
        if await client.is_user_authorized():
            await client.disconnect()
            return TelegramAuthState(True, True, message="Telegram account is already authorized")
        try:
            await client.sign_in(
                self.settings.telegram_phone,
                code,
            )
        except SessionPasswordNeededError:
            telegram_password = password or self.settings.telegram_password
            if not telegram_password:
                await client.disconnect()
                return TelegramAuthState(True, False, message="Telegram 2FA password is required")
            await client.sign_in(password=telegram_password)
        # After successful auth, save the session permanently
        if self.settings.telegram_session_string:
            # Update the string session
            self.settings.telegram_session_string = client.session.save()
        # Else, it will save to file automatically
        await client.disconnect()
        return TelegramAuthState(True, True, message="Telegram account authorized")

    async def ensure_authorized_client(self) -> Any:
        client = self._get_client()
        await asyncio.wait_for(client.connect(), timeout=12)
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram account is not authorized. Use /auth/telegram/start first")
        return client

    async def disconnect(self) -> None:
        if self._client is not None and self._client.is_connected():
            await self._client.disconnect()


class TelegramParser:
    def __init__(self, db: Session, settings: Settings | None = None, *, session_string: str | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.client_service = TelegramClientService(self.settings, session_string=session_string)
        self._video_downloads_this_run = 0

    async def run(
        self,
        limit: int | None = None,
        source_usernames: list[str] | None = None,
        source_ids: list[int] | None = None,
        date_range: ParsePeriod | None = None,
        backfill: bool = False,
    ) -> dict[str, Any]:
        limit = max(1, min(limit or self.settings.parser_limit_per_source, self.settings.parser_limit_per_source))
        self.ensure_default_sources()
        query = select(Source).where(Source.type == "telegram").where(Source.is_active.is_(True))
        if source_usernames:
            query = query.where(Source.username.in_(source_usernames))
        if source_ids:
            query = query.where(Source.id.in_(source_ids))
        sources = self.db.scalars(query).all()

        stats = {
            "sources": len(sources),
            "sources_processed": 0,
            "posts_found": 0,
            "new_saved": 0,
            "articles_found": 0,
            "articles_created": 0,
            "articles_skipped_duplicates": 0,
            "articles_rejected": 0,
            "errors_count": 0,
            "raw_saved": 0,
            "queued_processing": 0,
            "duplicates": 0,
            "media_found": 0,
            "media_downloaded": 0,
            "media_selected": 0,
            "errors": [],
        }
        if not sources:
            return stats

        if not self.client_service.is_configured():
            stats["errors_count"] = 1
            stats["errors"].append(
                {
                    "source": "telegram",
                    "error_type": "credentials_not_configured",
                    "error": "Telegram credentials are not configured",
                }
            )
            return stats

        try:
            client = await self.client_service.ensure_authorized_client()
        except Exception as exc:
            stats["errors_count"] += 1
            stats["errors"].append(
                {
                    "source": "telegram",
                    "error_type": exc.__class__.__name__,
                    "error": f"MTProto unavailable, using public web fallback: {exc}",
                }
            )
            await self._run_public_web_fallback(sources, limit=limit, date_range=date_range, stats=stats)
            return stats
        try:
            for source in sources:
                identifier = self._source_identifier(source)
                if not identifier:
                    continue
                try:
                    entity = await self._resolve_source_entity(client, source)
                    iter_kwargs = {"limit": limit}
                    if source.last_message_id and date_range is None and not backfill:
                        iter_kwargs["min_id"] = source.last_message_id
                    messages = await asyncio.wait_for(
                        self._list_messages(client, entity, iter_kwargs),
                        timeout=max(25, min(90, limit * 2)),
                    )
                    processed_groups: set[str] = set()
                    newest_message_id = source.last_message_id or 0
                    newest_at = _as_utc(source.last_parsed_at)
                    stats["sources_processed"] += 1
                    for message in messages:
                        message_date = _as_utc(getattr(message, "date", None))
                        if date_range and message_date and not date_range.contains(message_date):
                            continue
                        grouped_id = str(getattr(message, "grouped_id", "") or "")
                        if grouped_id and grouped_id in processed_groups:
                            continue
                        album_messages = (
                            [item for item in messages if str(getattr(item, "grouped_id", "") or "") == grouped_id]
                            if grouped_id
                            else [message]
                        )
                        if grouped_id:
                            processed_groups.add(grouped_id)
                        lead_message = self._lead_message(album_messages)
                        if not self._has_content(album_messages):
                            stats["articles_rejected"] += 1
                            continue
                        stats["posts_found"] += 1
                        stats["articles_found"] += 1
                        article, created = self._create_article_from_message(source, entity, lead_message)
                        media_candidates = await self._collect_media_candidates(client, source, album_messages)
                        stats["media_found"] += len(media_candidates)
                        if media_candidates and (created or article.status == "raw" or not article.media_assets):
                            self._process_article_with_media(article, media_candidates)
                            if article.selected_media_id:
                                stats["media_selected"] += 1
                        if not created:
                            stats["duplicates"] += 1
                            stats["articles_skipped_duplicates"] += 1
                            continue
                        if article.status == "rejected":
                            stats["articles_rejected"] += 1
                        stats["new_saved"] += 1
                        stats["articles_created"] += 1
                        stats["raw_saved"] += 1
                        stats["queued_processing"] += 0 if article.status == "processed" else 1
                        newest_message_id = max(newest_message_id, int(getattr(lead_message, "id", 0) or 0))
                        published_at = getattr(lead_message, "date", None)
                        if published_at:
                            published_at = _as_utc(published_at)
                            newest_at = max(newest_at, published_at) if newest_at else published_at
                    if newest_message_id:
                        source.last_message_id = newest_message_id
                    if newest_at:
                        source.last_parsed_at = newest_at
                    source.last_success_at = datetime.now(tz=UTC)
                    source.last_error = None
                    self.db.commit()
                except FloodWaitError as exc:
                    wait_seconds = getattr(exc, "seconds", 0)
                    source.error_count = (source.error_count or 0) + 1
                    source.last_error = f"FloodWait:{wait_seconds}"
                    self.db.commit()
                    stats["errors_count"] += 1
                    stats["errors"].append({"source_id": source.id, "source": source.title, "error_type": "FloodWait", "error": f"FloodWait:{wait_seconds}"})
                    logger.warning("Telegram FloodWait for source %s: %s seconds", source.title, wait_seconds)
                    await asyncio.sleep(min(wait_seconds, 60))
                except RPCError as exc:
                    source.error_count = (source.error_count or 0) + 1
                    source.last_error = exc.__class__.__name__
                    self.db.commit()
                    stats["errors_count"] += 1
                    stats["errors"].append({"source_id": source.id, "source": source.title, "error_type": exc.__class__.__name__, "error": str(exc)})
                    logger.exception("Telegram RPC error for source %s", source.title)
                except Exception as exc:
                    source.error_count = (source.error_count or 0) + 1
                    source.last_error = str(exc)
                    self.db.commit()
                    stats["errors_count"] += 1
                    stats["errors"].append({"source_id": source.id, "source": source.title, "error_type": exc.__class__.__name__, "error": str(exc)})
                    logger.exception("Telegram parser error for source %s", source.title)
        finally:
            await self.client_service.disconnect()

        return stats

    async def _run_public_web_fallback(
        self,
        sources: list[Source],
        *,
        limit: int,
        date_range: ParsePeriod | None,
        stats: dict[str, Any],
    ) -> None:
        headers = {
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124 Safari/537.36"
        }
        timeout = httpx.Timeout(25.0, connect=15.0)
        proxy_url = _httpx_proxy_url(self.settings.telegram_proxy)
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=headers,
            proxy=proxy_url,
            trust_env=proxy_url is None,
        ) as client:
            for source in sources:
                username = (source.username or "").lstrip("@").strip()
                if not username:
                    continue
                try:
                    try:
                        response = await client.get(f"https://t.me/s/{username}")
                    except httpx.TimeoutException:
                        response = await client.get(f"https://t.me/s/{username}")
                    response.raise_for_status()
                    messages = self._parse_public_web_messages(response.text, username)[:limit]
                    newest_message_id = source.last_message_id or 0
                    newest_at = _as_utc(source.last_parsed_at)
                    stats["sources_processed"] += 1
                    for item in messages:
                        published_at = item["published_at"]
                        if date_range and published_at and not date_range.contains(published_at):
                            continue
                        text = item["text"]
                        if not text and not item.get("image_url"):
                            stats["articles_rejected"] += 1
                            continue
                        stats["posts_found"] += 1
                        stats["articles_found"] += 1
                        article, created = self._create_article_from_web_message(source, item)
                        if not created:
                            stats["duplicates"] += 1
                            stats["articles_skipped_duplicates"] += 1
                            continue
                        ProcessingPipeline(self.db).process_article(article, [])
                        stats["new_saved"] += 1
                        stats["articles_created"] += 1
                        stats["raw_saved"] += 1
                        stats["queued_processing"] += 0 if article.status == "processed" else 1
                        newest_message_id = max(newest_message_id, int(item["message_id"] or 0))
                        newest_at = max(newest_at, published_at) if newest_at and published_at else published_at or newest_at
                    if newest_message_id:
                        source.last_message_id = newest_message_id
                    if newest_at:
                        source.last_parsed_at = newest_at
                    source.last_success_at = datetime.now(tz=UTC)
                    source.last_error = None
                    self.db.commit()
                except Exception as exc:
                    self.db.rollback()
                    source.error_count = (source.error_count or 0) + 1
                    source.last_error = f"web_fallback:{exc.__class__.__name__}"
                    self.db.commit()
                    stats["errors_count"] += 1
                    stats["errors"].append(
                        {
                            "source_id": source.id,
                            "source": source.title,
                            "error_type": f"web_fallback:{exc.__class__.__name__}",
                            "error": str(exc),
                        }
                    )

    def _parse_public_web_messages(self, html_text: str, username: str) -> list[dict[str, Any]]:
        chunks = re.split(r'<div class="tgme_widget_message\b', html_text)
        items: list[dict[str, Any]] = []
        for chunk in chunks[1:]:
            data_post = re.search(r'data-post="([^"]+)"', chunk)
            if not data_post:
                continue
            post_ref = html.unescape(data_post.group(1))
            message_id_text = post_ref.rsplit("/", 1)[-1]
            try:
                message_id = int(message_id_text)
            except ValueError:
                continue
            text_match = re.search(
                r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                chunk,
                flags=re.S,
            )
            text = _strip_html(text_match.group(1)) if text_match else ""
            date_match = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
            published_at = _parse_telegram_datetime(date_match.group(1) if date_match else None)
            image_url = _telegram_web_image_url(chunk)
            url = f"https://t.me/{username}/{message_id}"
            items.append(
                {
                    "message_id": message_id,
                    "text": text,
                    "published_at": published_at,
                    "image_url": image_url,
                    "url": url,
                }
            )
        items.sort(key=lambda item: int(item["message_id"]), reverse=True)
        return items

    def _create_article_from_web_message(self, source: Source, item: dict[str, Any]) -> tuple[Article, bool]:
        message_id = int(item["message_id"])
        source_url = str(item["url"])
        existing = self.db.scalar(
            select(Article).where(
                or_(
                    Article.external_id == f"web:{source.id}:{message_id}",
                    Article.canonical_url == source_url,
                )
            )
        )
        if existing:
            image_url = item.get("image_url")
            if image_url and not _looks_like_telegram_web_junk_image(str(image_url)):
                current = existing.image_url or ""
                if not current or _looks_like_telegram_web_junk_image(current):
                    existing.image_url = str(image_url)
                    existing.raw_payload = _merge_raw_payload(
                        existing.raw_payload,
                        {"telegram_web_fallback": True, "image_url_repaired": True},
                    )
                    self.db.flush()
            return existing, False
        raw_text = str(item["text"] or "")
        published_at = item["published_at"] or datetime.now(tz=UTC)
        article = Article(
            source_id=source.id,
            telegram_message_id=message_id,
            telegram_channel_id=None,
            title="raw",
            raw_text=raw_text,
            clean_text="",
            summary="",
            image_url=item.get("image_url"),
            raw_payload=json.dumps({"telegram_web_fallback": True}, ensure_ascii=False),
            language=source.language,
            published_at=published_at,
            source_url=source_url,
            url=source_url,
            canonical_url=source_url,
            status="raw",
            text_hash=stable_text_hash(raw_text),
            content_hash=stable_text_hash(raw_text or source_url),
            external_id=f"web:{source.id}:{message_id}",
        )
        self.db.add(article)
        self.db.flush()
        return article, True

    def _source_identifier(self, source: Source) -> str | int | None:
        if source.username:
            return source.username
        invite_link = source.invite_link or ""
        if invite_link.startswith("tgid:"):
            try:
                return int(invite_link.removeprefix("tgid:"))
            except ValueError:
                return None
        return invite_link or None

    async def _resolve_source_entity(self, client: Any, source: Source) -> Any:
        identifier = self._source_identifier(source)
        if not identifier:
            raise ValueError("source_has_no_telegram_identifier")
        try:
            entity = await asyncio.wait_for(client.get_entity(identifier), timeout=15)
        except Exception:
            entity_id = self._source_entity_id(source)
            if entity_id is None:
                raise
            entity = await asyncio.wait_for(self._find_dialog_entity(client, entity_id), timeout=20)
        if entity is None:
            raise ValueError("telegram_dialog_not_found")
        if entity.__class__.__name__.lower() == "user" or getattr(entity, "bot", False):
            raise ValueError("telegram_source_is_not_channel")
        return entity

    def _source_entity_id(self, source: Source) -> int | None:
        invite_link = source.invite_link or ""
        if not invite_link.startswith("tgid:"):
            return None
        try:
            return int(invite_link.removeprefix("tgid:"))
        except ValueError:
            return None

    async def _find_dialog_entity(self, client: Any, entity_id: int) -> Any | None:
        async for dialog in client.iter_dialogs(limit=300):
            entity = getattr(dialog, "entity", None)
            if int(getattr(entity, "id", 0) or 0) == entity_id:
                return entity
        return None

    async def _list_messages(self, client: Any, entity: Any, iter_kwargs: dict[str, Any]) -> list[Any]:
        return [message async for message in client.iter_messages(entity, **iter_kwargs)]

    def ensure_default_sources(self) -> None:
        changed = False
        for source_data in TELEGRAM_SOURCES:
            source = self.db.scalar(select(Source).where(Source.username == source_data["username"]))
            if source:
                source.name = source.name or source.title
                changed = True
                continue
            self.db.add(
                Source(
                    name=source_data["title"],
                    title=source_data["title"],
                    username=source_data["username"],
                    type="telegram",
                    is_active=True,
                    trust_score=source_data["trust_score"],
                    language=source_data["language"],
                )
            )
            changed = True
        if changed:
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()

    def _lead_message(self, messages: list[Any]) -> Any:
        for message in messages:
            if (getattr(message, "message", None) or getattr(message, "text", "") or "").strip():
                return message
        return messages[0]

    def _has_content(self, messages: list[Any]) -> bool:
        has_text = any(
            (getattr(message, "message", None) or getattr(message, "text", "") or "").strip()
            for message in messages
        )
        return has_text or self._count_image_candidates(messages) > 0

    def _create_article_from_message(self, source: Source, entity: Any, message: Any) -> tuple[Article, bool]:
        channel_id = int(getattr(entity, "id", 0) or 0)
        message_id = int(getattr(message, "id", 0) or 0)
        existing = self.db.scalar(
            select(Article).where(
                Article.telegram_channel_id == channel_id,
                Article.telegram_message_id == message_id,
            )
        )
        if existing:
            return existing, False

        raw_text = getattr(message, "message", None) or getattr(message, "text", "") or ""
        published_at = getattr(message, "date", None) or datetime.now(tz=UTC)
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=UTC)
        reactions = getattr(getattr(message, "reactions", None), "results", None) or []
        reactions_count = sum(getattr(item, "count", 0) for item in reactions)
        username = source.username.lstrip("@") if source.username else None
        source_url = f"https://t.me/{username}/{message_id}" if username else None

        article = Article(
            source_id=source.id,
            telegram_message_id=message_id,
            telegram_channel_id=channel_id,
            title="raw",
            raw_text=raw_text,
            clean_text="",
            summary="",
            raw_payload=json.dumps(
                {
                    "telegram_grouped_id": str(getattr(message, "grouped_id", "") or ""),
                    "has_media": bool(getattr(message, "media", None)),
                },
                ensure_ascii=False,
            ),
            language=source.language,
            published_at=published_at,
            views_count=int(getattr(message, "views", 0) or 0),
            reactions_count=int(reactions_count),
            forwards_count=int(getattr(message, "forwards", 0) or 0),
            source_url=source_url,
            url=source_url,
            canonical_url=source_url,
            status="raw",
            text_hash=stable_text_hash(raw_text),
            content_hash=stable_text_hash(raw_text or source_url or f"{channel_id}:{message_id}"),
            external_id=f"{channel_id}:{message_id}",
        )
        self.db.add(article)
        self.db.flush()
        return article, True

    def _count_image_candidates(self, messages: list[Any]) -> int:
        count = 0
        for message in messages:
            media = getattr(message, "media", None)
            if not media:
                continue
            document = getattr(media, "document", None)
            photo = getattr(media, "photo", None) or getattr(message, "photo", None)
            mime_type = getattr(document, "mime_type", None) if document else "image/jpeg" if photo else None
            media_kind = self._media_kind(message, document, photo, mime_type)
            width, height = self._extract_dimensions(document, photo)
            if (
                mime_type in {"image/jpeg", "image/png", "image/webp"}
                and media_kind not in {"sticker", "gif", "video", "video_thumbnail"}
                and (width or 0) >= self.settings.min_image_width
                and (height or 0) >= self.settings.min_image_height
            ):
                count += 1
        return count

    def _process_article_with_media(self, article: Article, candidates: list[MediaCandidate]) -> None:
        usable = [candidate for candidate in candidates if candidate.local_path]
        if not usable:
            if article.status == "raw":
                ProcessingPipeline(self.db).process_article(article, [])
            return
        ProcessingPipeline(self.db).process_article(article, usable)
        self._select_video_if_needed(article)

    def _select_video_if_needed(self, article: Article) -> None:
        if article.selected_media_id:
            return
        for asset in article.media_assets:
            if str(asset.mime_type or "").startswith("video/") and asset.local_path:
                asset.is_selected = True
                asset.media_score = max(asset.media_score or 0, 55)
                asset.selection_reason = asset.selection_reason or "telegram_attached_video"
                article.selected_media_id = asset.id
                self.db.flush()
                return

    async def _collect_media_candidates(
        self,
        client: Any,
        source: Source,
        messages: list[Any] | Any,
    ) -> list[MediaCandidate]:
        if not isinstance(messages, list):
            messages = [messages]

        candidates: list[MediaCandidate] = []
        has_caption = any(bool(getattr(message, "message", None)) for message in messages)
        for message in messages:
            media = getattr(message, "media", None)
            if not media:
                continue

            document = getattr(media, "document", None)
            photo = getattr(media, "photo", None) or getattr(message, "photo", None)
            mime_type = getattr(document, "mime_type", None) if document else "image/jpeg" if photo else None
            media_kind = self._media_kind(message, document, photo, mime_type)
            grouped_id = str(getattr(message, "grouped_id", "") or "") or None
            width, height = self._extract_dimensions(document, photo)
            file_size = getattr(document, "size", None) if document else self._photo_file_size(photo)

            if media_kind in {"sticker", "gif"}:
                continue
            if media_kind == "video":
                if self._video_downloads_this_run >= self.settings.max_telegram_video_downloads_per_run:
                    continue
                if file_size and file_size > self.settings.max_telegram_video_file_size_bytes:
                    continue
                path = await self._download_media(client, message)
                if not path:
                    continue
                self._video_downloads_this_run += 1
                candidates.append(
                    MediaCandidate(
                        telegram_message_id=getattr(message, "id", None),
                        source_id=source.id,
                        local_path=path,
                        original_filename=Path(path).name,
                        mime_type=mime_type or "video/mp4",
                        width=width,
                        height=height,
                        file_size=file_size,
                        media_kind="video",
                        grouped_id=grouped_id,
                        has_caption=has_caption,
                    )
                )
                continue

            if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
                continue

            if file_size and file_size > self.settings.max_media_file_size_bytes:
                continue
            path = await self._download_media(client, message)
            if not path:
                continue
            candidates.append(
                MediaCandidate(
                    telegram_message_id=getattr(message, "id", None),
                    source_id=source.id,
                    local_path=path,
                    original_filename=Path(path).name if path else None,
                    mime_type=mime_type,
                    width=width,
                    height=height,
                    file_size=file_size,
                    media_kind="photo" if photo else "document",
                    grouped_id=grouped_id,
                    is_attached_photo=bool(photo),
                    has_caption=has_caption,
                )
            )
        return candidates

    async def _download_media(self, client: Any, message: Any) -> str | None:
        target = self.settings.media_storage_path
        target.mkdir(parents=True, exist_ok=True)
        try:
            downloaded = await asyncio.wait_for(client.download_media(message, file=str(target)), timeout=35)
        except Exception:
            logger.exception("Media download failed for message %s", getattr(message, "id", None))
            return None
        return str(downloaded) if downloaded else None

    def _extract_dimensions(self, document: Any, photo: Any) -> tuple[int | None, int | None]:
        attrs = getattr(document, "attributes", []) if document else []
        for attr in attrs:
            width = getattr(attr, "w", None)
            height = getattr(attr, "h", None)
            if width and height:
                return int(width), int(height)
        sizes = getattr(photo, "sizes", []) if photo else []
        if sizes:
            largest = max(sizes, key=lambda item: getattr(item, "w", 0) * getattr(item, "h", 0))
            return getattr(largest, "w", None), getattr(largest, "h", None)
        return None, None

    def _photo_file_size(self, photo: Any) -> int | None:
        sizes = getattr(photo, "sizes", []) if photo else []
        if not sizes:
            return None
        largest = max(sizes, key=lambda item: getattr(item, "size", 0) or 0)
        return getattr(largest, "size", None)

    def _media_kind(self, message: Any, document: Any, photo: Any, mime_type: str | None) -> str:
        if getattr(message, "sticker", None):
            return "sticker"
        if getattr(message, "gif", None):
            return "gif"
        if getattr(message, "video", None):
            return "video"
        attrs = getattr(document, "attributes", []) if document else []
        attr_names = {attr.__class__.__name__.lower() for attr in attrs}
        if any("sticker" in name for name in attr_names):
            return "sticker"
        if any("animated" in name for name in attr_names) or mime_type == "image/gif":
            return "gif"
        if str(mime_type or "").startswith("video/"):
            return "video"
        if photo:
            return "photo"
        return "document"


def _telegram_client_options(settings: Settings) -> dict[str, Any]:
    return {
        "timeout": 8,
        "connection_retries": 1,
        "retry_delay": 1,
        "proxy": _telegram_proxy(settings.telegram_proxy),
    }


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


def _httpx_proxy_url(value: str | None) -> str | None:
    proxy_url = value or _autodetect_local_proxy()
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url)
    if not parsed.hostname or not parsed.port:
        return None
    scheme = parsed.scheme or "http"
    # httpx needs the optional socksio package for socks:// URLs. Local Xray/Happ
    # mixed ports accept HTTP CONNECT too, so use HTTP for web fallback pages.
    if scheme.startswith("socks"):
        scheme = "http"
    auth = ""
    if parsed.username:
        auth = parsed.username
        if parsed.password:
            auth += f":{parsed.password}"
        auth += "@"
    return f"{scheme}://{auth}{parsed.hostname}:{parsed.port}"


def _autodetect_local_proxy() -> str | None:
    for port in (10808, 1080, 7890, 7891, 2080, 9050):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                return f"socks5://127.0.0.1:{port}"
        except OSError:
            continue
    return None


def _strip_html(value: str) -> str:
    value = re.sub(r"(?i)<br\s*/?>", "\n", value)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n\s+", "\n", value)
    return value.strip()


def _telegram_web_image_url(chunk: str) -> str | None:
    candidates = [
        html.unescape(match)
        for match in re.findall(r"background-image:url\('([^']+)'\)", chunk)
    ]
    candidates.extend(
        html.unescape(match)
        for match in re.findall(r'<img[^>]+src="([^"]+)"', chunk)
    )
    for candidate in candidates:
        normalized = _normalize_telegram_web_url(candidate)
        if normalized and not _looks_like_telegram_web_junk_image(normalized):
            return normalized
    return None


def _normalize_telegram_web_url(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if value.startswith("//"):
        return f"https:{value}"
    return value


def _looks_like_telegram_web_junk_image(value: str) -> bool:
    lowered = (value or "").lower().split("?", 1)[0]
    return any(
        marker in lowered
        for marker in (
            "telegram.org/img/emoji",
            "/emoji/",
            "tgme_widget_message_user_photo",
            "sticker",
            ".tgs",
            ".webm",
            ".gif",
        )
    )


def _merge_raw_payload(raw_payload: str | None, updates: dict[str, Any]) -> str:
    try:
        payload = json.loads(raw_payload or "{}")
        if not isinstance(payload, dict):
            payload = {}
    except ValueError:
        payload = {}
    payload.update(updates)
    return json.dumps(payload, ensure_ascii=False)


def _parse_telegram_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now(tz=UTC)
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return datetime.now(tz=UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
