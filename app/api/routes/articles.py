from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import db_session, serialize_article
from app.ai.news_filter import NewsFilterService
from app.models.news import Article, DedupCluster
from app.models.source import Source
from app.personalization.presets import get_preset, infer_preset_from_instruction
from app.personalization.user_profile_service import UserProfileService
from app.processing.clickbait import is_clickbait
from app.processing.similarity import CLUSTER_SIMILARITY_THRESHOLD, cosine_similarity, news_similarity
from app.ingestion.periods import resolve_parse_period
from app.search.hybrid import candidate_terms, parse_hybrid_query, rank_articles
from app.search.query_intent import QueryIntent, parse_query_intent
from app.schemas.article import ArticleListResponse, ArticleRead
from app.utils.text_utils import normalize_for_hash
from app.utils.time_utils import period_start


router = APIRouter(prefix="/articles", tags=["articles"])
ARTICLE_PERIOD_PATTERN = "^(today|yesterday|day_before_yesterday|last_24h|last_7d|24h|7d|all)$"

TOKEN_ALIASES = {
    "киберспорт": {
        "киберспорт",
        "киберспортив",
        "esports",
        "cybersport",
        "dota",
        "cs2",
        "counter strike",
        "counterstrike",
        "valorant",
    },
}


@router.get("/search", response_model=ArticleListResponse)
def search_articles(
    q: str | None = Query(default=None, max_length=300),
    period: str = Query(default="last_24h", pattern=ARTICLE_PERIOD_PATTERN),
    topic: str | None = None,
    source_id: int | None = None,
    language: str | None = None,
    only_important: bool = False,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    search_query = parse_hybrid_query(q)
    filters = [Article.status == "processed"]
    if topic:
        filters.append(Article.topic == topic)
    if source_id:
        filters.append(Article.source_id == source_id)
    if language:
        filters.append(Article.language == language)
    if only_important:
        filters.append(Article.importance_score >= 45)
    _apply_period_filter(filters, period)
    terms = candidate_terms(search_query)
    if search_query.raw and not terms:
        return {
            "total": 0,
            "limit": limit,
            "offset": offset,
            "items": [],
        }
    if terms:
        filters.append(_candidate_filter(terms))

    items = db.scalars(
        select(Article)
        .options(selectinload(Article.source), selectinload(Article.media_assets))
        .where(and_(*filters))
        .order_by(Article.published_at.desc())
        .limit(5000 if terms else 1000)
    ).all()

    items = rank_articles(items, search_query)

    paged = items[offset : offset + limit]
    return {
        "total": len(items),
        "limit": limit,
        "offset": offset,
        "items": [serialize_article(article) for article in paged],
    }


def _candidate_filter(terms: list[str]):
    clauses = []
    for term in terms:
        pattern = f"%{term}%"
        clauses.extend(
            [
                Article.search_vector.ilike(pattern),
                Article.keywords.ilike(pattern),
                Article.entities.ilike(pattern),
                Article.title.ilike(pattern),
                Article.summary.ilike(pattern),
                Article.clean_text.ilike(pattern),
                Article.topic.ilike(pattern),
            ]
        )
    return or_(*clauses)


@router.get("", response_model=ArticleListResponse)
def list_articles(
    topic: str | None = None,
    period: str = Query(default="last_24h", pattern=ARTICLE_PERIOD_PATTERN),
    only_important: bool = False,
    source_id: int | None = None,
    language: str | None = None,
    preset: str | None = Query(default=None, max_length=64),
    search: str | None = Query(default=None, max_length=300),
    instruction: str | None = Query(default=None, max_length=500),
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    remove_clickbait: bool = True,
    diversify: bool = True,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    preset_config = get_preset(preset)
    intent = parse_query_intent(" ".join(part for part in (search, instruction) if part))
    search_mode = _has_search_constraints(search, intent)
    filters = [Article.status == "processed"]
    if topic:
        filters.append(Article.topic == topic)
    if source_id:
        filters.append(Article.source_id == source_id)
    if language:
        filters.append(Article.language == language)
    if preset_config and not search_mode:
        source_ids = _preset_source_ids(db, preset_config.get("source_usernames", []))
        if source_ids:
            filters.append(Article.source_id.in_(source_ids))
        elif preset_config.get("topics") and not topic:
            filters.append(Article.topic.in_(preset_config["topics"]))
        preset_instruction = preset_config.get("instruction")
        if preset_instruction:
            instruction = f"{preset_instruction}; {instruction}" if instruction else preset_instruction
    if intent.date_range:
        filters.append(Article.published_at >= intent.date_range.start)
        filters.append(Article.published_at < intent.date_range.end)
    else:
        _apply_period_filter(filters, period)
    preset_min_importance = preset_config.get("min_importance") if preset_config else None
    if preset_min_importance is not None:
        filters.append(Article.importance_score >= float(preset_min_importance))
        only_important = False
    elif preset_config and preset_config.get("only_important"):
        only_important = True
    if only_important:
        filters.append(Article.importance_score >= 45)

    load_options = [selectinload(Article.source), selectinload(Article.media_assets)]
    if not search_mode:
        load_options.extend(
            [
                selectinload(Article.dedup_cluster)
                .selectinload(DedupCluster.articles)
                .selectinload(Article.source),
                selectinload(Article.dedup_cluster)
                .selectinload(DedupCluster.articles)
                .selectinload(Article.media_assets),
            ]
        )
    query = (
        select(Article)
        .options(*load_options)
        .where(and_(*filters))
        .order_by(Article.final_score.desc(), Article.published_at.desc())
        .limit(2000 if search_mode else 500)
    )
    items = db.scalars(query).all()
    if search_mode:
        items = [article for article in items if _article_matches_intent(article, intent)]
        items.sort(key=lambda article: _article_intent_score(article, intent), reverse=True)
    clusters = cluster_feed_items_fast(items) if search_mode else cluster_feed_items(items)
    if search_mode:
        clusters = [cluster for cluster in clusters if _cluster_matches_search(cluster, intent)]
        clusters.sort(key=lambda cluster: _cluster_search_score(cluster, intent), reverse=True)
    if remove_clickbait:
        clusters = [
            cluster
            for cluster in clusters
            if not is_clickbait(cluster[0].title, cluster[0].clean_text)
        ]
    if diversify:
        if not topic and not instruction and not source_id:
            clusters = diversify_by_topic_and_source(clusters, max_per_topic=4, max_per_source=3)
        elif not source_id:
            clusters = diversify_by_source(clusters, max_per_source=8)
    profile_service = UserProfileService()
    personalization_reasons: dict[int, str] = {}
    if not source_id:
        clusters, personalization_reasons = profile_service.personalize_clusters(clusters)
    representatives = [cluster[0] for cluster in clusters]
    ai_instruction = None if search_mode or not _has_filter_constraints(instruction, intent) else instruction
    representatives, decisions = NewsFilterService().filter_articles(representatives, ai_instruction)
    cluster_by_id = {cluster[0].id: cluster for cluster in clusters}
    paged = representatives[offset : offset + limit]
    return {
        "total": len(representatives),
        "limit": limit,
        "offset": offset,
        "items": [
            serialize_article(
                article,
                cluster_articles=cluster_by_id.get(article.id, [article]),
                ai_filter_reason=decisions.get(article.id).reason if article.id in decisions else None,
                summary_size=summary_size,
                personalization_reason=personalization_reasons.get(article.id),
            )
            for article in paged
        ],
    }


def _has_search_constraints(search: str | None, intent: QueryIntent) -> bool:
    if not search:
        return False
    return bool(intent.tokens or intent.topics)


def _has_filter_constraints(instruction: str | None, intent: QueryIntent) -> bool:
    if not instruction:
        return False
    return bool(intent.tokens or intent.topics)


@router.get("/{article_id}", response_model=ArticleRead)
def get_article(
    article_id: int,
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    db: Session = Depends(db_session),
) -> dict:
    article = db.scalar(
        select(Article)
        .options(
            selectinload(Article.source),
            selectinload(Article.media_assets),
            selectinload(Article.dedup_cluster)
            .selectinload(DedupCluster.articles)
            .selectinload(Article.source),
            selectinload(Article.dedup_cluster)
            .selectinload(DedupCluster.articles)
            .selectinload(Article.media_assets),
        )
        .where(Article.id == article_id)
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    return serialize_article(article, summary_size=summary_size)


def cluster_feed_items(items: list[Article]) -> list[list[Article]]:
    clusters: list[list[Article]] = []
    topic_buckets: dict[str, list[list[Article]]] = {}
    for article in items:
        placed = False
        topic = article.topic or "other"
        bucket = topic_buckets.setdefault(topic, [])
        for cluster in bucket:
            lead = cluster[0]
            if _same_event(lead, article):
                cluster.append(article)
                if _is_better_representative(article, cluster[0]):
                    cluster.sort(key=lambda item: item.final_score, reverse=True)
                placed = True
                break
        if not placed:
            cluster = [article]
            clusters.append(cluster)
            bucket.append(cluster)
    for cluster in clusters:
        cluster.sort(key=lambda item: item.final_score, reverse=True)
    return sorted(clusters, key=lambda cluster: cluster[0].final_score, reverse=True)


def cluster_feed_items_fast(items: list[Article]) -> list[list[Article]]:
    clusters_by_key: dict[tuple[str, int], list[Article]] = {}
    clusters: list[list[Article]] = []
    for article in items:
        if article.dedup_cluster_id:
            key = ("cluster", article.dedup_cluster_id)
        else:
            key = ("article", article.id)
        cluster = clusters_by_key.get(key)
        if cluster is None:
            cluster = []
            clusters_by_key[key] = cluster
            clusters.append(cluster)
        cluster.append(article)
    for cluster in clusters:
        cluster.sort(key=lambda item: item.final_score, reverse=True)
    return sorted(clusters, key=lambda cluster: cluster[0].final_score, reverse=True)


def _same_event(left: Article, right: Article) -> bool:
    if left.id == right.id:
        return True
    if left.dedup_cluster_id and left.dedup_cluster_id == right.dedup_cluster_id:
        return True
    if news_similarity(left.title, left.clean_text, right.title, right.clean_text) > CLUSTER_SIMILARITY_THRESHOLD:
        return True
    left_terms = _event_terms(left)
    right_terms = _event_terms(right)
    if len(left_terms) < 3 or len(right_terms) < 3:
        return cosine_similarity(left.title, right.title) >= 0.78
    overlap = len(left_terms & right_terms) / max(len(left_terms | right_terms), 1)
    if overlap >= 0.42:
        return True
    if len(left_terms & right_terms) < 2:
        return False
    return cosine_similarity(left.title, right.title) >= 0.76


def _event_terms(article: Article) -> set[str]:
    stop_words = {
        "что",
        "как",
        "это",
        "для",
        "при",
        "или",
        "the",
        "and",
        "with",
        "from",
        "новости",
        "заявил",
        "сообщил",
        "рассказал",
    }
    words = normalize_for_hash(f"{article.title} {article.summary}").split()
    return {word for word in words if len(word) >= 5 and word not in stop_words}


def _is_better_representative(candidate: Article, current: Article) -> bool:
    has_media = candidate.selected_media_id is not None and current.selected_media_id is None
    return has_media or candidate.final_score > current.final_score


def diversify_by_topic(clusters: list[list[Article]], max_per_topic: int = 4) -> list[list[Article]]:
    grouped: dict[str, list[list[Article]]] = {}
    topic_order: list[str] = []
    for cluster in clusters:
        topic = cluster[0].topic or "other"
        if topic not in grouped:
            grouped[topic] = []
            topic_order.append(topic)
        grouped[topic].append(cluster)

    result: list[list[Article]] = []
    taken_by_topic = {topic: 0 for topic in grouped}
    while True:
        added = False
        for topic in topic_order:
            if taken_by_topic[topic] >= max_per_topic:
                continue
            bucket = grouped[topic]
            if taken_by_topic[topic] >= len(bucket):
                continue
            result.append(bucket[taken_by_topic[topic]])
            taken_by_topic[topic] += 1
            added = True
        if not added:
            break
    return result


def diversify_by_topic_and_source(
    clusters: list[list[Article]],
    max_per_topic: int = 4,
    max_per_source: int = 3,
) -> list[list[Article]]:
    grouped: dict[str, list[list[Article]]] = {}
    topic_order: list[str] = []
    for cluster in clusters:
        topic = cluster[0].topic or "other"
        if topic not in grouped:
            grouped[topic] = []
            topic_order.append(topic)
        grouped[topic].append(cluster)

    result: list[list[Article]] = []
    used_cluster_ids: set[int] = set()
    source_counts: dict[int | None, int] = {}
    topic_counts = {topic: 0 for topic in grouped}
    while True:
        added = False
        for topic in topic_order:
            if topic_counts[topic] >= max_per_topic:
                continue
            for cluster in grouped[topic]:
                lead = cluster[0]
                if lead.id in used_cluster_ids:
                    continue
                if source_counts.get(lead.source_id, 0) >= max_per_source:
                    continue
                result.append(cluster)
                used_cluster_ids.add(lead.id)
                source_counts[lead.source_id] = source_counts.get(lead.source_id, 0) + 1
                topic_counts[topic] += 1
                added = True
                break
        if not added:
            break
    return result


def diversify_by_source(clusters: list[list[Article]], max_per_source: int = 8) -> list[list[Article]]:
    result: list[list[Article]] = []
    source_counts: dict[int, int] = {}
    overflow: list[list[Article]] = []
    for cluster in clusters:
        source_id = cluster[0].source_id
        if source_counts.get(source_id, 0) < max_per_source:
            result.append(cluster)
            source_counts[source_id] = source_counts.get(source_id, 0) + 1
        else:
            overflow.append(cluster)
    return result + overflow


def _preset_source_ids(db: Session, usernames: list[str]) -> list[int]:
    if not usernames:
        return []
    return list(
        db.scalars(
            select(Source.id)
            .where(Source.username.in_(usernames))
            .where(Source.is_active.is_(True))
        )
    )


def _cluster_matches_search(cluster: list[Article], intent: QueryIntent) -> bool:
    tokens = intent.tokens
    if not tokens:
        return bool(intent.topics and any((article.topic or "") in intent.topics for article in cluster))
    inferred_preset = get_preset(intent.preset or infer_preset_from_instruction(intent.raw))
    if intent.broad and intent.topics:
        return any(_article_matches_intent(article, intent, inferred_preset) for article in cluster)
    return any(
        _article_matches_intent(article, intent, inferred_preset)
        for article in cluster
    )


def _cluster_search_score(cluster: list[Article], intent: QueryIntent) -> int:
    return max((_article_intent_score(article, intent) for article in cluster), default=0)


def _article_matches_intent(
    article: Article,
    intent: QueryIntent,
    inferred_preset: dict | None = None,
) -> bool:
    tokens = intent.tokens
    if not tokens:
        return _article_matches_intent_scope(article, intent)
    if intent.broad and intent.topics:
        if intent.preset in {"food", "culture", "sports"} and inferred_preset:
            return _article_matches_intent_scope(article, intent) and _article_source_in_preset(article, inferred_preset)
        return _article_matches_intent_scope(article, intent)
    return _article_search_score(article, tokens) >= _required_search_score(tokens)


def _article_intent_score(article: Article, intent: QueryIntent) -> int:
    return _article_search_score(article, intent.tokens) + _intent_scope_score(article, intent)


def _article_matches_intent_scope(article: Article, intent: QueryIntent) -> bool:
    if not intent.topics:
        return False
    return (article.topic or "") in intent.topics


def _article_source_in_preset(article: Article, preset_config: dict) -> bool:
    source_usernames = set(preset_config.get("source_usernames") or [])
    source_username = article.source.username if article.source else ""
    return bool(source_usernames and source_username in source_usernames)


def _intent_scope_score(article: Article, intent: QueryIntent) -> int:
    if not intent.topics:
        return 0
    if (article.topic or "") in intent.topics:
        return 8 if intent.broad else 4
    return 0


def _article_search_score(article: Article, tokens: list[str]) -> int:
    source_title = ""
    if article.source:
        source_title = " ".join(part for part in (article.source.name, article.source.title, article.source.username) if part)
    fields = {
        "title": normalize_for_hash(article.title),
        "summary": normalize_for_hash(article.summary),
        "text": normalize_for_hash(article.clean_text),
        "topic": normalize_for_hash(article.topic),
        "source": normalize_for_hash(source_title),
    }
    field_words = {name: set(value.split()) for name, value in fields.items()}
    score = 0
    for token in tokens:
        if _token_in_field(token, fields["title"], field_words["title"]):
            score += 5
        if _token_in_field(token, fields["summary"], field_words["summary"]):
            score += 3
        if len(token) > 2 and _token_in_field(token, fields["text"], field_words["text"]):
            score += 2
        if _token_in_field(token, fields["topic"], field_words["topic"]):
            score += 3
        if _token_in_field(token, fields["source"], field_words["source"]):
            score += 1
    return score


def _token_in_field(token: str, field: str, words: set[str]) -> bool:
    aliases = TOKEN_ALIASES.get(token)
    if aliases:
        return _token_in_field_without_aliases(token, field, words) or any(
            _token_alias_in_field(alias, field, words)
            for alias in aliases
            if alias != token
        )
    return _token_in_field_without_aliases(token, field, words)


def _token_alias_in_field(alias: str, field: str, words: set[str]) -> bool:
    if " " in alias:
        return alias in field
    if alias.endswith("ив"):
        return alias in field
    return alias in words


def _token_in_field_without_aliases(token: str, field: str, words: set[str]) -> bool:
    if _is_short_cyrillic(token):
        return bool(_short_cyrillic_forms(token) & words)
    if len(token) <= 2:
        return token in words
    return token in field


def _is_short_cyrillic(token: str) -> bool:
    return len(token) <= 4 and any("а" <= char <= "я" or char == "ё" for char in token)


def _short_cyrillic_forms(token: str) -> set[str]:
    forms = {token}
    if token in {"еда", "еды", "еду", "еде", "едой"}:
        forms.update({"еда", "еды", "еду", "еде", "едой"})
    return forms


def _required_search_score(tokens: list[str]) -> int:
    if len(tokens) <= 1:
        return 2
    if len(tokens) >= 4:
        return 4
    return max(4, len(tokens) * 2)


def _apply_period_filter(filters: list, period: str) -> None:
    if period == "all":
        return
    if period in {"24h", "7d"}:
        start = period_start(period)
        if start:
            filters.append(Article.published_at >= start)
        return
    resolved = resolve_parse_period("last_24h" if period == "24h" else "last_7d" if period == "7d" else period)
    filters.append(Article.published_at >= resolved.date_from)
    filters.append(Article.published_at < resolved.date_to)
