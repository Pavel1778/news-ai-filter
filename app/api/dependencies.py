from __future__ import annotations

from pathlib import Path

from fastapi import Depends
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.models.news import Article, MediaAsset
from app.processing.clickbait import clickbait_score, is_clickbait
from app.processing.cleaner import neutralize_title
from app.processing.fact_checker import basic_fact_check
from app.processing.summarizer import NewsSummarizer
from app.processing.thesizer import make_theses
from app.processing.translator import ArticleTranslator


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
        return None
    for asset in article.media_assets:
        if asset.id == article.selected_media_id:
            return asset
    return None


def serialize_article(
    article: Article,
    cluster_articles: list[Article] | None = None,
    ai_filter_reason: str | None = None,
    summary_size: str = "medium",
    personalization_reason: str | None = None,
) -> dict:
    settings = get_settings()
    media = selected_media(article)
    related = cluster_articles or _related_articles(article)
    fact_check = basic_fact_check(article, related).as_dict()
    bullet_limit = {"short": 2, "medium": 4, "detailed": 6}.get(summary_size, 4)
    display_summary = article.summary or NewsSummarizer().summarize_many([article.clean_text], mode=summary_size)
    display_title = article.title
    display_clean_text = article.clean_text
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
            display_language = "ru"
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
        "title": neutralize_title(display_title),
        "raw_text": article.raw_text,
        "clean_text": display_clean_text,
        "summary": display_summary,
        "language": display_language,
        "topic": article.topic,
        "published_at": article.published_at,
        "views_count": article.views_count,
        "reactions_count": article.reactions_count,
        "forwards_count": article.forwards_count,
        "source_url": article.source_url,
        "status": article.status,
        "importance_score": article.importance_score,
        "relevance_score": article.relevance_score,
        "final_score": article.final_score,
        "dedup_cluster_id": article.dedup_cluster_id,
        "selected_media_id": article.selected_media_id,
        "why_in_feed": why_in_feed,
        "bullet_points": make_theses(display_clean_text, limit=bullet_limit),
        "fact_check": fact_check,
        "clickbait_score": clickbait,
        "is_clickbait": is_clickbait(article.title, article.clean_text),
        "cluster_size": len(related),
        "cluster_sources": fact_check["sources"],
        "related_urls": fact_check["related_urls"],
        "ai_filter_reason": ai_filter_reason,
        "selected_media": serialize_media(media) if media else None,
        "source": article.source,
    }


def _related_articles(article: Article) -> list[Article]:
    if article.dedup_cluster and article.dedup_cluster.articles:
        related = [item for item in article.dedup_cluster.articles if item.status == "processed"]
        if related:
            return related
    return [article]
