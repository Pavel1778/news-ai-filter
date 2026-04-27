from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha1
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ingestion.rss.rss_client import RSSClient
from app.ingestion.rss.rss_sources import RSS_SOURCES
from app.models.news import Article
from app.models.source import Source
from app.processing.media_selector import MediaCandidate
from app.utils.logger import get_logger
from app.utils.text_utils import normalize_spaces, stable_text_hash


logger = get_logger(__name__)
TAG_RE = re.compile(r"<[^>]+>")
IMG_SRC_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.IGNORECASE)
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


@dataclass(slots=True)
class RSSItem:
    external_id: str
    title: str
    link: str | None
    description: str
    published_at: datetime
    media_urls: list[str]


class RSSPipeline:
    def __init__(self, db: Session, client: RSSClient | None = None) -> None:
        self.db = db
        self.client = client or RSSClient()

    async def run(
        self,
        limit: int | None = None,
        source_usernames: list[str] | None = None,
    ) -> dict[str, Any]:
        self.ensure_default_sources()
        query = select(Source).where(Source.type == "rss").where(Source.is_active.is_(True))
        if source_usernames:
            query = query.where(Source.username.in_(source_usernames))
        sources = self.db.scalars(query).all()
        limit = limit or 20
        stats: dict[str, Any] = {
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
            "mode": "rss",
        }

        async with self.client:
            for source in sources:
                await self._ingest_source(source, limit, stats)
        return stats

    async def _ingest_source(self, source: Source, limit: int, stats: dict[str, Any]) -> None:
        feed_url = source.invite_link
        if not feed_url:
            return
        try:
            xml_bytes = await self.client.fetch(feed_url)
            items = self.parse_feed(xml_bytes)[:limit]
            last_parsed_at = _as_utc(source.last_parsed_at)
            if last_parsed_at:
                items = [item for item in items if _as_utc(item.published_at) > last_parsed_at]
            stats["posts_found"] += len(items)
            newest_at = last_parsed_at
            newest_message_id = source.last_message_id or 0
            created_articles: list[Article] = []
            for item in items:
                article, created = self._create_article(source, item)
                if not created:
                    stats["duplicates"] += 1
                    continue
                created_articles.append(article)
                item_published_at = _as_utc(item.published_at)
                newest_at = max(newest_at, item_published_at) if newest_at else item_published_at
                newest_message_id = max(newest_message_id, article.telegram_message_id or 0)
                stats["media_found"] += min(len(item.media_urls), 4)
            if created_articles:
                stats["new_saved"] += len(created_articles)
                stats["raw_saved"] += len(created_articles)
                stats["queued_processing"] += len(created_articles)
            if newest_at:
                source.last_parsed_at = newest_at
            if newest_message_id:
                source.last_message_id = newest_message_id
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            stats["errors"].append({"source": source.title, "error": str(exc)})
            logger.exception("RSS ingestion failed for %s", source.title)

    def ensure_default_sources(self) -> None:
        changed = False
        for source_data in RSS_SOURCES:
            source = self.db.scalar(select(Source).where(Source.username == source_data["username"]))
            if source:
                continue
            self.db.add(
                Source(
                    title=source_data["title"],
                    username=source_data["username"],
                    invite_link=source_data["feed_url"],
                    type="rss",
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

    def parse_feed(self, xml_bytes: bytes) -> list[RSSItem]:
        root = ET.fromstring(xml_bytes.lstrip(b"\xef\xbb\xbf"))
        items = root.findall(".//item")
        if not items:
            items = root.findall("{http://www.w3.org/2005/Atom}entry")
        return [self._parse_item(item) for item in items]

    def _parse_item(self, item: ET.Element) -> RSSItem:
        title = _text(item, "title") or "Untitled"
        link = _text(item, "link") or _atom_link(item)
        guid = _text(item, "guid") or _text(item, "id") or link or title
        raw_description = (
            _text(item, "description")
            or _text(item, "summary")
            or _namespaced_text(item, "encoded")
            or ""
        )
        clean_description = _html_to_text(raw_description)
        pub_date = _text(item, "pubDate") or _text(item, "published") or _text(item, "updated")
        published_at = _parse_datetime(pub_date)
        media_urls = _extract_media_urls(item, raw_description)
        return RSSItem(
            external_id=guid,
            title=_html_to_text(title),
            link=link,
            description=clean_description,
            published_at=published_at,
            media_urls=media_urls,
        )

    def _create_article(self, source: Source, item: RSSItem) -> tuple[Article, bool]:
        external_hash = sha1(f"{source.id}:{item.external_id}".encode("utf-8")).hexdigest()
        message_id = int(external_hash[:12], 16) % 2_000_000_000
        channel_id = -int(source.id)
        existing = self.db.scalar(
            select(Article).where(
                Article.telegram_channel_id == channel_id,
                Article.telegram_message_id == message_id,
            )
        )
        if existing:
            return existing, False
        if item.link:
            existing_by_url = self.db.scalar(select(Article).where(Article.source_url == item.link))
            if existing_by_url:
                return existing_by_url, False
        description = item.description if item.description != item.title else ""
        raw_text = f"{item.title}\n{description}".strip()
        article = Article(
            source_id=source.id,
            telegram_message_id=message_id,
            telegram_channel_id=channel_id,
            title=item.title[:180],
            raw_text=raw_text,
            clean_text="",
            summary="",
            raw_payload=json.dumps({"media_urls": item.media_urls[:4], "external_id": item.external_id}, ensure_ascii=False),
            language=source.language,
            published_at=item.published_at,
            views_count=0,
            reactions_count=0,
            forwards_count=0,
            source_url=item.link,
            status="raw",
            text_hash=stable_text_hash(raw_text),
        )
        self.db.add(article)
        self.db.flush()
        return article, True

    async def _media_candidates(
        self,
        source: Source,
        item: RSSItem,
        message_id: int | None,
    ) -> list[MediaCandidate]:
        candidates: list[MediaCandidate] = []
        for index, media_url in enumerate(item.media_urls[:4]):
            probe = await self.client.probe_image(media_url)
            mime_type = probe.mime_type or _mime_from_url(media_url)
            parsed = urlparse(media_url)
            filename = parsed.path.rsplit("/", 1)[-1] or f"rss-image-{index}.jpg"
            candidates.append(
                MediaCandidate(
                    telegram_message_id=message_id,
                    source_id=source.id,
                    local_path=media_url,
                    original_filename=filename[:255],
                    mime_type=mime_type,
                    width=probe.width,
                    height=probe.height,
                    file_size=probe.file_size,
                    media_kind="rss_image",
                    grouped_id=None,
                    perceptual_hash=sha1(media_url.encode("utf-8")).hexdigest()[:24],
                    is_attached_photo=False,
                    has_caption=bool(item.description),
                    from_web_preview=False,
                )
            )
        return candidates


def _text(item: ET.Element, tag: str) -> str | None:
    child = item.find(tag)
    if child is None:
        child = item.find(f"{{http://www.w3.org/2005/Atom}}{tag}")
    if child is None or child.text is None:
        return None
    return child.text.strip()


def _namespaced_text(item: ET.Element, local_name: str) -> str | None:
    for child in item:
        if child.tag.endswith(f"}}{local_name}") and child.text:
            return child.text.strip()
    return None


def _atom_link(item: ET.Element) -> str | None:
    for child in item.findall("{http://www.w3.org/2005/Atom}link"):
        href = child.attrib.get("href")
        if href:
            return href
    return None


def _html_to_text(value: str) -> str:
    text = html.unescape(TAG_RE.sub(" ", value or ""))
    return normalize_spaces(text)


def _parse_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now(tz=UTC)
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(tz=UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _extract_media_urls(item: ET.Element, html_description: str = "") -> list[str]:
    urls: list[str] = []
    for url in IMG_SRC_RE.findall(html_description or ""):
        if _looks_like_image_url(url) and url not in urls:
            urls.append(html.unescape(url))
    for child in item.iter():
        url = child.attrib.get("url") or child.attrib.get("href")
        media_type = child.attrib.get("type", "").lower()
        medium = child.attrib.get("medium", "").lower()
        tag = child.tag.lower()
        if not url:
            continue
        looks_image = (
            media_type.startswith("image/")
            or medium == "image"
            or _looks_like_image_url(url)
            or "thumbnail" in tag
            or "content" in tag and "media" in tag
        )
        if looks_image and url not in urls:
            urls.append(url)
    return urls


def _looks_like_image_url(url: str) -> bool:
    parsed_path = urlparse(url).path.lower()
    if parsed_path.endswith(IMAGE_EXTENSIONS):
        return True
    return any(marker in parsed_path for marker in ("/image/", "/images/", "/uploads/", "/media/"))


def _mime_from_url(url: str) -> str | None:
    path = urlparse(url).path.lower()
    if path.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if path.endswith(".png"):
        return "image/png"
    if path.endswith(".webp"):
        return "image/webp"
    return None
