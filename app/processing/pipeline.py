from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.news import Article, MediaAsset
from app.processing.classifier import TopicClassifier, detect_language
from app.processing.cleaner import clean_text, extract_title
from app.processing.deduplicator import DeduplicationService
from app.processing.media_selector import MediaCandidate, MediaSelector
from app.processing.news_quality import reject_reason_for_text
from app.processing.summarizer import NewsSummarizer
from app.processing.translator import ArticleTranslator
from app.ranking.ranking_service import RankingService
from app.ranking.scoring import ImportanceScorer
from app.search.indexing import build_search_vector, extract_entities, extract_keywords
from app.utils.text_utils import stable_text_hash


class ProcessingPipeline:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.classifier = TopicClassifier()
        self.summarizer = NewsSummarizer(use_llm=False)
        self.importance = ImportanceScorer()
        self.media_selector = MediaSelector()
        self.translator = ArticleTranslator()
        self.ranking = RankingService()
        self.dedup = DeduplicationService(db)

    def process_article(self, article: Article, media_candidates: list[MediaCandidate] | None = None) -> Article:
        original_clean_text = clean_text(article.raw_text)
        reject_reason = reject_reason_for_text(
            original_clean_text,
            views=article.views_count,
            reactions=article.reactions_count,
        )
        if reject_reason:
            article.clean_text = original_clean_text
            article.title = extract_title(original_clean_text) if original_clean_text else article.title
            article.summary = ""
            article.reject_reason = reject_reason
            article.status = "rejected"
            self.db.flush()
            return article
        original_language = detect_language(original_clean_text)
        article.clean_text = original_clean_text
        article.title = extract_title(original_clean_text)
        article.summary = self.summarizer.summarize(original_clean_text)
        article.language = original_language
        article.topic = self.classifier.classify(original_clean_text)
        translated = (
            self.translator.translate_article(
                title=article.title,
                summary=article.summary,
                clean_text=original_clean_text,
                source_language=original_language,
            )
            if self.translator.settings.translation_on_ingest_enabled
            else None
        )
        if translated and translated.translated:
            article.title = translated.title[:500]
            article.summary = translated.summary
            article.clean_text = translated.clean_text
            article.language = "ru"
        search_text = " ".join(
            part
            for part in (article.title, article.summary, article.clean_text, article.topic)
            if part
        )
        article.search_vector = build_search_vector(article.title, article.summary, article.clean_text, article.topic)
        article.keywords = extract_keywords(search_text)
        article.entities = extract_entities(search_text)
        article.embedding = None
        article.text_hash = stable_text_hash(original_clean_text)
        source_trust = article.source.trust_score if article.source else 0
        article.importance_score = self.importance.score(
            article.clean_text,
            views=article.views_count,
            reactions=article.reactions_count,
            source_trust=source_trust,
        )
        article.relevance_score = article.importance_score
        self.dedup.create_or_attach_cluster(article)
        self._attach_media(article, media_candidates or [])
        duplicate_penalty = self._duplicate_penalty(article)
        self.ranking.update_article_score(article, duplicate_penalty=duplicate_penalty)
        article.status = "processed" if len(article.clean_text) >= 20 else "rejected"
        article.reject_reason = None if article.status == "processed" else "too_short"
        self.db.flush()
        return article

    def _attach_media(self, article: Article, candidates: list[MediaCandidate]) -> None:
        if not candidates:
            return
        selected, results = self.media_selector.select(candidates, article.clean_text)
        lead_result = selected[0] if selected else None

        for result in results:
            asset = MediaAsset(
                article_id=article.id,
                telegram_message_id=result.candidate.telegram_message_id,
                source_id=result.candidate.source_id,
                local_path=result.candidate.local_path,
                original_filename=result.candidate.original_filename,
                mime_type=result.candidate.mime_type,
                width=result.candidate.width,
                height=result.candidate.height,
                file_size=result.candidate.file_size,
                media_kind=result.candidate.media_kind,
                grouped_id=result.candidate.grouped_id,
                perceptual_hash=result.candidate.perceptual_hash,
                is_selected=result is lead_result,
                media_score=result.score,
                reject_reason=None if result.decision == "selected" else result.reason,
                selection_reason=result.reason if result.decision == "selected" else None,
                confidence=result.confidence,
            )
            self.db.add(asset)
            self.db.flush()
            if result is lead_result:
                article.selected_media_id = asset.id

    def _duplicate_penalty(self, article: Article) -> float:
        if article.dedup_cluster_id is None or article.dedup_cluster is None:
            return 0
        count = sum(1 for item in article.dedup_cluster.articles if item.id != article.id)
        return min(20, count * 7)
