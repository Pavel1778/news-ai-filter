from __future__ import annotations

from app.models.news import Article
from app.ranking.scoring import final_score


class RankingService:
    def update_article_score(self, article: Article, duplicate_penalty: float = 0) -> None:
        article.final_score = final_score(
            importance_score=article.importance_score,
            source_trust_score=article.source.trust_score if article.source else 0,
            published_at=article.published_at,
            views=article.views_count,
            reactions=article.reactions_count,
            forwards=article.forwards_count,
            duplicate_penalty=duplicate_penalty,
        )
        reasons = []
        if article.importance_score >= 55:
            reasons.append("высокая важность")
        if article.source and article.source.trust_score >= 12:
            reasons.append("надежный источник")
        if article.views_count or article.reactions_count:
            reasons.append("есть вовлечение аудитории")
        if not reasons:
            reasons.append("подходит под фильтры ленты")
        article.why_in_feed = "; ".join(reasons[:2])

