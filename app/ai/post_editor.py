from __future__ import annotations

import json
import re
from dataclasses import dataclass

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.llm_client import LLMClient
from app.config import Settings, get_settings
from app.models.news import Article, ArticleEditCache
from app.processing.news_quality import cleanup_news_text
from app.utils.mojibake import looks_mojibake, repair_text
from app.utils.text_utils import normalize_for_hash, normalize_spaces


PROMPT_VERSION = "post-editor-v3"
DOMAIN_RE = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:ru|com|org|net|info|io|co|tv|news)\b", re.IGNORECASE)
JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass(slots=True)
class PostEdit:
    title: str
    summary: str
    bullet_points: list[str]
    provider: str
    cached: bool = False


class PostEditorService:
    def __init__(
        self,
        db: Session,
        settings: Settings | None = None,
        llm_client: LLMClient | None = None,
        enabled_override: bool | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.llm_client = llm_client or LLMClient(self.settings)
        self.enabled_override = enabled_override

    def is_enabled(self) -> bool:
        if self.enabled_override is not None:
            return self.enabled_override
        return self.settings.ai_post_editor_enabled

    def is_available(self) -> bool:
        return self.is_enabled() and self.llm_client.is_available()

    def has_cached(self, article: Article, summary_size: str) -> bool:
        return self.get_cached_edit(article, summary_size) is not None

    def get_cached_edit(self, article: Article, summary_size: str) -> PostEdit | None:
        provider = self.settings.ai_filter_provider.lower()
        model = self.settings.ai_filter_model
        source_hash = article.content_hash or article.text_hash or ""
        cached = self._get_cached(article.id, summary_size, provider, model, source_hash)
        if not cached:
            return None
        if _bad_cached_edit(cached.title, cached.summary, cached.bullets_json):
            return None
        return PostEdit(
            cached.title,
            cached.summary,
            _loads_bullets(cached.bullets_json),
            provider,
            cached=True,
        )

    def edit(
        self,
        article: Article,
        *,
        title: str,
        summary: str,
        bullet_points: list[str],
        summary_size: str,
    ) -> PostEdit | None:
        if not self.is_available():
            return None

        provider = self.settings.ai_filter_provider.lower()
        model = self.settings.ai_filter_model
        source_hash = article.content_hash or article.text_hash or ""
        cached = self.get_cached_edit(article, summary_size)
        if cached:
            return cached

        prompt = _build_prompt(
            article=article,
            title=title,
            summary=summary,
            bullet_points=bullet_points,
            summary_size=summary_size,
        )
        try:
            payload = _parse_model_json(self.llm_client.complete_sync(prompt))
            edited = _sanitize_payload(payload, fallback_title=title, fallback_summary=summary, fallback_bullets=bullet_points)
        except Exception:
            return None

        if not edited:
            return None
        edited.provider = provider
        self._store_cache(article.id, summary_size, provider, model, source_hash, edited)
        return edited

    def _get_cached(
        self,
        article_id: int,
        summary_size: str,
        provider: str,
        model: str,
        source_hash: str,
    ) -> ArticleEditCache | None:
        cached = self.db.scalar(
            select(ArticleEditCache).where(
                and_(
                    ArticleEditCache.article_id == article_id,
                    ArticleEditCache.summary_size == summary_size,
                    ArticleEditCache.provider == provider,
                    ArticleEditCache.model == model,
                    ArticleEditCache.prompt_version == PROMPT_VERSION,
                )
            )
        )
        if cached and cached.source_hash == source_hash:
            return cached
        return None

    def _store_cache(
        self,
        article_id: int,
        summary_size: str,
        provider: str,
        model: str,
        source_hash: str,
        edited: PostEdit,
    ) -> None:
        cached = self.db.scalar(
            select(ArticleEditCache).where(
                and_(
                    ArticleEditCache.article_id == article_id,
                    ArticleEditCache.summary_size == summary_size,
                    ArticleEditCache.provider == provider,
                    ArticleEditCache.model == model,
                    ArticleEditCache.prompt_version == PROMPT_VERSION,
                )
            )
        )
        if cached is None:
            cached = ArticleEditCache(
                article_id=article_id,
                summary_size=summary_size,
                provider=provider,
                model=model,
                prompt_version=PROMPT_VERSION,
            )
            self.db.add(cached)
        cached.source_hash = source_hash
        cached.title = edited.title
        cached.summary = edited.summary
        cached.bullets_json = json.dumps(edited.bullet_points, ensure_ascii=False)
        try:
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()


def _build_prompt(
    *,
    article: Article,
    title: str,
    summary: str,
    bullet_points: list[str],
    summary_size: str,
) -> str:
    limits = {
        "short": "summary up to 180 characters and 2 bullets",
        "medium": "summary up to 320 characters and 3-4 bullets",
        "detailed": "summary up to 560 characters and 4-6 bullets",
    }
    return (
        "You are a Russian news editor. Rewrite the post for a compact news feed.\n"
        "Keep only facts supported by the input. Do not invent details. Remove source names, domains, links, ads, watermarks, and repeated sentences.\n"
        "Choose the most important meaning from the whole source text, not just the first lines. Never write numbered lists like '1. ... 2. ...' inside title or summary.\n"
        "The summary must read in this meaning order: what happened, why it matters, what happens next. Do not write these section names or any headings. If the source has no next step, do not invent it.\n"
        f"Length: {limits.get(summary_size, limits['medium'])}.\n"
        "Return strict JSON only with keys: title, summary, bullet_points.\n\n"
        f"Original title: {title}\n"
        f"Current summary: {summary}\n"
        f"Current bullets: {json.dumps(bullet_points, ensure_ascii=False)}\n"
        f"Source text: {(article.clean_text or article.raw_text or '')[:2400]}"
    )


def _parse_model_json(text: str) -> dict:
    match = JSON_BLOCK_RE.search(text or "")
    if not match:
        raise ValueError("model did not return json")
    payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise ValueError("json payload is not an object")
    return payload


def _sanitize_payload(
    payload: dict,
    *,
    fallback_title: str,
    fallback_summary: str,
    fallback_bullets: list[str],
) -> PostEdit | None:
    title = _clean_one_line(str(payload.get("title") or fallback_title), max_chars=160)
    summary = _clean_paragraph(str(payload.get("summary") or fallback_summary), max_chars=760)
    raw_bullets = payload.get("bullet_points")
    bullets = raw_bullets if isinstance(raw_bullets, list) else fallback_bullets
    bullet_points = _clean_bullets([str(item) for item in bullets], summary)

    if not title or not summary:
        return None
    if not bullet_points:
        bullet_points = _clean_bullets(fallback_bullets, summary)
    if _bad_edit_text(title, summary, bullet_points):
        return None
    return PostEdit(title=title, summary=summary, bullet_points=bullet_points, provider="ai")


def _clean_one_line(text: str, *, max_chars: int) -> str:
    return _clip(_strip_role_labels(cleanup_news_text(repair_text(text)).replace("\n", " ")), max_chars=max_chars)


def _clean_paragraph(text: str, *, max_chars: int) -> str:
    return _clip(_strip_role_labels(_strip_numbered_dump(cleanup_news_text(repair_text(text)).replace("\n", " "))), max_chars=max_chars)


def _clean_bullets(points: list[str], summary: str) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    summary_norm = normalize_for_hash(summary)
    for point in points:
        cleaned = _clip(_strip_numbered_dump(cleanup_news_text(repair_text(point)).replace("\n", " ")), max_chars=240)
        cleaned = _strip_role_labels(cleaned)
        if len(cleaned) < 18:
            continue
        key = normalize_for_hash(cleaned)
        if not key or key in seen:
            continue
        if summary_norm and (key in summary_norm or summary_norm in key):
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= 6:
            break
    return result


def _clip(text: str, *, max_chars: int) -> str:
    text = normalize_spaces(DOMAIN_RE.sub("", text or "")).strip(" -,:;|")
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0].strip(" -,:;|")
    return f"{clipped}." if clipped and not clipped.endswith((".", "!", "?")) else clipped


def _strip_numbered_dump(text: str) -> str:
    text = re.sub(r"(?<!\d)\b\d{1,2}\.\s+", " ", text or "")
    text = re.sub(r"^(?:\d{1,2}[.)]\s*)+", "", text).lstrip(" .,:;-").strip()
    return normalize_spaces(text)


def _strip_role_labels(text: str) -> str:
    text = re.sub(
        r"\b(?:что\s+произошло|почему\s+это\s+важно|что\s+будет\s+дальше)\b\s*[:\-]?\s*",
        "",
        text or "",
        flags=re.IGNORECASE,
    )
    return normalize_spaces(text)


def _loads_bullets(value: str) -> list[str]:
    try:
        payload = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, list):
        return []
    return [str(item) for item in payload if str(item).strip()]


def _bad_cached_edit(title: str, summary: str, bullets_json: str) -> bool:
    joined = " ".join([title or "", summary or "", bullets_json or ""])
    if "\\u0" in joined or "\\u04" in joined or "�" in joined:
        return True
    return looks_mojibake(joined)


def _bad_edit_text(title: str, summary: str, bullet_points: list[str]) -> bool:
    joined = " ".join([title or "", summary or "", *bullet_points])
    if "\\u0" in joined or "\\u04" in joined or "�" in joined:
        return True
    return looks_mojibake(joined)
