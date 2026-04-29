from __future__ import annotations

import html
import re

from app.utils.text_utils import collapse_repeated_emoji, normalize_spaces, strip_urls
from app.processing.clickbait import clean_clickbait_title
from app.processing.news_quality import cleanup_news_text
from app.utils.mojibake import repair_text


HTML_BREAK_RE = re.compile(r"</?(?:p|br|div|li|h\d)[^>]*>", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
AD_TAIL_PATTERNS = [
    re.compile(r"подписывайтесь.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"реклама[:\s].*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"наш канал.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+канал\s+рбк\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+приложение\s+рбк\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+рбк\s+в\s+[«\"]?(?:максе|max)\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+(?:скачайте приложение|читать в max|читать в максе)\b.*$", re.IGNORECASE | re.DOTALL),
]
DROP_LINE_PATTERNS = [
    re.compile(r"^(реклама|advertisement)$", re.IGNORECASE),
    re.compile(r"^(читайте также|read also|related stories)[:\s].*", re.IGNORECASE),
    re.compile(r"^(подписывайтесь|subscribe|follow us)\b.*", re.IGNORECASE),
    re.compile(r"^(фото|video|видео)[:\s].{0,80}$", re.IGNORECASE),
    re.compile(r"^(канал\s+рбк|приложение\s+рбк|рбк\s+в\s+(?:максе|max))\b.*", re.IGNORECASE),
    re.compile(r".*\b(?:в инфографике|инфографика)\b.*", re.IGNORECASE),
]


def clean_text(raw_text: str) -> str:
    text = repair_text(html.unescape(raw_text or ""))
    text = HTML_BREAK_RE.sub("\n", text)
    text = HTML_TAG_RE.sub(" ", text)
    text = collapse_repeated_emoji(text)
    text = strip_urls(text)
    for pattern in AD_TAIL_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"[▪•·]\s*", "\n", text)
    lines = [normalize_spaces(line) for line in text.splitlines()]
    lines = [line for line in lines if line and not _is_noise_line(line)]
    lines = _dedupe_adjacent_lines(lines)
    return cleanup_news_text("\n".join(lines))


def extract_title(cleaned_text: str) -> str:
    for line in cleaned_text.splitlines():
        line = normalize_spaces(line)
        if len(line) >= 8:
            return neutralize_title(line)
    return neutralize_title(normalize_spaces(cleaned_text)) or "Новость без заголовка"


def neutralize_title(value: str) -> str:
    title = clean_clickbait_title(value)
    title = re.sub(r"[!?]{2,}", "", title)
    title = normalize_spaces(title.strip(" -–—:;,."))
    words = title.split()
    if len(words) > 12:
        title = " ".join(words[:12])
    return title[:180]


def _is_noise_line(line: str) -> bool:
    return any(pattern.match(line) for pattern in DROP_LINE_PATTERNS)


def _dedupe_adjacent_lines(lines: list[str]) -> list[str]:
    result: list[str] = []
    previous = ""
    for line in lines:
        normalized = line.lower()
        if normalized == previous:
            continue
        result.append(line)
        previous = normalized
    return result
