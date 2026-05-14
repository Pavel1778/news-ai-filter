from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.ingestion.dto import ParsedArticle
from app.models.news import Article
from app.processing.classifier import TopicClassifier, detect_language
from app.processing.cleaner import clean_text, extract_title
from app.processing.news_quality import reject_reason_for_text
from app.processing.summarizer import NewsSummarizer
from app.processing.translator import ArticleTranslator
from app.ranking.ranking_service import RankingService
from app.ranking.scoring import ImportanceScorer
from app.search.indexing import build_search_vector, extract_entities, extract_keywords
from app.utils.text_utils import normalize_for_hash, stable_text_hash
from app.utils.mojibake import repair_text


class ArticleStore:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.classifier = TopicClassifier()
        # Ingestion must stay fast and deterministic. AI editing/summarization is
        # warmed by the background editor, not by the parser request itself.
        self.summarizer = NewsSummarizer(use_llm=False)
        self.translator = ArticleTranslator()
        self.importance = ImportanceScorer()
        self.ranking = RankingService()

    def save(self, parsed: ParsedArticle) -> tuple[Article | None, str]:
        if not parsed.title.strip() and not parsed.raw_text.strip() and not parsed.clean_text.strip():
            return None, "rejected_empty"

        clean = clean_text(parsed.clean_text or parsed.raw_text)
        title = repair_text(parsed.title).strip() or extract_title(clean)
        reject_reason = reject_reason_for_text(clean, views=parsed.views_count, reactions=parsed.reactions_count)
        content_hash = _content_hash(clean or parsed.raw_text or title)
        if self._duplicate(parsed, content_hash):
            return None, "duplicate"

        published_at = parsed.published_at or datetime.now(tz=UTC)
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=UTC)
        published_at = published_at.astimezone(UTC)
        detected_language = detect_language(f"{title}\n{clean}")
        language = "ru" if detected_language == "ru" else (parsed.language or detected_language)
        summary = parsed.summary or self.summarizer.summarize(clean)
        translated = (
            self.translator.translate_article(
                title=title,
                summary=summary,
                clean_text=clean,
                source_language=language,
            )
            if self.translator.settings.translation_on_ingest_enabled
            else None
        )
        if translated and translated.translated:
            title = translated.title
            summary = translated.summary
            clean = clean_text(translated.clean_text)
            language = "ru"
        topic = parsed.topic or self.classifier.classify(clean)
        search_source = " ".join(part for part in (parsed.author, topic) if part)
        search_text = " ".join(part for part in (title, summary, clean, search_source) if part)

        article = Article(
            source_id=parsed.source_id,
            external_id=parsed.external_id,
            telegram_message_id=parsed.telegram_message_id,
            telegram_channel_id=parsed.telegram_channel_id,
            title=title[:500],
            raw_text=parsed.raw_text or clean,
            clean_text=clean,
            summary=summary,
            search_vector=build_search_vector(title, summary, clean, topic, parsed.author),
            keywords=extract_keywords(search_text),
            entities=extract_entities(search_text),
            embedding=None,
            image_url=parsed.image_url,
            raw_payload=json.dumps(parsed.raw_payload or {}, ensure_ascii=False),
            language=language,
            topic=topic,
            published_at=published_at,
            published_at_is_estimated=parsed.published_at_is_estimated,
            author=parsed.author,
            views_count=parsed.views_count,
            reactions_count=parsed.reactions_count,
            forwards_count=parsed.forwards_count,
            source_url=parsed.url,
            url=parsed.url,
            canonical_url=parsed.canonical_url,
            status="processed" if len(clean) >= 20 and reject_reason is None else "rejected",
            reject_reason=reject_reason or (None if len(clean) >= 20 else "too_short"),
            content_hash=content_hash,
            text_hash=stable_text_hash(clean),
        )
        source_trust = article.source.trust_score if article.source else 0
        article.importance_score = self.importance.score(
            article.clean_text,
            views=article.views_count,
            reactions=article.reactions_count,
            source_trust=source_trust,
        )
        article.relevance_score = article.importance_score
        self.ranking.update_article_score(article, duplicate_penalty=0)
        self.db.add(article)
        self.db.flush()
        return article, "created" if article.status == "processed" else "rejected"

    def _duplicate(self, parsed: ParsedArticle, content_hash: str) -> bool:
        clauses = []
        for column, value in (
            (Article.url, parsed.url),
            (Article.source_url, parsed.url),
            (Article.canonical_url, parsed.canonical_url),
            (Article.content_hash, content_hash),
        ):
            if value:
                clauses.append(column == value)
        if parsed.external_id:
            clauses.append((Article.source_id == parsed.source_id) & (Article.external_id == parsed.external_id))
        if parsed.telegram_channel_id is not None and parsed.telegram_message_id is not None:
            clauses.append(
                (Article.telegram_channel_id == parsed.telegram_channel_id)
                & (Article.telegram_message_id == parsed.telegram_message_id)
            )
        if not clauses:
            return False
        return self.db.scalar(select(Article.id).where(or_(*clauses)).limit(1)) is not None


def _content_hash(text: str) -> str:
    return sha256(normalize_for_hash(text).encode("utf-8")).hexdigest()
