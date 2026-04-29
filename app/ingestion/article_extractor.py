from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from app.utils.text_utils import normalize_spaces


TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript)[\s\S]*?</\1>", re.IGNORECASE)
PARA_RE = re.compile(r"<p\b[^>]*>([\s\S]*?)</p>", re.IGNORECASE)
TIME_RE = re.compile(r"<time\b[^>]*(?:datetime=[\"']([^\"']+)[\"'])?[^>]*>([\s\S]*?)</time>", re.IGNORECASE)
TITLE_RE = re.compile(r"<title\b[^>]*>([\s\S]*?)</title>", re.IGNORECASE)
META_RE = re.compile(r"<meta\b([^>]+)>", re.IGNORECASE)
LINK_RE = re.compile(r"<link\b([^>]+)>", re.IGNORECASE)
ATTR_RE = re.compile(r"([\w:-]+)\s*=\s*[\"']([^\"']*)[\"']", re.IGNORECASE)


@dataclass(slots=True)
class ExtractedArticle:
    title: str
    text: str
    canonical_url: str | None = None
    published_at: datetime | None = None
    author: str | None = None
    image_url: str | None = None


def extract_article(html_bytes: bytes | str, base_url: str | None = None) -> ExtractedArticle:
    html_text = html_bytes.decode("utf-8", errors="replace") if isinstance(html_bytes, bytes) else html_bytes
    return _extract_with_selectolax(html_text, base_url) or _extract_with_regex(html_text, base_url)


def _extract_with_selectolax(html_text: str, base_url: str | None) -> ExtractedArticle | None:
    try:
        from selectolax.parser import HTMLParser
    except Exception:
        return None

    tree = HTMLParser(html_text)
    for selector in "script,style,noscript,nav,footer,aside,form,.advertisement,.ads,.cookie,.related".split(","):
        for node in tree.css(selector):
            node.decompose()

    meta = _selectolax_meta(tree)
    canonical = meta.get("canonical")
    title = (
        meta.get("og:title")
        or _node_text(tree.css_first("h1"))
        or _node_text(tree.css_first("title"))
        or ""
    )
    candidates = tree.css("article p")
    if not candidates:
        candidates = tree.css("main p")
    if not candidates:
        candidates = tree.css("p")
    paragraphs = [_node_text(node) for node in candidates]
    text = "\n".join(line for line in paragraphs if _is_content_line(line))
    return ExtractedArticle(
        title=normalize_spaces(title),
        text=normalize_spaces(text.replace("\n", " ")),
        canonical_url=urljoin(base_url, canonical) if canonical and base_url else canonical,
        published_at=_parse_datetime(meta.get("article:published_time") or meta.get("date") or _time_from_tree(tree)),
        author=meta.get("author") or _node_text(tree.css_first("[rel=author]")),
        image_url=_absolute(meta.get("og:image"), base_url),
    )


def _extract_with_regex(html_text: str, base_url: str | None) -> ExtractedArticle:
    cleaned_html = SCRIPT_STYLE_RE.sub(" ", html_text)
    meta = _regex_meta(cleaned_html)
    title_match = TITLE_RE.search(cleaned_html)
    title = meta.get("og:title") or (_html_to_text(title_match.group(1)) if title_match else "")
    paragraphs = [_html_to_text(match.group(1)) for match in PARA_RE.finditer(cleaned_html)]
    text = " ".join(line for line in paragraphs if _is_content_line(line))
    canonical = meta.get("canonical")
    time_value = None
    time_match = TIME_RE.search(cleaned_html)
    if time_match:
        time_value = time_match.group(1) or _html_to_text(time_match.group(2))
    return ExtractedArticle(
        title=normalize_spaces(title),
        text=normalize_spaces(text or _html_to_text(cleaned_html)),
        canonical_url=urljoin(base_url, canonical) if canonical and base_url else canonical,
        published_at=_parse_datetime(meta.get("article:published_time") or meta.get("date") or time_value),
        author=meta.get("author"),
        image_url=_absolute(meta.get("og:image"), base_url),
    )


def extract_article_links(html_bytes: bytes | str, base_url: str) -> list[str]:
    html_text = html_bytes.decode("utf-8", errors="replace") if isinstance(html_bytes, bytes) else html_bytes
    links: list[str] = []
    try:
        from selectolax.parser import HTMLParser

        tree = HTMLParser(html_text)
        candidates = tree.css("article a[href], main a[href], a[href]")
        for node in candidates:
            href = node.attributes.get("href")
            if href:
                url = urljoin(base_url, href)
                if _looks_like_article_url(url) and url not in links:
                    links.append(url)
        return links[:80]
    except Exception:
        for href in re.findall(r"<a\b[^>]+href=[\"']([^\"']+)[\"']", html_text, re.IGNORECASE):
            url = urljoin(base_url, href)
            if _looks_like_article_url(url) and url not in links:
                links.append(url)
        return links[:80]


def _selectolax_meta(tree) -> dict[str, str]:
    result: dict[str, str] = {}
    for node in tree.css("meta"):
        attrs = node.attributes
        key = attrs.get("property") or attrs.get("name")
        value = attrs.get("content")
        if key and value:
            result[key.lower()] = value
    for node in tree.css("link[rel=canonical]"):
        href = node.attributes.get("href")
        if href:
            result["canonical"] = href
    return result


def _regex_meta(html_text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for match in META_RE.finditer(html_text):
        attrs = dict((key.lower(), value) for key, value in ATTR_RE.findall(match.group(1)))
        key = attrs.get("property") or attrs.get("name")
        value = attrs.get("content")
        if key and value:
            result[key.lower()] = html.unescape(value)
    for match in LINK_RE.finditer(html_text):
        attrs = dict((key.lower(), value) for key, value in ATTR_RE.findall(match.group(1)))
        if attrs.get("rel", "").lower() == "canonical" and attrs.get("href"):
            result["canonical"] = html.unescape(attrs["href"])
    return result


def _node_text(node) -> str:
    if node is None:
        return ""
    try:
        return normalize_spaces(node.text(separator=" ", strip=True))
    except TypeError:
        return normalize_spaces(node.text(strip=True))


def _time_from_tree(tree) -> str | None:
    node = tree.css_first("time")
    if not node:
        return None
    return node.attributes.get("datetime") or _node_text(node)


def _html_to_text(value: str) -> str:
    return normalize_spaces(html.unescape(TAG_RE.sub(" ", value or "")))


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    value = normalize_spaces(value)
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _absolute(url: str | None, base_url: str | None) -> str | None:
    if not url:
        return None
    return urljoin(base_url, url) if base_url else url


def _is_content_line(line: str) -> bool:
    if len(line) < 40:
        return False
    lowered = line.lower()
    noise = ("cookie", "advertisement", "subscribe", "read also", "читайте также", "реклама")
    return not any(marker in lowered for marker in noise)


def _looks_like_article_url(url: str) -> bool:
    lowered = url.lower()
    if any(marker in lowered for marker in ("#", "mailto:", "javascript:", "/tag/", "/tags/", "/author/", "/authors/")):
        return False
    article_markers = ("/news/", "/article/", "/articles/", "/story/", "/stories/", "/202", ".html")
    return any(marker in lowered for marker in article_markers)
