from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.ingestion.parsers.telegram_sources import TELEGRAM_SOURCES
from app.models.news import Article
from app.models.source import Source
from app.processing.media_selector import MediaCandidate
from app.processing.pipeline import ProcessingPipeline
from app.utils.logger import get_logger
from app.utils.text_utils import stable_text_hash

try:  # Telethon is optional for demo/local inspection.
    from telethon import TelegramClient
    from telethon.errors import FloodWaitError, RPCError, SessionPasswordNeededError
except Exception:  # pragma: no cover - exercised when dependency is absent.
    TelegramClient = None
    FloodWaitError = RPCError = SessionPasswordNeededError = None


logger = get_logger(__name__)
_LAST_PHONE_CODE_HASH: str | None = None


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(slots=True)
class TelegramAuthState:
    configured: bool
    authorized: bool
    phone_code_hash: str | None = None
    message: str = ""


class TelegramClientService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: Any | None = None
        self._phone_code_hash: str | None = None

    def is_configured(self) -> bool:
        return bool(TelegramClient and self.settings.telegram_ready)

    def _session_path(self) -> str:
        session_dir = Path("sessions")
        session_dir.mkdir(parents=True, exist_ok=True)
        return str(session_dir / self.settings.telegram_session_name)

    def _get_client(self) -> Any:
        if not self.is_configured():
            raise RuntimeError("Telethon or Telegram credentials are not configured")
        if self._client is None:
            self._client = TelegramClient(
                self._session_path(),
                self.settings.telegram_api_id,
                self.settings.telegram_api_hash,
            )
        return self._client

    async def start_auth(self) -> TelegramAuthState:
        global _LAST_PHONE_CODE_HASH
        if not self.is_configured():
            return TelegramAuthState(False, False, message="Telegram credentials are not configured")
        client = self._get_client()
        await client.connect()
        if await client.is_user_authorized():
            return TelegramAuthState(True, True, message="Telegram account is already authorized")
        sent = await client.send_code_request(self.settings.telegram_phone)
        self._phone_code_hash = sent.phone_code_hash
        _LAST_PHONE_CODE_HASH = sent.phone_code_hash
        return TelegramAuthState(
            True,
            False,
            phone_code_hash=self._phone_code_hash,
            message=f"Code sent to {self.settings.masked_phone}",
        )

    async def confirm_auth(self, code: str, password: str | None = None) -> TelegramAuthState:
        global _LAST_PHONE_CODE_HASH
        if not self.is_configured():
            return TelegramAuthState(False, False, message="Telegram credentials are not configured")
        client = self._get_client()
        await client.connect()
        if await client.is_user_authorized():
            return TelegramAuthState(True, True, message="Telegram account is already authorized")
        phone_code_hash = self._phone_code_hash or _LAST_PHONE_CODE_HASH
        if not phone_code_hash:
            return TelegramAuthState(True, False, message="Telegram auth must be started before code confirmation")
        try:
            await client.sign_in(
                self.settings.telegram_phone,
                code,
                phone_code_hash=phone_code_hash,
            )
        except SessionPasswordNeededError:
            telegram_password = password or self.settings.telegram_password
            if not telegram_password:
                return TelegramAuthState(True, False, message="Telegram 2FA password is required")
            await client.sign_in(password=telegram_password)
        return TelegramAuthState(True, True, message="Telegram account authorized")

    async def ensure_authorized_client(self) -> Any:
        client = self._get_client()
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram account is not authorized. Use /auth/telegram/start first")
        return client

    async def disconnect(self) -> None:
        if self._client is not None and self._client.is_connected():
            await self._client.disconnect()


class TelegramParser:
    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.client_service = TelegramClientService(self.settings)

    async def run(
        self,
        limit: int | None = None,
        source_usernames: list[str] | None = None,
    ) -> dict[str, Any]:
        limit = min(limit or self.settings.parser_limit_per_source, self.settings.parser_limit_per_source)
        self.ensure_default_sources()
        query = select(Source).where(Source.type == "telegram").where(Source.is_active.is_(True))
        if source_usernames:
            query = query.where(Source.username.in_(source_usernames))
        sources = self.db.scalars(query).all()

        if not self.client_service.is_configured():
            return self._seed_demo_data(sources)

        stats = {
            "sources": len(sources),
            "posts_found": 0,
            "new_saved": 0,
            "raw_saved": 0,
            "queued_processing": 0,
            "duplicates": 0,
            "media_found": 0,
            "media_downloaded": 0,
            "media_selected": 0,
            "errors": [],
        }
        client = await self.client_service.ensure_authorized_client()
        try:
            for source in sources:
                identifier = source.username or source.invite_link
                if not identifier:
                    continue
                try:
                    entity = await client.get_entity(identifier)
                    iter_kwargs = {"limit": limit}
                    if source.last_message_id:
                        iter_kwargs["min_id"] = source.last_message_id
                    messages = [message async for message in client.iter_messages(entity, **iter_kwargs)]
                    processed_groups: set[str] = set()
                    newest_message_id = source.last_message_id or 0
                    newest_at = _as_utc(source.last_parsed_at)
                    for message in messages:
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
                        stats["posts_found"] += 1
                        article, created = self._create_article_from_message(source, entity, lead_message)
                        if not created:
                            stats["duplicates"] += 1
                            continue
                        stats["media_found"] += self._count_image_candidates(album_messages)
                        stats["new_saved"] += 1
                        stats["raw_saved"] += 1
                        stats["queued_processing"] += 1
                        newest_message_id = max(newest_message_id, int(getattr(lead_message, "id", 0) or 0))
                        published_at = getattr(lead_message, "date", None)
                        if published_at:
                            published_at = _as_utc(published_at)
                            newest_at = max(newest_at, published_at) if newest_at else published_at
                    if newest_message_id:
                        source.last_message_id = newest_message_id
                    if newest_at:
                        source.last_parsed_at = newest_at
                    self.db.commit()
                except FloodWaitError as exc:
                    wait_seconds = getattr(exc, "seconds", 0)
                    stats["errors"].append({"source": source.title, "error": f"FloodWait:{wait_seconds}"})
                    logger.warning("Telegram FloodWait for source %s: %s seconds", source.title, wait_seconds)
                    await asyncio.sleep(min(wait_seconds, 60))
                except RPCError as exc:
                    stats["errors"].append({"source": source.title, "error": exc.__class__.__name__})
                    logger.exception("Telegram RPC error for source %s", source.title)
                except Exception as exc:
                    stats["errors"].append({"source": source.title, "error": str(exc)})
                    logger.exception("Telegram parser error for source %s", source.title)
        finally:
            await self.client_service.disconnect()

        return stats

    def ensure_default_sources(self) -> None:
        changed = False
        demo = self.db.scalar(select(Source).where(Source.username == "demo_ai_news"))
        if demo and self.client_service.is_configured() and demo.is_active:
            demo.is_active = False
            changed = True
        for source_data in TELEGRAM_SOURCES:
            source = self.db.scalar(select(Source).where(Source.username == source_data["username"]))
            if source:
                continue
            self.db.add(
                Source(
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
            status="raw",
            text_hash=stable_text_hash(raw_text),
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

            if mime_type not in {"image/jpeg", "image/png", "image/webp"} or media_kind in {"sticker", "gif", "video", "video_thumbnail"}:
                candidates.append(
                    MediaCandidate(
                        telegram_message_id=getattr(message, "id", None),
                        source_id=source.id,
                        local_path=None,
                        original_filename=None,
                        mime_type=mime_type,
                        width=width,
                        height=height,
                        file_size=file_size,
                        media_kind=media_kind,
                        grouped_id=grouped_id,
                        has_caption=has_caption,
                    )
                )
                continue

            path = await self._download_media(client, message)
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
            downloaded = await client.download_media(message, file=str(target))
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
            return "video_thumbnail"
        attrs = getattr(document, "attributes", []) if document else []
        attr_names = {attr.__class__.__name__.lower() for attr in attrs}
        if any("sticker" in name for name in attr_names):
            return "sticker"
        if any("animated" in name for name in attr_names) or mime_type == "image/gif":
            return "gif"
        if str(mime_type or "").startswith("video/"):
            return "video_thumbnail"
        if photo:
            return "photo"
        return "document"

    def _seed_demo_data(self, sources: list[Source]) -> dict[str, Any]:
        if not self.settings.demo_data_enabled:
            return {
                "sources": len(sources),
                "posts_found": 0,
                "new_saved": 0,
                "duplicates": 0,
                "media_found": 0,
                "media_downloaded": 0,
                "media_selected": 0,
                "errors": [{"source": "telegram", "error": "credentials_not_configured"}],
            }
        if not sources:
            source = self.db.scalar(select(Source).where(Source.username == "demo_ai_news"))
            if not source:
                source = Source(
                    title="Demo AI News",
                    username="demo_ai_news",
                    type="telegram",
                    is_active=True,
                    trust_score=14,
                    language="ru",
                )
                self.db.add(source)
                try:
                    self.db.flush()
                except IntegrityError:
                    self.db.rollback()
                    source = self.db.scalar(select(Source).where(Source.username == "demo_ai_news"))
                    if not source:
                        raise
            sources = [source]

        source = sources[0]
        existing = self.db.scalar(select(Article).where(Article.telegram_channel_id == 1001))
        if existing:
            return {
                "sources": len(sources),
                "posts_found": 3,
                "new_saved": 0,
                "duplicates": 3,
                "media_found": 0,
                "media_downloaded": 0,
                "media_selected": 0,
                "errors": [],
                "mode": "demo",
            }

        demo_posts = [
            (
                1,
                "OpenAI представила обновление модели для анализа новостных потоков.\n"
                "Система лучше выделяет факты, убирает кликбейт и объясняет, почему материал важен.",
                "technology",
                [("demo-main-ai.jpg", "image/jpeg", 1280, 720, 450000, "photo", "demo-ai-1")],
            ),
            (
                2,
                "Банки тестируют персональные дайджесты для инвесторов.\n"
                "Алгоритм объединяет повторяющиеся новости рынка и показывает ссылки на оригиналы.",
                "business",
                [("avatar-bank-logo.png", "image/png", 180, 180, 14000, "photo", "demo-bad-logo")],
            ),
            (
                3,
                "Ученые опубликовали исследование о проверке расхождений в новостях.\n"
                "Метод сравнивает несколько источников и подсвечивает спорные утверждения.",
                "science",
                [
                    ("research-wide.jpg", "image/jpeg", 1400, 900, 620000, "photo", "demo-science-1"),
                    ("research-thumb.jpg", "image/jpeg", 320, 180, 32000, "photo", "demo-science-small"),
                ],
            ),
        ]
        pipeline = ProcessingPipeline(self.db)
        media_found = 0
        selected = 0
        for message_id, raw_text, _topic, media_items in demo_posts:
            article = Article(
                source_id=source.id,
                telegram_message_id=message_id,
                telegram_channel_id=1001,
                title="raw",
                raw_text=raw_text,
                clean_text="",
                summary="",
                language="ru",
                published_at=datetime.now(tz=UTC),
                views_count=2500 + message_id * 700,
                reactions_count=120 + message_id * 20,
                forwards_count=15 + message_id,
                source_url=f"https://t.me/{source.username}/{message_id}",
                status="raw",
                text_hash=stable_text_hash(raw_text),
            )
            self.db.add(article)
            self.db.flush()
            candidates = [
                MediaCandidate(
                    telegram_message_id=message_id,
                    source_id=source.id,
                    local_path=None,
                    original_filename=filename,
                    mime_type=mime_type,
                    width=width,
                    height=height,
                    file_size=file_size,
                    media_kind=kind,
                    perceptual_hash=phash,
                    is_attached_photo=True,
                    has_caption=True,
                )
                for filename, mime_type, width, height, file_size, kind, phash in media_items
            ]
            media_found += len(candidates)
            pipeline.process_article(article, candidates)
            selected += 1 if article.selected_media_id else 0
        self.db.commit()
        return {
            "sources": len(sources),
            "posts_found": len(demo_posts),
            "new_saved": len(demo_posts),
            "duplicates": 0,
            "media_found": media_found,
            "media_downloaded": 0,
            "media_selected": selected,
            "errors": [],
            "mode": "demo",
        }
