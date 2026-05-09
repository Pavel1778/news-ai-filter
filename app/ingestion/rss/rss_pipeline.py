from __future__ import annotations

import asyncio
import html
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

from app.ingestion.article_extractor import extract_article
from app.ingestion.article_store import ArticleStore
from app.ingestion.dto import ParsedArticle
from app.ingestion.rss.rss_client import RSSClient
from app.ingestion.rss.rss_sources import RSS_SOURCES
from app.models.news import Article
from app.models.source import Source
from app.processing.media_selector import MediaCandidate
from app.utils.logger import get_logger
from app.utils.text_utils import normalize_spaces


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
        source_ids: list[int] | None = None,
        date_range: Any | None = None,
    ) -> dict[str, Any]:
        self.ensure_default_sources()
        query = select(Source).where(Source.type == "rss").where(Source.is_active.is_(True))
        if source_usernames:
            query = query.where(Source.username.in_(source_usernames))
        if source_ids:
            query = query.where(Source.id.in_(source_ids))
        sources = self.db.scalars(query).all()
        limit = limit or 20
        stats: dict[str, Any] = {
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
            "mode": "rss",
        }

        async with self.client:
            for source in sources:
                await self._ingest_source(source, limit, stats, date_range)
        return stats

    async def _ingest_source(
        self,
        source: Source,
        limit: int,
        stats: dict[str, Any],
        date_range: Any | None = None,
    ) -> None:
        feed_url = source.rss_url or source.invite_link
        if not feed_url:
            return
        try:
            xml_bytes = await self.client.fetch(feed_url)
            items = self.parse_feed(xml_bytes)
            last_parsed_at = _as_utc(source.last_parsed_at)
            if date_range:
                items = [item for item in items if date_range.contains(item.published_at)]
            elif last_parsed_at:
                items = [item for item in items if _as_utc(item.published_at) > last_parsed_at]
            items = items[:limit]
            stats["sources_processed"] += 1
            stats["posts_found"] += len(items)
            stats["articles_found"] += len(items)
            newest_at = last_parsed_at
            newest_message_id = source.last_message_id or 0
            items, skipped_duplicates = self._split_new_items(source.id, items)
            if skipped_duplicates:
                stats["duplicates"] += skipped_duplicates
                stats["articles_skipped_duplicates"] += skipped_duplicates
            store = ArticleStore(self.db)
            for chunk_start in range(0, len(items), 10):
                parsed_items = await self._parse_items_limited(source, items[chunk_start : chunk_start + 10])
                for item, parsed in parsed_items:
                    if isinstance(parsed, Exception):
                        stats["errors_count"] += 1
                        stats["errors"].append(
                            {
                                "source_id": source.id,
                                "source": source.title,
                                "url": item.link,
                                "error_type": parsed.__class__.__name__,
                                "error": str(parsed),
                            }
                        )
                        continue
                    article, state = store.save(parsed)
                    if state == "duplicate":
                        stats["duplicates"] += 1
                        stats["articles_skipped_duplicates"] += 1
                        continue
                    if state.startswith("rejected"):
                        stats["articles_rejected"] += 1
                        continue
                    item_published_at = _as_utc(item.published_at)
                    newest_at = max(newest_at, item_published_at) if newest_at else item_published_at
                    newest_message_id = max(newest_message_id, article.id if article else 0)
                    stats["media_found"] += min(len(item.media_urls), 4)
                    stats["new_saved"] += 1
                    stats["articles_created"] += 1
                    stats["raw_saved"] += 1
                    stats["queued_processing"] += 1
                self.db.commit()
            if newest_at:
                source.last_parsed_at = newest_at
                source.last_success_at = datetime.now(tz=UTC)
            if newest_message_id:
                source.last_message_id = newest_message_id
            source.last_error = None
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            source.error_count = (source.error_count or 0) + 1
            source.last_error = str(exc)
            self.db.add(source)
            self.db.commit()
            stats["errors_count"] += 1
            stats["errors"].append({"source": source.title, "error": str(exc)})
            logger.exception("RSS ingestion failed for %s", source.title)

    def _split_new_items(self, source_id: int, items: list[RSSItem]) -> tuple[list[RSSItem], int]:
        if not items:
            return [], 0

        external_ids = [item.external_id for item in items if item.external_id]
        links = [item.link for item in items if item.link]

        existing_external_ids: set[str] = set()
        existing_links: set[str] = set()

        if external_ids:
            existing_external_ids = set(
                self.db.scalars(
                    select(Article.external_id).where(
                        Article.source_id == source_id,
                        Article.external_id.in_(external_ids),
                    )
                )
            )
        if links:
            link_rows = self.db.execute(
                select(Article.url, Article.source_url, Article.canonical_url).where(
                    (Article.url.in_(links))
                    | (Article.source_url.in_(links))
                    | (Article.canonical_url.in_(links))
                )
            )
            for row in link_rows:
                existing_links.update(value for value in row if value)

        new_items = [
            item
            for item in items
            if item.external_id not in existing_external_ids and (item.link is None or item.link not in existing_links)
        ]
        return new_items, len(items) - len(new_items)

    async def _parse_items_limited(
        self,
        source: Source,
        items: list[RSSItem],
        concurrency: int = 6,
    ) -> list[tuple[RSSItem, ParsedArticle | Exception]]:
        semaphore = asyncio.Semaphore(concurrency)

        async def parse_one(item: RSSItem) -> tuple[RSSItem, ParsedArticle | Exception]:
            async with semaphore:
                try:
                    return item, await self._parsed_article(source, item)
                except Exception as exc:
                    return item, exc

        return await asyncio.gather(*(parse_one(item) for item in items))

    def ensure_default_sources(self) -> None:
        changed = False
        for source_data in RSS_SOURCES:
            source = self.db.scalar(select(Source).where(Source.username == source_data["username"]))
            if source:
                source.name = source.name or source.title
                source.rss_url = source.rss_url or source.invite_link or source_data["feed_url"]
                source.invite_link = source.invite_link or source.rss_url
                changed = True
                continue
            self.db.add(
                Source(
                    name=source_data["title"],
                    title=source_data["title"],
                    username=source_data["username"],
                    rss_url=source_data["feed_url"],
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
        try:
            return self._parse_feed_with_selectolax(xml_bytes)
        except Exception:
            return self._parse_feed_with_elementtree(xml_bytes)

    def _parse_feed_with_elementtree(self, xml_bytes: bytes) -> list[RSSItem]:
        root = ET.fromstring(xml_bytes.lstrip(b"\xef\xbb\xbf"))
        items = root.findall(".//item")
        if not items:
            items = root.findall("{http://www.w3.org/2005/Atom}entry")
        return [self._parse_item(item) for item in items]

    def _parse_feed_with_selectolax(self, xml_bytes: bytes) -> list[RSSItem]:
        from selectolax.parser import HTMLParser

        tree = HTMLParser(xml_bytes.decode("utf-8", errors="replace").lstrip("\ufeff"))
        nodes = tree.css("item")
        if not nodes:
            nodes = tree.css("entry")
        return [self._parse_selectolax_item(node) for node in nodes]

    def _parse_selectolax_item(self, item: Any) -> RSSItem:
        title = _node_text(item, "title") or "Untitled"
        link = _node_text(item, "link") or _atom_link_node(item)
        guid = _node_text(item, "guid") or _node_text(item, "id") or link or title
        description_node = (
            _node_first(item, "description")
            or _node_first(item, "summary")
            or _node_first(item, "content\\:encoded")
            or _node_first(item, "encoded")
        )
        raw_description = _node_html(description_node) if description_node is not None else ""
        clean_description = _html_to_text(raw_description)
        pub_date = _node_text(item, "pubDate") or _node_text(item, "published") or _node_text(item, "updated")
        published_at = _parse_datetime(pub_date)
        media_urls = _extract_media_urls_from_node(item, raw_description)
        return RSSItem(
            external_id=guid,
            title=_html_to_text(title),
            link=link,
            description=clean_description,
            published_at=published_at,
            media_urls=media_urls,
        )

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

    async def _parsed_article(self, source: Source, item: RSSItem) -> ParsedArticle:
        extracted = None
        if item.link:
            try:
                html_bytes = await self.client.fetch(item.link)
                extracted = extract_article(html_bytes, item.link)
            except Exception:
                extracted = None
        full_text = (extracted.text if extracted and extracted.text else item.description).strip()
        title = (extracted.title if extracted and extracted.title else item.title).strip()
        image_url = extracted.image_url if extracted and extracted.image_url else (item.media_urls[0] if item.media_urls else None)
        return ParsedArticle(
            source_id=source.id,
            external_id=item.external_id,
            url=item.link,
            canonical_url=extracted.canonical_url if extracted else None,
            title=title,
            raw_text=f"{title}\n{full_text}".strip(),
            clean_text=full_text,
            image_url=image_url,
            published_at=extracted.published_at if extracted and extracted.published_at else item.published_at,
            published_at_is_estimated=False,
            author=extracted.author if extracted else None,
            language=source.language,
            raw_payload={"media_urls": item.media_urls[:4], "external_id": item.external_id},
        )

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


def _node_first(item: Any, selector: str) -> Any | None:
    try:
        return item.css_first(selector)
    except Exception:
        return None


def _node_text(item: Any, selector: str) -> str | None:
    child = _node_first(item, selector)
    if child is None:
        return None
    try:
        text = child.text(strip=True)
    except TypeError:
        text = child.text()
    return text.strip() if text else None


def _node_html(node: Any) -> str:
    if node is None:
        return ""
    html_value = getattr(node, "html", "")
    if callable(html_value):
        html_value = html_value()
    if html_value:
        return str(html_value)
    try:
        return node.text() or ""
    except TypeError:
        return node.text(strip=True) or ""


def _atom_link_node(item: Any) -> str | None:
    for child in item.css("link"):
        href = child.attributes.get("href")
        if href:
            return href
        text = child.text(strip=True)
        if text:
            return text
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


def _extract_media_urls_from_node(item: Any, html_description: str = "") -> list[str]:
    urls: list[str] = []
    for url in IMG_SRC_RE.findall(html_description or ""):
        if _looks_like_image_url(url) and url not in urls:
            urls.append(html.unescape(url))
    selectors = (
        "enclosure",
        "media\\:content",
        "media\\:thumbnail",
        "thumbnail",
        "content",
    )
    for selector in selectors:
        try:
            children = item.css(selector)
        except Exception:
            children = []
        for child in children:
            url = child.attributes.get("url") or child.attributes.get("href")
            media_type = child.attributes.get("type", "").lower()
            medium = child.attributes.get("medium", "").lower()
            tag = str(getattr(child, "tag", "") or "").lower()
            if not url:
                continue
            looks_image = (
                media_type.startswith("image/")
                or medium == "image"
                or _looks_like_image_url(url)
                or "thumbnail" in tag
                or ("content" in tag and "media" in tag)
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
