from __future__ import annotations

import re
from pathlib import Path

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.models.news import Article, MediaAsset
from app.processing.clickbait import clickbait_score, is_clickbait
from app.processing.cleaner import neutralize_title
from app.processing.fact_checker import basic_fact_check
from app.processing.news_quality import cleanup_news_text
from app.processing.summarizer import NewsSummarizer
from app.processing.thesizer import make_theses
from app.processing.translator import ArticleTranslator
from app.utils.mojibake import repair_text
from app.utils.text_utils import normalize_for_hash, normalize_spaces


DbSession = Session


def db_session(db: Session = Depends(get_db)) -> Session:
    return db


def media_public_url(asset: MediaAsset | None) -> str | None:
    if not asset or not asset.local_path:
        return None
    if asset.local_path.startswith(("http://", "https://")):
        return asset.local_path
    path = Path(asset.local_path)
    try:
        relative = path.resolve().relative_to(get_settings().media_storage_path.resolve())
        return f"/media/{relative.as_posix()}"
    except ValueError:
        return None


def serialize_media(asset: MediaAsset) -> dict:
    return {
        "id": asset.id,
        "article_id": asset.article_id,
        "telegram_message_id": asset.telegram_message_id,
        "source_id": asset.source_id,
        "local_path": asset.local_path,
        "original_filename": asset.original_filename,
        "mime_type": asset.mime_type,
        "width": asset.width,
        "height": asset.height,
        "file_size": asset.file_size,
        "media_kind": asset.media_kind,
        "grouped_id": asset.grouped_id,
        "perceptual_hash": asset.perceptual_hash,
        "is_selected": asset.is_selected,
        "media_score": asset.media_score,
        "reject_reason": asset.reject_reason,
        "selection_reason": asset.selection_reason,
        "confidence": asset.confidence,
        "created_at": asset.created_at,
        "public_url": media_public_url(asset),
    }


def selected_media(article: Article) -> MediaAsset | None:
    if article.selected_media_id is None:
        for asset in article.media_assets:
            if asset.is_selected:
                return asset
        return None
    for asset in article.media_assets:
        if asset.id == article.selected_media_id:
            return asset
    return None


def article_image_url(article: Article, related: list[Article] | None = None) -> str | None:
    override = getattr(article, "_display_image_url_override", None)
    if override:
        return override
    if getattr(article, "_suppress_display_image", False):
        return None
    direct = direct_article_image_url(article)
    if direct:
        return direct
    borrowed = getattr(article, "_fallback_image_url", None)
    if borrowed and not _looks_like_sticker_url(borrowed):
        return borrowed
    for item in related or []:
        if item.id == article.id:
            continue
        direct = direct_article_image_url(item)
        if direct:
            return direct
    return None


def direct_article_image_url(article: Article) -> str | None:
    media = selected_media(article)
    if media and _looks_like_sticker_media(media):
        media = None
    media_url = media_public_url(media)
    if media_url and str(media.mime_type or "").startswith("image/"):
        return media_url
    if article.image_url and not _looks_like_sticker_url(article.image_url):
        return article.image_url
    return None


def serialize_article(
    article: Article,
    cluster_articles: list[Article] | None = None,
    ai_filter_reason: str | None = None,
    summary_size: str = "medium",
    personalization_reason: str | None = None,
    ai_edit: bool = False,
    db: Session | None = None,
) -> dict:
    settings = get_settings()
    media = selected_media(article)
    if media and _looks_like_sticker_media(media):
        media = None
    related = cluster_articles or _related_articles(article)
    display_image_url = article_image_url(article, related)
    display_fallback_image_url = None
    fact_check = basic_fact_check(article, related).as_dict()
    bullet_limit = {"short": 2, "medium": 4, "detailed": 6}.get(summary_size, 4)
    summary_limit = {"short": 420, "medium": 820, "detailed": 1400}.get(summary_size, 820)
    display_raw_text = _strip_visual_noise(cleanup_news_text(repair_text(article.raw_text)))
    display_clean_text = _strip_visual_noise(cleanup_news_text(repair_text(article.clean_text)))
    raw_display_title = _strip_visual_noise(repair_text(article.title))
    display_title = _trim_dangling_title_tail(raw_display_title)
    display_summary = _clean_display_summary(_strip_visual_noise(cleanup_news_text(repair_text(article.summary))))
    rebuilt_display_summary = NewsSummarizer().summarize_many(
        [_body_without_repeated_title(display_title, display_clean_text)],
        mode=summary_size,
    )
    if rebuilt_display_summary:
        display_summary = _clean_display_summary(rebuilt_display_summary)
    if _should_rebuild_summary(display_title, display_summary):
        display_summary = NewsSummarizer().summarize_many(
            [_body_without_repeated_title(display_title, display_clean_text)],
            mode=summary_size,
        )
    if not display_summary:
        display_summary = NewsSummarizer().summarize_many([display_clean_text], mode=summary_size)
    display_language = article.language
    if settings.translation_on_read_enabled and article.language != "ru":
        translated = ArticleTranslator().translate_article(
            title=article.title,
            summary=article.summary or display_summary,
            clean_text=article.clean_text,
            source_language=article.language,
        )
        if translated.translated:
            display_title = translated.title
            display_summary = translated.summary
            display_clean_text = translated.clean_text
            display_raw_text = translated.clean_text
            display_language = "ru"
    display_summary = _clean_display_summary(_remove_repeated_title(display_title, display_summary))
    display_title, display_summary = _repair_dangling_title_boundary(raw_display_title, display_title, display_summary)
    display_summary = _fit_display_text(display_summary, summary_limit)
    bullet_points = make_theses(
        display_clean_text,
        limit=bullet_limit,
        exclude_text=f"{display_title} {display_summary}",
    )
    bullet_points = _filter_redundant_bullets(bullet_points, display_title, display_summary)
    ai_editor = None
    if db is not None:
        from app.ai.post_editor import PostEditorService

        post_editor = PostEditorService(db)
        edited = post_editor.get_cached_edit(article, summary_size)
        if edited is None and ai_edit:
            edited = post_editor.edit(
                article,
                title=display_title,
                summary=display_summary,
                bullet_points=bullet_points,
                summary_size=summary_size,
            )
        if edited:
            display_title = _strip_visual_noise(edited.title)
            display_summary = _clean_display_summary(_strip_visual_noise(edited.summary))
            bullet_points = [
                point
                for point in (_clean_display_summary(_strip_visual_noise(point)) for point in edited.bullet_points)
                if point
            ]
            ai_editor = {"provider": edited.provider, "cached": edited.cached}
    if _should_rebuild_summary(display_title, display_summary):
        display_summary = NewsSummarizer().summarize_many(
            [_body_without_repeated_title(display_title, display_clean_text)],
            mode=summary_size,
        )
        display_summary = _fit_display_text(_clean_display_summary(display_summary), summary_limit)
        bullet_points = make_theses(
            display_clean_text,
            limit=bullet_limit,
            exclude_text=f"{display_title} {display_summary}",
        )
        bullet_points = _filter_redundant_bullets(bullet_points, display_title, display_summary)
    clickbait = clickbait_score(article.title, article.clean_text)
    why_in_feed = "; ".join(
        reason
        for reason in (personalization_reason, article.why_in_feed)
        if reason
    )
    return {
        "id": article.id,
        "source_id": article.source_id,
        "telegram_message_id": article.telegram_message_id,
        "telegram_channel_id": article.telegram_channel_id,
        "title": neutralize_title(_strip_visual_noise(display_title)),
        "raw_text": display_raw_text,
        "clean_text": display_clean_text,
        "summary": _strip_visual_noise(display_summary),
        "image_url": display_image_url,
        "fallback_image_url": display_fallback_image_url,
        "language": display_language,
        "topic": article.topic,
        "published_at": article.published_at,
        "views_count": article.views_count,
        "reactions_count": article.reactions_count,
        "forwards_count": article.forwards_count,
        "source_url": article.source_url,
        "status": article.status,
        "importance_score": article.importance_score,
        "relevance_score": getattr(article, "_search_relevance_score", article.relevance_score),
        "final_score": article.final_score,
        "dedup_cluster_id": article.dedup_cluster_id,
        "selected_media_id": article.selected_media_id,
        "why_in_feed": why_in_feed,
        "bullet_points": [_strip_visual_noise(point) for point in bullet_points if _strip_visual_noise(point)],
        "fact_check": fact_check,
        "clickbait_score": clickbait,
        "is_clickbait": is_clickbait(article.title, article.clean_text),
        "cluster_size": len(related),
        "cluster_sources": fact_check["sources"],
        "related_urls": fact_check["related_urls"],
        "ai_filter_reason": ai_filter_reason,
        "ai_editor": ai_editor,
        "matched_reason": getattr(article, "_matched_reason", None),
        "selected_media": serialize_media(media) if media else None,
        "source": article.source,
    }


def _related_articles(article: Article) -> list[Article]:
    if article.dedup_cluster and article.dedup_cluster.articles:
        related = [item for item in article.dedup_cluster.articles if item.status == "processed"]
        if related:
            return related
    return [article]


def _image_context(article: Article) -> str:
    return " ".join(
        part
        for part in (
            article.title,
            article.summary,
            (article.clean_text or "")[:800],
            article.topic,
        )
        if part
    )


def _looks_like_sticker_media(asset: MediaAsset) -> bool:
    value = " ".join(
        part
        for part in (asset.media_kind, asset.original_filename, asset.local_path, asset.mime_type)
        if part
    ).lower()
    return any(marker in value for marker in ("sticker", "emoji", ".tgs", ".webm", ".gif"))


def _looks_like_sticker_url(url: str) -> bool:
    lowered = url.lower().split("?", 1)[0]
    return any(marker in lowered for marker in ("/sticker", "sticker", "emoji", ".tgs", ".webm", ".gif"))


def _strip_visual_noise(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(
        "["
        "\U0001f300-\U0001f5ff"
        "\U0001f600-\U0001f64f"
        "\U0001f680-\U0001f6ff"
        "\U0001f700-\U0001f77f"
        "\U0001f780-\U0001f7ff"
        "\U0001f800-\U0001f8ff"
        "\U0001f900-\U0001f9ff"
        "\U0001fa00-\U0001faff"
        "\u2600-\u27bf"
        "]+",
        "",
        text,
    )
    return normalize_spaces(text)


def _fit_display_text(text: str, max_chars: int) -> str:
    text = _clean_display_summary(text)
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars].rsplit(" ", 1)[0].strip(" ,;:-")
    clipped = _drop_incomplete_tail(clipped)
    if not clipped:
        clipped = text[:max_chars].strip()
    if clipped.endswith((".", "!", "?")):
        return clipped
    return f"{clipped}."


def _clean_display_summary(text: str) -> str:
    text = normalize_spaces(text)
    text = re.sub(r"^(?:\u043d\u043e\u0432\u043e\u0441\u0442\u0438|news)\s*:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:\u0447\u0442\u043e\s+\u043f\u0440\u043e\u0438\u0437\u043e\u0448\u043b\u043e|\u043f\u043e\u0447\u0435\u043c\u0443\s+\u044d\u0442\u043e\s+\u0432\u0430\u0436\u043d\u043e|\u0447\u0442\u043e\s+\u0431\u0443\u0434\u0435\u0442\s+\u0434\u0430\u043b\u044c\u0448\u0435)\b\s*[:\-]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"(?<!\d)\b\d{1,2}\.\s+", " ", text)
    text = re.sub(r"^(?:\d{1,2}[.)]\s*)+", "", text).strip()
    if text.startswith("- "):
        text = text[2:].strip()
    text = re.sub(r"\s[-\u2013\u2014]\s+", ". ", text)
    text = re.sub(r"\s+\.", ". ", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = normalize_spaces(text).strip(" .,:;-")
    return f"{text}." if text and not text.endswith((".", "!", "?")) else text


def _drop_incomplete_tail(text: str) -> str:
    tail_match = re.search(r"[.!?]\s+([^.!?]+)$", text)
    if not tail_match:
        return text
    tail = tail_match.group(1).strip()
    if len(tail.split()) <= 4:
        return text[: tail_match.start() + 1].strip()
    return text


def _remove_repeated_title(title: str, summary: str) -> str:
    title = normalize_spaces(title)
    summary = normalize_spaces(summary)
    if not title or not summary:
        return summary
    if summary == title:
        return summary
    if summary.startswith(title):
        trimmed = summary[len(title) :].strip(" .,:;-")
        return trimmed or summary
    return summary


def _should_rebuild_summary(title: str, summary: str) -> bool:
    summary = normalize_spaces(summary)
    if not summary:
        return True
    if _looks_like_numbered_dump(summary):
        return True
    if title and summary.startswith(normalize_spaces(title)):
        return True
    words = summary.split()
    return len(words) < 7 or summary.endswith((" на фоне.", " с учетом.", " в рамках."))


def _looks_like_numbered_dump(text: str) -> bool:
    return len(re.findall(r"(?<!\d)\b\d{1,2}\.\s+", text or "")) >= 2


def _body_without_repeated_title(title: str, text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > 1 and normalize_for_hash(lines[0]) == normalize_for_hash(title):
        return " ".join(lines[1:])
    return text


def _filter_redundant_bullets(points: list[str], title: str, summary: str) -> list[str]:
    title_norm = normalize_for_hash(title)
    summary_norm = normalize_for_hash(summary)
    summary_words = {word for word in summary_norm.split() if len(word) >= 4}
    result: list[str] = []
    for point in points:
        point_norm = normalize_for_hash(point)
        if not point_norm:
            continue
        if title_norm and (point_norm.startswith(title_norm) or title_norm.startswith(point_norm)):
            continue
        if summary_norm and (point_norm.startswith(summary_norm) or summary_norm.startswith(point_norm)):
            continue
        point_words = {word for word in point_norm.split() if len(word) >= 4}
        if point_words and summary_words and len(point_words & summary_words) / len(point_words) >= 0.68:
            continue
        result.append(point)
    return result


def _trim_dangling_title_tail(title: str) -> str:
    title = normalize_spaces(title)
    words = title.split()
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
    return " ".join(words)


def _repair_dangling_title_boundary(raw_title: str, title: str, summary: str) -> tuple[str, str]:
    raw_words = normalize_spaces(raw_title).split()
    if not raw_words or normalize_spaces(raw_title) == title:
        return title, summary
    dangling = raw_words[-1].strip(" ,;:-").lower()
    if not dangling or not summary.lower().startswith(f"{dangling} "):
        return title, summary
    first_sentence, sep, rest = summary.partition(".")
    words = first_sentence.split()
    if not 2 <= len(words) <= 6:
        return title, summary
    repaired_title = normalize_spaces(f"{title} {first_sentence}")
    repaired_summary = normalize_spaces(rest) if sep else ""
    return repaired_title, repaired_summary or summary
