from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import db_session, direct_article_image_url, serialize_article
from app.ai.news_filter import NewsFilterService
from app.config import get_settings
from app.models.news import Article, DedupCluster
from app.models.source import Source
from app.personalization.presets import get_preset, infer_preset_from_instruction
from app.personalization.user_profile_service import UserProfileService
from app.platform.remote_cache import feed_cache_client
from app.processing.clickbait import is_clickbait
from app.processing.similarity import CLUSTER_SIMILARITY_THRESHOLD, cosine_similarity, news_similarity
from app.ingestion.periods import resolve_parse_period
from app.search.alias_expander import aliases_for_token
from app.search.hybrid import candidate_terms, parse_hybrid_query, rank_articles
from app.search.query_normalizer import is_close_word, normalize_query_text
from app.search.query_intent import QueryIntent, parse_query_intent
from app.schemas.article import ArticleListResponse, ArticleRead
from app.utils.text_utils import normalize_for_hash
from app.utils.time_utils import period_start


router = APIRouter(prefix="/articles", tags=["articles"])
ARTICLE_PERIOD_PATTERN = "^(today|yesterday|day_before_yesterday|last_24h|last_7d|24h|7d|all)$"
FEED_MODE_PATTERN = "^(all|important|interesting|top)$"
SEARCH_CANDIDATE_LIMIT = 1200
SEARCH_FALLBACK_LIMIT = 900
FEED_CACHE_VERSION = "articles-feed-v8"
IMPORTANT_SCORE_THRESHOLD = 35
TOP_SCORE_THRESHOLD = 38

RU_MONTHS = {
    "января": 1,
    "январь": 1,
    "февраля": 2,
    "февраль": 2,
    "марта": 3,
    "март": 3,
    "апреля": 4,
    "апрель": 4,
    "мая": 5,
    "май": 5,
    "июня": 6,
    "июнь": 6,
    "июля": 7,
    "июль": 7,
    "августа": 8,
    "август": 8,
    "сентября": 9,
    "сентябрь": 9,
    "октября": 10,
    "октябрь": 10,
    "ноября": 11,
    "ноябрь": 11,
    "декабря": 12,
    "декабрь": 12,
}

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
    preset: str | None = Query(default=None, max_length=64),
    feed_mode: str = Query(default="all", pattern=FEED_MODE_PATTERN),
    only_important: bool = False,
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    ai_edit: bool = False,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    effective_limit = _effective_search_limit(q, limit)
    normalized_q = normalize_query_text(q)
    date_feed_query = bool(normalized_q and _is_date_feed_query(normalized_q))
    if date_feed_query:
        preset = None
        feed_mode = "all"
        only_important = False
    cache_key = _feed_cache_key(
        endpoint="search",
        q=normalized_q,
        period=period,
        topic=topic,
        source_id=source_id,
        language=language,
        preset=preset,
        feed_mode=feed_mode,
        only_important=only_important,
        summary_size=summary_size,
        effective_limit=effective_limit,
        offset=offset,
    )
    cache = feed_cache_client() if not ai_edit else None
    cached_response = cache.get(cache_key) if cache else None
    if cached_response is not None:
        return cached_response
    search_query = parse_hybrid_query(None if date_feed_query else normalized_q)
    preset_config = get_preset(preset)
    filters = [Article.status == "processed"]
    _exclude_telegram_sources(filters, source_id)
    if topic:
        filters.append(Article.topic == topic)
    if source_id:
        filters.append(Article.source_id == source_id)
    _apply_display_language_filter(filters, language)
    if preset_config and not source_id:
        source_ids = _preset_source_ids(db, preset_config.get("source_usernames", []))
        scope_filter = _preset_scope_filter(source_ids, preset_config, topic)
        if scope_filter is not None:
            filters.append(scope_filter)
    preset_min_importance = preset_config.get("min_importance") if preset_config else None
    if preset_min_importance is not None:
        filters.append(Article.importance_score >= float(preset_min_importance))
        only_important = False
    elif preset_config and preset_config.get("only_important"):
        only_important = True
    if feed_mode == "top":
        filters.append(Article.importance_score >= TOP_SCORE_THRESHOLD)
        only_important = False
    elif feed_mode == "important":
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)
        only_important = False
    if only_important:
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)
    _apply_search_period_filter(filters, normalized_q or q, period)
    terms = candidate_terms(search_query)
    sql_terms = terms
    fallback_filters = list(filters)
    if sql_terms:
        filters.append(_candidate_filter(sql_terms, include_body=False))
    db_candidate_limit = _search_db_candidate_limit(
        terms=terms,
        effective_limit=effective_limit,
        offset=offset,
        date_feed_query=date_feed_query,
    )

    items = db.scalars(
        select(Article)
        .options(selectinload(Article.source), selectinload(Article.media_assets))
        .where(and_(*filters))
        .order_by(Article.published_at.desc())
        .limit(db_candidate_limit)
    ).all()
    if preset_config:
        items = [article for article in items if _article_matches_preset(article, preset_config)]
    if feed_mode == "interesting" and not date_feed_query:
        items = [article for article in items if _interesting_article_score(article) >= 2.2]

    items = (
        rank_articles(items, search_query)
        if search_query.has_signal
        else (_rank_general_search_items(items) if not search_query.raw or date_feed_query else [])
    )
    if search_query.raw and not items and sql_terms:
        items = _search_without_exact_sql_terms(
            db=db,
            base_filters=fallback_filters,
            preset_config=preset_config,
            feed_mode=feed_mode,
            date_feed_query=date_feed_query,
            search_query=search_query,
            topic=topic,
        )
    if feed_mode == "interesting" and not search_query.has_signal:
        items.sort(key=_interesting_article_sort_key, reverse=True)
    if search_query.raw and _should_relax_search(items, only_important, period):
        relaxed_filters = [Article.status == "processed"]
        _exclude_telegram_sources(relaxed_filters, source_id)
        if topic:
            relaxed_filters.append(Article.topic == topic)
        if source_id:
            relaxed_filters.append(Article.source_id == source_id)
        _apply_display_language_filter(relaxed_filters, language)
        if preset_config and not source_id:
            source_ids = _preset_source_ids(db, preset_config.get("source_usernames", []))
            scope_filter = _preset_scope_filter(source_ids, preset_config, topic)
            if scope_filter is not None:
                relaxed_filters.append(scope_filter)
        if preset_min_importance is not None:
            relaxed_filters.append(Article.importance_score >= float(preset_min_importance))
        if sql_terms:
            relaxed_filters.append(_candidate_filter(sql_terms, include_body=False))
        if date_feed_query:
            _apply_search_period_filter(relaxed_filters, q, period)
        relaxed_items = db.scalars(
            select(Article)
            .options(selectinload(Article.source), selectinload(Article.media_assets))
            .where(and_(*relaxed_filters))
            .order_by(Article.published_at.desc())
            .limit(db_candidate_limit)
        ).all()
        if preset_config:
            relaxed_items = [article for article in relaxed_items if _article_matches_preset(article, preset_config)]
        relaxed_items = (
            rank_articles(relaxed_items, search_query)
            if search_query.has_signal
            else (_rank_general_search_items(relaxed_items) if not search_query.raw or date_feed_query else [])
        )
        items = _merge_ranked_articles(items, relaxed_items)
    if date_feed_query and _is_generic_daily_feed_query(normalized_q):
        items = [article for article in items if _is_daily_feed_quality_article(article)]

    clusters = _cluster_ranked_search_items(items, search_query)
    representatives = [cluster[0] for cluster in clusters]
    representatives = _dedupe_display_representatives(representatives)
    representatives = [article for article in representatives if _is_display_worthy_article(article)]
    cluster_by_id = {cluster[0].id: cluster for cluster in clusters}
    paged = representatives[offset : offset + effective_limit]
    _attach_semantic_fallback_images(paged, items, db)
    response_payload = {
        "total": len(representatives),
        "limit": effective_limit,
        "offset": offset,
        "items": [
            serialize_article(
                article,
                cluster_articles=cluster_by_id.get(article.id, [article]),
                summary_size=summary_size,
                ai_edit=ai_edit,
                db=db,
            )
            for article in paged
        ],
    }
    response_payload = jsonable_encoder(response_payload)
    if cache:
        cache.set(cache_key, response_payload, ttl_seconds=get_settings().service_cache_ttl_seconds)
    return response_payload


def _search_db_candidate_limit(*, terms: list[str], effective_limit: int, offset: int, date_feed_query: bool) -> int:
    if terms:
        return SEARCH_CANDIDATE_LIMIT
    if date_feed_query:
        return max(180, min(360, (offset + effective_limit) * 4))
    return 1000


def _rank_general_search_items(items: list[Article]) -> list[Article]:
    return sorted(
        items,
        key=lambda article: (
            article.final_score or 0,
            article.importance_score or 0,
            article.published_at,
        ),
        reverse=True,
    )


def _should_relax_search(items: list[Article], only_important: bool, period: str) -> bool:
    if not only_important:
        return False
    return not items


def _search_without_exact_sql_terms(
    *,
    db: Session,
    base_filters: list,
    preset_config: dict | None,
    feed_mode: str,
    date_feed_query: bool,
    search_query,
    topic: str | None,
) -> list[Article]:
    items = db.scalars(
        select(Article)
        .options(selectinload(Article.source), selectinload(Article.media_assets))
        .where(and_(*base_filters))
        .order_by(Article.published_at.desc())
        .limit(SEARCH_FALLBACK_LIMIT)
    ).all()
    if preset_config:
        items = [article for article in items if _article_matches_preset(article, preset_config)]
    if feed_mode == "interesting" and not date_feed_query:
        items = [article for article in items if _interesting_article_score(article) >= 2.2]
    return rank_articles(items, search_query)


def _merge_ranked_articles(primary: list[Article], relaxed: list[Article]) -> list[Article]:
    seen: set[int] = set()
    merged: list[Article] = []
    for article in [*primary, *relaxed]:
        if article.id in seen:
            continue
        seen.add(article.id)
        merged.append(article)
    return merged


def _cluster_ranked_search_items(items: list[Article], search_query=None) -> list[list[Article]]:
    clusters: list[list[Article]] = []
    for article in items:
        for cluster in clusters:
            if _same_event(cluster[0], article) or _same_query_event(cluster[0], article, search_query):
                cluster.append(article)
                break
        else:
            clusters.append([article])
    return clusters


def _dedupe_display_representatives(items: list[Article]) -> list[Article]:
    result: list[Article] = []
    seen_keys: set[str] = set()
    for article in items:
        keys = _display_duplicate_keys(article)
        if keys and keys & seen_keys:
            continue
        if any(_looks_like_same_display_story(article, existing) for existing in result[-80:]):
            continue
        seen_keys.update(keys)
        result.append(article)
    return result


def _display_duplicate_keys(article: Article) -> set[str]:
    cached = getattr(article, "_display_duplicate_keys_cache", None)
    if cached is not None:
        return cached
    keys: set[str] = set()
    for value in (article.content_hash, article.text_hash):
        if value:
            keys.add(f"hash:{value}")
    url_key = _normalized_source_url(article.source_url or article.url)
    if url_key:
        keys.add(f"url:{url_key}")
    title_words = _meaningful_display_words(article.title)
    if len(title_words) >= 4:
        keys.add(f"title:{' '.join(title_words[:9])}")
    body_words = _meaningful_display_words(f"{article.title} {article.summary} {article.clean_text}")
    if len(body_words) >= 10:
        keys.add(f"body:{_short_hash(' '.join(body_words[:34]))}")
    clean_words = _meaningful_display_words(article.clean_text)
    if len(clean_words) >= 8:
        keys.add(f"clean:{_short_hash(' '.join(clean_words[:34]))}")
    setattr(article, "_display_duplicate_keys_cache", keys)
    return keys


def _looks_like_same_display_story(left: Article, right: Article) -> bool:
    if _display_duplicate_keys(left) & _display_duplicate_keys(right):
        return True
    if _has_shared_story_phrases(left, right):
        return True
    left_words = _display_story_word_set(left)
    right_words = _display_story_word_set(right)
    if len(left_words) < 4 or len(right_words) < 4:
        return False
    overlap = len(left_words & right_words) / max(min(len(left_words), len(right_words)), 1)
    title_similarity = cosine_similarity(left.title, right.title)
    return (overlap >= 0.72 and title_similarity >= 0.34) or news_similarity(left.title, left.summary, right.title, right.summary) >= 0.72


def _has_shared_story_phrases(left: Article, right: Article) -> bool:
    left_shingles = _display_story_shingles(left)
    right_shingles = _display_story_shingles(right)
    if not left_shingles or not right_shingles:
        return False
    shared = len(left_shingles & right_shingles)
    if shared >= 2:
        return True
    if shared == 1 and cosine_similarity(left.title, right.title) >= 0.3:
        return True
    return shared / max(min(len(left_shingles), len(right_shingles)), 1) >= 0.22


def _display_story_shingles(article: Article) -> set[str]:
    cached = getattr(article, "_display_story_shingles_cache", None)
    if cached is not None:
        return cached
    words = _meaningful_display_words(f"{article.title} {article.summary} {article.clean_text}")
    shingles = {
        " ".join(words[index : index + 5])
        for index in range(max(len(words) - 4, 0))
    }
    if len(shingles) > 80:
        shingles = set(list(shingles)[:80])
    setattr(article, "_display_story_shingles_cache", shingles)
    return shingles


def _display_story_word_set(article: Article) -> set[str]:
    cached = getattr(article, "_display_story_words_cache", None)
    if cached is not None:
        return cached
    words = set(_meaningful_display_words(f"{article.title} {article.summary} {article.clean_text}"))
    setattr(article, "_display_story_words_cache", words)
    return words


def _meaningful_display_words(value: str | None) -> list[str]:
    stop_words = {
        "news",
        "latest",
        "новости",
        "новость",
        "сообщил",
        "сообщили",
        "заявил",
        "заявили",
        "рассказал",
        "рассказали",
        "стало",
        "известно",
        "главное",
        "оригинал",
        "long",
        "clean",
        "text",
        "about",
        "with",
        "regular",
        "summary",
        "update",
        "report",
        "reports",
    }
    return [
        word
        for word in normalize_for_hash(value or "").split()
        if len(word) >= 4 and word not in stop_words
    ]


def _normalized_source_url(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if not normalized:
        return ""
    return normalized.split("#", 1)[0].split("?", 1)[0].rstrip("/")


def _short_hash(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:16]


def _is_display_worthy_article(article: Article) -> bool:
    title_words = normalize_for_hash(article.title).split()
    body_words = normalize_for_hash(f"{article.summary} {article.clean_text}").split()
    total_words = len(title_words) + len(body_words)
    if total_words < 5:
        return False
    if len(title_words) < 2 and len(body_words) < 8:
        return False
    combined = normalize_for_hash(f"{article.title} {article.summary} {article.clean_text}")
    return len(combined) >= 32


def _same_query_event(left: Article, right: Article, search_query) -> bool:
    if not search_query or not getattr(search_query, "tokens", None):
        return False
    query_terms = {token for token in search_query.tokens if len(token) >= 3}
    if len(query_terms) < 2:
        return False
    left_text, left_words = _event_text_words(left)
    right_text, right_words = _event_text_words(right)
    shared_query_terms = {term for term in query_terms if _term_matches_words(term, left_text, left_words) and _term_matches_words(term, right_text, right_words)}
    if len(shared_query_terms) < 2:
        return False
    action_terms = {
        "\u0432\u044b\u0445\u043e\u0434",
        "\u0432\u044b\u0445\u043e\u0434\u044f\u0442",
        "\u0432\u044b\u0439\u0434\u0443\u0442",
        "\u043f\u043e\u043a\u0438\u043d\u0443\u0442",
        "\u043f\u043e\u043a\u0438\u0434\u0430\u044e\u0442",
        "\u0437\u0430\u044f\u0432\u0438\u043b",
        "\u0437\u0430\u044f\u0432\u0438\u043b\u0438",
        "\u043e\u0431\u044a\u044f\u0432\u0438\u043b",
        "\u043e\u0431\u044a\u044f\u0432\u0438\u043b\u0438",
    }
    if (left_words & right_words & action_terms) or cosine_similarity(left.title, right.title) >= 0.45:
        return True
    return news_similarity(left.title, left.summary, right.title, right.summary) >= 0.42


def _term_matches_words(term: str, text: str, words: set[str]) -> bool:
    if term in words or term in text:
        return True
    stem = term[:5] if len(term) >= 6 else term
    return len(stem) >= 4 and any(word.startswith(stem) for word in words)


def _candidate_filter(terms: list[str], *, include_body: bool = False):
    clauses = []
    for term in terms:
        for pattern in _term_patterns(term):
            term_clauses = [
                Article.keywords.like(pattern),
                Article.entities.like(pattern),
                Article.title.like(pattern),
                Article.summary.like(pattern),
                Article.topic.like(pattern),
            ]
            if include_body:
                term_clauses.append(Article.search_vector.like(pattern))
                term_clauses.append(Article.clean_text.like(pattern))
            clauses.extend(term_clauses)
    return or_(*clauses)


def _term_patterns(term: str) -> list[str]:
    compact = _collapse_duplicate_letters(term)
    variants = [term, compact, term.capitalize(), compact.capitalize(), term.upper(), compact.upper()]
    return [f"%{variant}%" for variant in dict.fromkeys(variants) if variant]


def _collapse_duplicate_letters(term: str) -> str:
    if len(term) < 4:
        return term
    compact = [term[0]]
    for char in term[1:]:
        if char != compact[-1]:
            compact.append(char)
    return "".join(compact)


def _effective_search_limit(q: str | None, requested_limit: int) -> int:
    if not q or _is_date_feed_query(q):
        return requested_limit
    return min(requested_limit, 30)


def _is_date_feed_query(q: str) -> bool:
    normalized = normalize_query_text(q)
    words = set(normalized.split())
    if _absolute_date_period(normalized):
        allowed = set(RU_MONTHS) | {
            "\u043d\u043e\u0432\u043e\u0441\u0442\u0438",
            "\u043d\u043e\u0432\u043e\u0441\u0442\u044c",
            "\u0437\u0430",
            "\u043e\u0442",
            "\u043d\u0430",
            "\u0434\u0430\u0442\u0443",
            "\u0434\u0435\u043d\u044c",
            "news",
            "latest",
        }
        return all(word in allowed or is_close_word(word, allowed) or word.isdigit() for word in words)
    date_words = {
        "\u0434\u0435\u043d\u044c",
        "\u0434\u043d\u044f",
        "\u0434\u043d\u0438",
        "\u0434\u043d\u0435\u0439",
        "\u0441\u0443\u0442\u043a\u0438",
        "\u0441\u0443\u0442\u043e\u043a",
        "\u0432\u0447\u0435\u0440\u0430",
        "\u0441\u0435\u0433\u043e\u0434\u043d\u044f",
        "today",
        "yesterday",
        "day",
        "days",
    }
    broad_words = {
        "\u043d\u043e\u0432\u043e\u0441\u0442\u0438",
        "\u043d\u043e\u0432\u043e\u0441\u0442\u044c",
        "\u0437\u0430",
        "\u0437\u0430\u0430",
        "\u0447\u0442\u043e",
        "\u043a\u0430\u043a",
        "\u044d\u0442\u043e",
        "\u043f\u043e\u0441\u043b\u0435\u0434\u043d\u0438\u0435",
        "news",
        "latest",
        "for",
    }
    has_date_word = bool(words & date_words) or any(is_close_word(word, date_words) for word in words)
    return has_date_word and all(
        word in broad_words
        or word in date_words
        or is_close_word(word, broad_words | date_words)
        or word.isdigit()
        for word in words
    )


def _apply_search_period_filter(filters: list, q: str | None, period: str) -> None:
    if q and _is_date_feed_query(q):
        custom_period = _date_feed_period(q)
        if custom_period:
            filters.append(Article.published_at >= custom_period.date_from)
            filters.append(Article.published_at < custom_period.date_to)
            return
    _apply_period_filter(filters, period)


def _date_feed_period(q: str):
    normalized = normalize_query_text(q)
    absolute_period = _absolute_date_period(normalized)
    if absolute_period:
        return absolute_period
    days_match = re.search(r"\b(\d{1,2})\b", normalized)
    if days_match:
        days = max(1, min(int(days_match.group(1)), 7))
        now = resolve_parse_period("last_24h").date_to
        return resolve_parse_period("custom", date_from=now - timedelta(days=days), date_to=now)
    words = set(normalized.split())
    if "\u0432\u0447\u0435\u0440\u0430" in words or "yesterday" in words:
        return resolve_parse_period("yesterday")
    if "\u0441\u0443\u0442\u043a\u0438" in words or "\u0441\u0443\u0442\u043e\u043a" in words:
        return resolve_parse_period("last_24h")
    return resolve_parse_period("today")


def _is_generic_daily_feed_query(q: str | None) -> bool:
    normalized = normalize_query_text(q)
    if not normalized or _absolute_date_period(normalized):
        return False
    words = set(normalized.split())
    return bool(
        words
        & {
            "\u0434\u0435\u043d\u044c",
            "\u0434\u043d\u044f",
            "\u0441\u0435\u0433\u043e\u0434\u043d\u044f",
            "today",
            "day",
        }
    )


def _is_daily_feed_quality_article(article: Article) -> bool:
    if (article.importance_score or 0) >= 65:
        return True
    text = normalize_for_hash(
        " ".join(
            part
            for part in (
                article.title,
                article.summary,
                article.clean_text[:600] if article.clean_text else "",
                article.topic,
            )
            if part
        )
    )
    if _looks_like_daily_lifestyle_noise(text):
        return False
    if _looks_like_personal_celebrity_news(text) and (article.importance_score or 0) < 55:
        return False
    return True


def _looks_like_daily_lifestyle_noise(text: str) -> bool:
    celebrity_markers = (
        "\u043f\u0435\u0432\u0435\u0446",
        "\u043f\u0435\u0432\u0438\u0446",
        "\u0430\u0440\u0442\u0438\u0441\u0442",
        "\u0430\u043a\u0442\u0435\u0440",
        "\u0430\u043a\u0442\u0440\u0438\u0441",
        "\u0431\u043b\u043e\u0433\u0435\u0440",
        "\u0448\u043e\u0443\u043c\u0435\u043d",
        "\u0442\u0435\u043b\u0435\u0432\u0435\u0434\u0443\u0449",
        "\u043c\u043e\u0434\u0435\u043b",
        "\u0440\u044d\u043f\u0435\u0440",
        "\u0437\u0432\u0435\u0437\u0434",
        "\u043a\u0438\u043c \u043a\u0430\u0440\u0434\u0430\u0448\u044c\u044f\u043d",
    )
    lifestyle_markers = (
        "\u043a\u0443\u043f\u0438\u043b \u043a\u0432\u0430\u0440\u0442\u0438\u0440",
        "\u043a\u0443\u043f\u0438\u043b\u0430 \u043a\u0432\u0430\u0440\u0442\u0438\u0440",
        "\u043a\u0443\u043f\u0438\u043b \u0434\u043e\u043c",
        "\u043a\u0443\u043f\u0438\u043b\u0430 \u0434\u043e\u043c",
        "\u043d\u0443\u0436\u043d\u0430 \u0431\u043e\u043b\u044c\u0448\u0430\u044f \u043f\u043b\u043e\u0449\u0430\u0434",
        "\u0441\u043e\u0431\u0430\u043a",
        "\u043d\u0430\u0440\u044f\u0434",
        "\u043d\u0430\u0433\u0440\u0443\u0434\u043d\u0438\u043a",
        "met gala",
        "\u043f\u043b\u0430\u0442\u044c\u0435",
        "\u0432\u043d\u0435\u0448\u043d\u043e\u0441\u0442",
        "\u043f\u043e\u0445\u0443\u0434",
        "\u043b\u0438\u0447\u043d\u043e\u0439 \u0436\u0438\u0437\u043d",
        "\u0440\u043e\u043c\u0430\u043d",
        "\u0440\u0430\u0437\u0432\u043e\u0434",
    )
    return any(marker in text for marker in celebrity_markers) and any(marker in text for marker in lifestyle_markers)


def _looks_like_personal_celebrity_news(text: str) -> bool:
    personal_markers = (
        "\u043d\u0430\u0437\u0432\u0430\u043b\u0430 \u0441\u0435\u0431\u044f",
        "\u043d\u0430\u0437\u0432\u0430\u043b \u0441\u0435\u0431\u044f",
        "\u043f\u0440\u0438\u0437\u043d\u0430\u043b\u0430\u0441\u044c",
        "\u043f\u0440\u0438\u0437\u043d\u0430\u043b\u0441\u044f",
        "\u0440\u0430\u0441\u043a\u0440\u044b\u043b\u0430 \u043d\u0435\u043e\u0436\u0438\u0434\u0430\u043d\u043d\u0443\u044e \u043f\u043e\u0434\u0440\u043e\u0431\u043d\u043e\u0441\u0442",
        "\u0440\u0430\u0441\u043a\u0440\u044b\u043b \u043d\u0435\u043e\u0436\u0438\u0434\u0430\u043d\u043d\u0443\u044e \u043f\u043e\u0434\u0440\u043e\u0431\u043d\u043e\u0441\u0442",
    )
    celebrity_markers = ("\u0437\u0432\u0435\u0437\u0434", "\u043f\u0435\u0432\u0435\u0446", "\u043f\u0435\u0432\u0438\u0446", "\u0430\u043a\u0442\u0435\u0440", "\u0430\u043a\u0442\u0440\u0438\u0441", "\u0431\u043b\u043e\u0433\u0435\u0440")
    return any(marker in text for marker in celebrity_markers) and any(marker in text for marker in personal_markers)


def _absolute_date_period(normalized: str):
    match = re.search(r"\b(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?\b", normalized)
    if not match:
        return None
    day = int(match.group(1))
    month = RU_MONTHS.get(match.group(2))
    if not month:
        return None
    year = int(match.group(3)) if match.group(3) else resolve_parse_period("today").date_from.year
    try:
        start = date(year, month, day)
    except ValueError:
        return None
    start_at = datetime.combine(start, datetime.min.time())
    return resolve_parse_period("custom", date_from=start_at, date_to=start_at + timedelta(days=1))


@router.get("", response_model=ArticleListResponse)
def list_articles(
    topic: str | None = None,
    period: str = Query(default="last_24h", pattern=ARTICLE_PERIOD_PATTERN),
    only_important: bool = False,
    source_id: int | None = None,
    language: str | None = None,
    preset: str | None = Query(default=None, max_length=64),
    feed_mode: str = Query(default="all", pattern=FEED_MODE_PATTERN),
    search: str | None = Query(default=None, max_length=300),
    instruction: str | None = Query(default=None, max_length=500),
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    ai_edit: bool = False,
    remove_clickbait: bool = True,
    diversify: bool = True,
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(db_session),
) -> dict:
    preset_config = get_preset(preset)
    preset_instruction = preset_config.get("instruction") if preset_config else None
    effective_instruction = (
        f"{preset_instruction}; {instruction}" if preset_instruction and instruction else preset_instruction or instruction
    )
    intent = parse_query_intent(" ".join(part for part in (search, effective_instruction) if part))
    search_mode = _has_search_constraints(search, intent)
    cache_key = _feed_cache_key(
        topic=topic,
        period=period,
        only_important=only_important,
        source_id=source_id,
        language=language,
        preset=preset,
        feed_mode=feed_mode,
        search=search,
        instruction=instruction,
        summary_size=summary_size,
        remove_clickbait=remove_clickbait,
        diversify=diversify,
        limit=limit,
        offset=offset,
    )
    cache = feed_cache_client() if not ai_edit else None
    cached_response = cache.get(cache_key) if cache else None
    if cached_response is not None:
        return cached_response
    filters = [Article.status == "processed"]
    _exclude_telegram_sources(filters, source_id)
    if topic:
        filters.append(Article.topic == topic)
    if source_id:
        filters.append(Article.source_id == source_id)
    _apply_display_language_filter(filters, language)
    if preset_config and not source_id:
        source_ids = _preset_source_ids(db, preset_config.get("source_usernames", []))
        scope_filter = _preset_scope_filter(source_ids, preset_config, topic)
        if scope_filter is not None:
            filters.append(scope_filter)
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
    if feed_mode == "top":
        filters.append(Article.importance_score >= TOP_SCORE_THRESHOLD)
        only_important = False
    elif feed_mode == "important":
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)
        only_important = False
    if only_important:
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)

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
    if preset_config:
        items = [article for article in items if _article_matches_preset(article, preset_config)]
    if feed_mode == "interesting" and not search_mode:
        items = [article for article in items if _interesting_article_score(article) >= 2.2]
    if preset_config and not search_mode and _should_backfill_preset(period, items, limit, topic, source_id):
        backfill_items = _fetch_preset_backfill_items(
            db=db,
            preset_config=preset_config,
            load_options=load_options,
            topic=topic,
            language=language,
            feed_mode=feed_mode,
            only_important=only_important,
            preset_min_importance=preset_min_importance,
            current_ids={article.id for article in items},
        )
        items = _merge_ranked_articles(items, backfill_items)
    if search_mode:
        items = [article for article in items if _article_matches_intent(article, intent)]
        items.sort(key=lambda article: _article_intent_score(article, intent), reverse=True)
    clusters = cluster_feed_items_fast(items) if search_mode else cluster_feed_items(items)
    if search_mode:
        clusters = [cluster for cluster in clusters if _cluster_matches_search(cluster, intent)]
        clusters.sort(key=lambda cluster: _cluster_search_score(cluster, intent), reverse=True)
    elif preset_config:
        clusters = _sort_clusters_fresh_first(clusters)
    elif feed_mode == "interesting":
        clusters = _sort_clusters_interesting_first(clusters)
    if remove_clickbait:
        clusters = [
            cluster
            for cluster in clusters
            if not is_clickbait(cluster[0].title, cluster[0].clean_text)
        ]
    if diversify:
        if not topic and not effective_instruction and not source_id and not preset_config:
            clusters = diversify_by_topic_and_source(clusters, max_per_topic=4, max_per_source=3)
        elif not source_id:
            clusters = diversify_by_source(clusters, max_per_source=8)
    profile_service = UserProfileService()
    personalization_reasons: dict[int, str] = {}
    if not source_id:
        clusters, personalization_reasons = profile_service.personalize_clusters(clusters)
    if preset_config and not search_mode:
        clusters = _sort_clusters_fresh_first(clusters)
    elif feed_mode == "interesting" and not search_mode:
        clusters = _sort_clusters_interesting_first(clusters)
    representatives = [cluster[0] for cluster in clusters]
    representatives = _dedupe_display_representatives(representatives)
    representatives = [article for article in representatives if _is_display_worthy_article(article)]
    user_filter_intent = parse_query_intent(instruction)
    ai_instruction = None if search_mode or not _has_filter_constraints(instruction, user_filter_intent) else instruction
    decisions = {}
    if ai_instruction:
        candidate_limit = min(len(representatives), max(offset + limit, 1))
        filtered_candidates, decisions = NewsFilterService().filter_articles(
            representatives[:candidate_limit],
            ai_instruction,
        )
        representatives = filtered_candidates
    cluster_by_id = {cluster[0].id: cluster for cluster in clusters}
    paged = representatives[offset : offset + limit]
    _attach_semantic_fallback_images(paged, representatives, db)
    response_payload = {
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
                ai_edit=ai_edit,
                db=db,
            )
            for article in paged
        ],
    }
    response_payload = jsonable_encoder(response_payload)
    if cache:
        cache.set(cache_key, response_payload, ttl_seconds=get_settings().service_cache_ttl_seconds)
    return response_payload


def _has_search_constraints(search: str | None, intent: QueryIntent) -> bool:
    if not search:
        return False
    return bool(intent.tokens or intent.topics)


def _has_filter_constraints(instruction: str | None, intent: QueryIntent) -> bool:
    if not instruction:
        return False
    return bool(intent.tokens or intent.topics)


def _feed_cache_key(**parts) -> str:
    parts = {"version": FEED_CACHE_VERSION, **parts}
    normalized = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"feed:{digest}"


def _should_backfill_preset(
    period: str,
    items: list[Article],
    limit: int,
    topic: str | None,
    source_id: int | None,
) -> bool:
    if period not in {"last_24h", "24h"}:
        return False
    if topic or source_id:
        return False
    target = min(max(15, limit), 30)
    return len(items) < target


def _fetch_preset_backfill_items(
    *,
    db: Session,
    preset_config: dict,
    load_options: list,
    topic: str | None,
    language: str | None,
    feed_mode: str,
    only_important: bool,
    preset_min_importance,
    current_ids: set[int],
) -> list[Article]:
    filters = [Article.status == "processed"]
    _exclude_telegram_sources(filters, None)
    if current_ids:
        filters.append(Article.id.not_in(current_ids))
    if topic:
        filters.append(Article.topic == topic)
    _apply_display_language_filter(filters, language)
    source_ids = _preset_source_ids(db, preset_config.get("source_usernames", []))
    scope_filter = _preset_scope_filter(source_ids, preset_config, topic)
    if scope_filter is not None:
        filters.append(scope_filter)
    _apply_period_filter(filters, "last_7d")
    if preset_min_importance is not None:
        filters.append(Article.importance_score >= float(preset_min_importance))
    elif only_important:
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)
    if feed_mode == "top":
        filters.append(Article.importance_score >= TOP_SCORE_THRESHOLD)
    elif feed_mode == "important":
        filters.append(Article.importance_score >= IMPORTANT_SCORE_THRESHOLD)

    items = db.scalars(
        select(Article)
        .options(*load_options)
        .where(and_(*filters))
        .order_by(Article.published_at.desc(), Article.final_score.desc())
        .limit(500)
    ).all()
    items = [article for article in items if _article_matches_preset(article, preset_config)]
    if feed_mode == "interesting":
        items = [article for article in items if _interesting_article_score(article) >= 2.2]
    return items


@router.get("/{article_id}", response_model=ArticleRead)
def get_article(
    article_id: int,
    summary_size: str = Query(default="medium", pattern="^(short|medium|detailed)$"),
    ai_edit: bool = False,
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
    return serialize_article(article, summary_size=summary_size, ai_edit=ai_edit, db=db)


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


def _sort_clusters_fresh_first(clusters: list[list[Article]]) -> list[list[Article]]:
    for cluster in clusters:
        cluster.sort(key=_fresh_article_key, reverse=True)
    return sorted(clusters, key=lambda cluster: _fresh_article_key(cluster[0]), reverse=True)


def _sort_clusters_interesting_first(clusters: list[list[Article]]) -> list[list[Article]]:
    for cluster in clusters:
        cluster.sort(key=_interesting_article_sort_key, reverse=True)
    return sorted(clusters, key=lambda cluster: _interesting_article_sort_key(cluster[0]), reverse=True)


def _fresh_article_key(article: Article) -> tuple[datetime, float, float]:
    published_at = article.published_at
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    return (
        published_at,
        float(article.final_score or 0),
        float(article.importance_score or 0),
    )


def _interesting_article_sort_key(article: Article) -> tuple[float, datetime, float]:
    published_at = article.published_at
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    return (
        _interesting_article_score(article),
        published_at,
        float(article.importance_score or 0),
    )


def _interesting_article_score(article: Article) -> float:
    text = normalize_for_hash(
        " ".join(
            str(part or "")
            for part in (
                article.title,
                article.summary,
                article.clean_text,
                article.keywords,
                article.entities,
            )
        )
    )
    topic = article.topic or ""
    score = 0.0
    markers = {
        "впервые": 1.4,
        "редк": 1.2,
        "необыч": 1.2,
        "уник": 1.1,
        "странн": 1.1,
        "загад": 1.0,
        "тайн": 1.0,
        "рекорд": 1.0,
        "обнаруж": 1.0,
        "нашли": 0.8,
        "откры": 0.9,
        "прорыв": 1.2,
        "эксперимент": 0.9,
        "космос": 0.9,
        "археолог": 0.9,
        "робот": 0.8,
        "искусственн": 0.8,
        "нейросет": 0.8,
        "стартап": 0.7,
        "утеч": 0.8,
        "скандал": 0.7,
        "запрет": 0.7,
        "спас": 0.6,
        "исчез": 0.8,
        "first": 1.0,
        "rare": 1.0,
        "unusual": 1.2,
        "strange": 1.0,
        "record": 0.9,
        "discovered": 1.0,
        "breakthrough": 1.2,
        "mystery": 1.0,
        "robot": 0.8,
        "startup": 0.7,
        "leak": 0.8,
    }
    for marker, weight in markers.items():
        if marker in text:
            score += weight
    if topic in {"science", "technology", "ai", "games", "culture", "startups"}:
        score += 0.5
    if (article.importance_score or 0) >= 45:
        score += 0.5
    if (article.importance_score or 0) >= 65:
        score += 0.35
    if is_clickbait(article.title, article.clean_text):
        score -= 0.8
    routine_markers = (
        "во что поиграть",
        "главные релизы",
        "лучшие",
        "подборк",
        "дайджест",
        "итоги недели",
        "что посмотреть",
        "куда сходить",
    )
    if any(marker in text for marker in routine_markers):
        score = min(score - 3.0, 1.0)
    return round(score, 2)


def _same_event(left: Article, right: Article) -> bool:
    if left.id == right.id:
        return True
    if left.dedup_cluster_id and left.dedup_cluster_id == right.dedup_cluster_id:
        return True
    left_terms = _event_terms(left)
    right_terms = _event_terms(right)
    if len(left_terms) < 3 or len(right_terms) < 3:
        return cosine_similarity(left.title, right.title) >= 0.78
    shared_terms = left_terms & right_terms
    overlap = len(shared_terms) / max(len(left_terms | right_terms), 1)
    if overlap >= 0.42:
        return True
    if len(shared_terms) < 2:
        return False
    title_similarity = cosine_similarity(left.title, right.title)
    if title_similarity >= 0.76:
        return True
    if title_similarity < 0.5 and overlap < 0.24:
        return False
    return news_similarity(left.title, left.clean_text, right.title, right.clean_text) > CLUSTER_SIMILARITY_THRESHOLD


def _attach_semantic_fallback_images(articles: list[Article], pool: list[Article], db: Session | None = None) -> None:
    missing = [article for article in articles if not direct_article_image_url(article)]
    if not missing:
        return
    if db is not None:
        pool = _expand_image_candidate_pool(db, missing, pool)
    image_candidates = [article for article in pool if direct_article_image_url(article)]
    if not image_candidates:
        return
    for article in missing:
        best = max(
            (
                (candidate, _image_similarity_score(article, candidate))
                for candidate in image_candidates
                if candidate.id != article.id
            ),
            key=lambda item: item[1],
            default=(None, 0.0),
        )
        candidate, score = best
        if candidate is not None and _is_acceptable_image_fallback(article, candidate, score):
            setattr(article, "_fallback_image_url", direct_article_image_url(candidate))


def _expand_image_candidate_pool(db: Session, missing: list[Article], pool: list[Article]) -> list[Article]:
    topics = sorted({article.topic for article in missing if article.topic})
    if not topics:
        return pool
    known_ids = {article.id for article in pool}
    extra = db.scalars(
        select(Article)
        .options(selectinload(Article.source), selectinload(Article.media_assets))
        .where(Article.status == "processed")
        .where(_non_telegram_article_filter())
        .where(Article.topic.in_(topics))
        .where(or_(Article.image_url.is_not(None), Article.selected_media_id.is_not(None)))
        .order_by(Article.final_score.desc(), Article.published_at.desc())
        .limit(800)
    ).all()
    return pool + [article for article in extra if article.id not in known_ids]


def _exclude_telegram_sources(filters: list, source_id: int | None) -> None:
    if source_id:
        return
    filters.append(_non_telegram_article_filter())


def _non_telegram_article_filter():
    return Article.source.has(Source.type != "telegram")


def _is_acceptable_image_fallback(article: Article, candidate: Article, score: float) -> bool:
    if article.dedup_cluster_id and article.dedup_cluster_id == candidate.dedup_cluster_id:
        return True
    if score >= 34:
        return True
    return bool(article.topic and article.topic == candidate.topic and score >= 22)


def _image_similarity_score(article: Article, candidate: Article) -> float:
    score = 0.0
    if article.dedup_cluster_id and article.dedup_cluster_id == candidate.dedup_cluster_id:
        score += 90
    if (article.topic or "") and article.topic == candidate.topic:
        score += 24

    article_terms = _event_terms(article)
    candidate_terms = _event_terms(candidate)
    if article_terms and candidate_terms:
        overlap = len(article_terms & candidate_terms) / max(len(article_terms | candidate_terms), 1)
        score += overlap * 80

    title_similarity = cosine_similarity(article.title, candidate.title)
    score += title_similarity * 32
    if news_similarity(article.title, article.summary, candidate.title, candidate.summary) > 0.58:
        score += 28
    return score


def _event_terms(article: Article) -> set[str]:
    cached = getattr(article, "_event_terms_cache", None)
    if cached is not None:
        return cached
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
    _text, words = _event_text_words(article)
    terms = {word for word in words if len(word) >= 5 and word not in stop_words}
    setattr(article, "_event_terms_cache", terms)
    return terms


def _event_text_words(article: Article) -> tuple[str, set[str]]:
    cached = getattr(article, "_event_text_words_cache", None)
    if cached is not None:
        return cached
    text = normalize_for_hash(f"{article.title} {article.summary}")
    words = set(text.split())
    cached = (text, words)
    setattr(article, "_event_text_words_cache", cached)
    return cached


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


def _preset_scope_filter(source_ids: list[int], preset_config: dict, topic: str | None):
    topics = preset_config.get("topics") or []
    clauses = []
    if source_ids:
        clauses.append(Article.source_id.in_(source_ids))
    if topics and not topic:
        clauses.append(Article.topic.in_(topics))
    if not clauses:
        return None
    return or_(*clauses)


def _article_matches_preset(article: Article, preset_config: dict) -> bool:
    topics = set(preset_config.get("topics") or [])
    if not topics:
        return True
    return (article.topic or "") in topics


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
    aliases = set(TOKEN_ALIASES.get(token, set()))
    aliases.update(aliases_for_token(token))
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
    return len(token) <= 4 and any("\u0430" <= char <= "\u044f" or char == "\u0451" for char in token)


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


def _apply_display_language_filter(filters: list, language: str | None) -> None:
    if language:
        filters.append(Article.language == language)
        return
    filters.append(or_(Article.language.is_(None), Article.language == "", Article.language == "ru"))
