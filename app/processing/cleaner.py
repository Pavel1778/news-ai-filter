from __future__ import annotations

import html
import re

from app.utils.text_utils import collapse_repeated_emoji, normalize_spaces, strip_urls
from app.processing.clickbait import clean_clickbait_title
from app.processing.news_quality import cleanup_news_text
from app.utils.mojibake import repair_text


HTML_BREAK_RE = re.compile(r"</?(?:p|br|div|li|h\d)[^>]*>", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
SOURCE_DOMAIN_RE = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:ru|com|org|net|info|io|co|tv|news)\b", re.IGNORECASE)
SOURCE_PREFIX_RE = re.compile(
    r"^\s*(?:[a-z0-9-]+\.)+(?:ru|com|org|net|info|io|co|tv|news)\s*[-:|,.\s]+",
    re.IGNORECASE,
)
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
    text = _strip_source_domains(text)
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
    title = _strip_source_domains(title)
    title = re.sub(r"[!?]{2,}", "", title)
    title = normalize_spaces(title.strip(" -–—:;,."))
    words = title.split()
    if len(words) > 18:
        words = words[:18]
    dangling = {
        "\u0432",
        "\u0432\u043e",
        "\u043d\u0430",
        "\u043f\u043e",
        "\u043e",
        "\u043e\u0431",
        "\u0434\u043b\u044f",
        "\u0441",
        "\u0441\u043e",
        "\u0438",
        "\u0438\u043b\u0438",
        "\u043a",
        "\u043e\u0442",
        "\u0434\u043e",
        "\u0438\u0437",
        "\u0437\u0430",
        "\u043f\u0440\u0438",
        "\u0447\u0435\u0440\u0435\u0437",
    }
    while len(words) > 4 and words[-1].strip(" ,;:-").lower() in dangling:
        words.pop()
    title = " ".join(words)
    return title[:180]


def _is_noise_line(line: str) -> bool:
    stripped = line.strip(" -–—:;,.|")
    if SOURCE_DOMAIN_RE.fullmatch(stripped):
        return True
    return any(pattern.match(line) for pattern in DROP_LINE_PATTERNS)


def _strip_source_domains(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines() or [text]:
        cleaned = SOURCE_PREFIX_RE.sub("", line)
        cleaned = SOURCE_DOMAIN_RE.sub("", cleaned)
        lines.append(cleaned)
    return "\n".join(lines)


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
