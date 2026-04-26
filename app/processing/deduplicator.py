from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.news import Article, DedupCluster
from app.processing.similarity import DEDUP_SIMILARITY_THRESHOLD, news_similarity
from app.utils.text_utils import stable_text_hash


class DeduplicationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create_or_attach_cluster(self, article: Article) -> DedupCluster:
        text_hash = stable_text_hash(f"{article.title}\n{article.clean_text}")
        article.text_hash = text_hash

        exact = self.db.scalar(select(DedupCluster).where(DedupCluster.text_hash == text_hash))
        if exact:
            article.dedup_cluster_id = exact.id
            return exact

        similar = self.find_similar_articles(article.title, article.clean_text)
        if similar:
            article.dedup_cluster_id = similar.dedup_cluster_id
            if similar.dedup_cluster:
                return similar.dedup_cluster

        cluster = DedupCluster(canonical_title=article.title, text_hash=text_hash)
        self.db.add(cluster)
        self.db.flush()
        article.dedup_cluster_id = cluster.id
        return cluster

    def find_similar_articles(self, title: str, clean_text: str) -> Article | None:
        candidates = self.db.scalars(
            select(Article)
            .where(Article.status == "processed")
            .where(Article.dedup_cluster_id.is_not(None))
            .order_by(Article.published_at.desc())
            .limit(80)
        ).all()
        for candidate in candidates:
            score = news_similarity(title, clean_text, candidate.title, candidate.clean_text)
            if score >= DEDUP_SIMILARITY_THRESHOLD:
                return candidate
        return None
