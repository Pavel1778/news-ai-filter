from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from functools import lru_cache

from app.models.news import Article
from app.search.alias_expander import expand_query_aliases, expand_terms
from app.search.indexing import STOP_WORDS
from app.search.query_normalizer import normalize_query_text
from app.utils.text_utils import normalize_for_hash


ALLOWED_SHORT_WORDS = {"ai", "ии", "ml", "vr", "ar", "btc", "it", "cs", "кс", "ps"}

STRICT_ENTITY_TERMS = {
    "\u0446\u0441\u043a\u0430",
    "\u0441\u043f\u0430\u0440\u0442\u0430\u043a",
    "\u0437\u0435\u043d\u0438\u0442",
    "\u0434\u0438\u043d\u0430\u043c\u043e",
    "\u043a\u0440\u0430\u0441\u043d\u043e\u0434\u0430\u0440",
    "\u043b\u043e\u043a\u043e\u043c\u043e\u0442\u0438\u0432",
    "\u0430\u043a\u0440\u043e\u043d",
    "\u0440\u043e\u0441\u0442\u043e\u0432",
    "\u0431\u0430\u0440\u0441\u0435\u043b\u043e\u043d\u0430",
    "\u0440\u0435\u0430\u043b",
    "\u043f\u0441\u0436",
}

CONCEPTS: dict[str, set[str]] = {
    "ai": {
        "ai",
        "artificial intelligence",
        "machine learning",
        "neural",
        "neural network",
        "openai",
        "chatgpt",
        "llm",
        "gpt",
        "ии",
        "искусственный интеллект",
        "нейросеть",
        "нейросети",
        "нейронная сеть",
        "машинное обучение",
    },
    "crypto": {
        "bitcoin",
        "btc",
        "crypto",
        "cryptocurrency",
        "blockchain",
        "ethereum",
        "биткоин",
        "биткоина",
        "крипто",
        "криптовалюта",
        "блокчейн",
        "эфириум",
    },
    "sanctions": {
        "sanctions",
        "restrictions",
        "санкции",
        "санкций",
        "санкционный",
        "ограничения",
        "запрет",
    },
    "startups": {
        "startup",
        "startups",
        "venture",
        "funding",
        "investment",
        "стартап",
        "стартапы",
        "венчур",
        "инвестиции",
        "раунд",
    },
    "games": {
        "esports",
        "cybersport",
        "gaming",
        "dota",
        "cs2",
        "counter strike",
        "valorant",
        "steam",
        "playstation",
        "xbox",
        "киберспорт",
        "киберспортивный",
        "игры",
        "игровой",
    },
    "business": {
        "business",
        "company",
        "companies",
        "market",
        "markets",
        "stocks",
        "бизнес",
        "компания",
        "компании",
        "рынок",
        "акции",
    },
    "politics": {
        "government",
        "election",
        "minister",
        "parliament",
        "policy",
        "власти",
        "правительство",
        "выборы",
        "министр",
        "госдума",
    },
    "science": {
        "science",
        "space",
        "research",
        "medicine",
        "исследование",
        "наука",
        "космос",
        "медицина",
    },
}

TOPIC_CONCEPTS = {
    "ai": {"ai", "technology"},
    "crypto": {"crypto", "business"},
    "sanctions": {"politics", "business", "world"},
    "startups": {"startups", "business", "technology"},
    "games": {"games"},
    "business": {"business"},
    "politics": {"politics", "world"},
    "science": {"science", "technology"},
}

CONCEPT_STRONG_ALIASES: dict[str, set[str]] = {
    "ai": {"ai", "ии", "openai", "chatgpt", "gpt", "llm", "нейросеть", "нейросети"},
    "crypto": {"bitcoin", "btc", "биткоин", "крипто", "криптовалюта", "ethereum", "эфириум"},
    "sanctions": {"санкции", "санкций", "санкционный", "sanctions", "restrictions"},
    "startups": {"startup", "startups", "стартап", "стартапы", "венчур", "инвестиции"},
    "games": {"esports", "cybersport", "dota", "cs2", "valorant", "киберспорт", "киберспортивный"},
}


@dataclass(frozen=True)
class HybridSearchQuery:
    raw: str
    normalized: str
    tokens: list[str]
    concepts: set[str]
    expanded_terms: set[str]

    @property
    def has_signal(self) -> bool:
        return bool(self.tokens or self.concepts)


@dataclass(frozen=True)
class SearchMatch:
    article: Article
    score: float
    matched_reason: str


def parse_hybrid_query(q: str | None) -> HybridSearchQuery:
    raw = " ".join((q or "").strip().split())
    normalized = normalize_query_text(raw)
    tokens: list[str] = []
    for token in _query_tokens(normalized):
        if token in STOP_WORDS:
            continue
        if len(token) < 3 and token not in ALLOWED_SHORT_WORDS:
            continue
        if token not in tokens:
            tokens.append(token)
    concepts = _concepts_for_text(normalized)
    expanded = expand_terms(set(tokens), normalized)
    for concept in concepts:
        expanded.update(_normalized_concept_terms(concept))
    return HybridSearchQuery(raw=raw, normalized=normalized, tokens=tokens[:14], concepts=concepts, expanded_terms=expanded)


def _query_tokens(normalized: str) -> list[str]:
    tokens: list[str] = []
    for token in normalized.split():
        parts = [part for part in re.split(r"[-_\u2010-\u2015]+", token) if part]
        if len(parts) > 1:
            tokens.extend(parts)
        tokens.append(token)
    return tokens


def rank_articles(articles: list[Article], query: HybridSearchQuery) -> list[Article]:
    if not query.raw:
        ranked = sorted(
            articles,
            key=lambda article: (
                article.final_score or 0,
                article.importance_score or 0,
                article.published_at or datetime.min.replace(tzinfo=UTC),
            ),
            reverse=True,
        )
        for article in ranked:
            setattr(article, "_search_relevance_score", article.relevance_score or article.final_score or 0)
            setattr(article, "_matched_reason", None)
        return ranked

    if not query.has_signal:
        return []

    matches: list[SearchMatch] = []
    for article in articles:
        match = score_article(article, query)
        if match and _passes_relevance_gate(match, query):
            matches.append(match)

    matches.sort(
        key=lambda item: (
            item.score,
            item.article.importance_score or 0,
            item.article.final_score or 0,
            item.article.published_at or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )
    ranked = [match.article for match in matches]
    for match in matches:
        setattr(match.article, "_search_relevance_score", round(match.score, 3))
        setattr(match.article, "_matched_reason", match.matched_reason)
    return ranked


def candidate_terms(query: HybridSearchQuery) -> list[str]:
    if not query.has_signal:
        return []
    terms = set(query.tokens)
    terms.update(query.expanded_terms)
    for concept in query.concepts:
        terms.update(_query_concept_terms(concept, query))
    for term in list(terms):
        stem = _rough_stem(term)
        if stem:
            terms.add(stem)
    return sorted(
        {
            term
            for term in terms
            if term and term not in STOP_WORDS and (len(term) >= 3 or term in ALLOWED_SHORT_WORDS)
        },
        key=lambda item: (-len(item), item),
    )[:48]


def score_article(article: Article, query: HybridSearchQuery) -> SearchMatch | None:
    source_text = ""
    if article.source:
        source_text = " ".join(part for part in (article.source.name, article.source.title, article.source.username) if part)
    fields = {
        "title": normalize_for_hash(article.title),
        "summary": normalize_for_hash(article.summary),
        "clean_text": normalize_for_hash(article.clean_text),
        "topic": normalize_for_hash(article.topic),
        "source": normalize_for_hash(source_text),
        "keywords": _json_text(article.keywords),
        "entities": _json_text(article.entities),
        "search_vector": article.search_vector or "",
    }
    full_text = " ".join(value for value in fields.values() if value)
    score = 0.0
    reason = ""

    if query.normalized and query.normalized in fields["title"]:
        score += 160
        reason = "Совпадение в заголовке"
    elif query.normalized and query.normalized in fields["summary"]:
        score += 95
        reason = "Смысловое совпадение с кратким описанием"
    elif query.normalized and len(query.normalized) >= 8 and query.normalized in fields["clean_text"]:
        score += 55
        reason = "Похожая новость по содержанию"

    exact_title = _matched_terms(query.expanded_terms, fields["title"])
    exact_summary = _matched_terms(query.expanded_terms, fields["summary"])
    exact_text = _matched_terms(query.expanded_terms, fields["clean_text"])
    exact_topic_source = _matched_terms(query.expanded_terms, f"{fields['topic']} {fields['source']}")
    exact_keywords = _matched_terms(query.expanded_terms, f"{fields['keywords']} {fields['entities']}")

    score += len(exact_title) * 34
    score += len(exact_summary) * 24
    score += len(exact_text) * 14
    score += len(exact_topic_source) * 8
    score += len(exact_keywords) * 26

    fuzzy_title = _fuzzy_matches(query.tokens, fields["title"])
    fuzzy_summary = _fuzzy_matches(query.tokens, fields["summary"])
    fuzzy_text = _fuzzy_matches(query.tokens, fields["clean_text"], max_words=420)
    score += fuzzy_title * 10
    score += fuzzy_summary * 7
    score += fuzzy_text * 4

    concept_score, concept_reason = _concept_score(article, query, fields, full_text)
    score += concept_score
    score += _embedding_score(query, article) * 100

    if not reason:
        if exact_title or fuzzy_title:
            reason = "Совпадение в заголовке"
        elif fuzzy_summary:
            reason = "\u041d\u0430\u0439\u0434\u0435\u043d\u043e \u043f\u043e \u0441\u043c\u044b\u0441\u043b\u0443 \u0437\u0430\u043f\u0440\u043e\u0441\u0430"
        elif concept_reason:
            reason = concept_reason
        elif exact_summary:
            reason = "Найдено по смыслу запроса"
        elif exact_text:
            reason = "Похожая новость по содержанию"
        elif fuzzy_text:
            reason = "\u041f\u043e\u0445\u043e\u0436\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u043f\u043e \u0441\u043e\u0434\u0435\u0440\u0436\u0430\u043d\u0438\u044e"
        elif exact_topic_source:
            reason = "Совпадение по теме"

    if not reason:
        return None

    freshness = _freshness_score(article)
    importance = min(float(article.importance_score or article.final_score or 0), 100.0) / 20.0
    final_score = score + freshness + importance
    return SearchMatch(article=article, score=final_score, matched_reason=reason)


def _passes_relevance_gate(match: SearchMatch, query: HybridSearchQuery) -> bool:
    mandatory_terms = _mandatory_query_terms(query)
    if mandatory_terms and not _article_contains_all_terms(match.article, mandatory_terms):
        return False
    if query.concepts:
        if not _article_has_query_concept(match.article, query):
            return query.normalized in normalize_for_hash(match.article.title)
        return match.score >= 55
    if match.score >= 42:
        return True
    if _looks_like_place_query(query):
        return match.score >= 24
    if len(query.tokens) == 1:
        return match.score >= 14
    useful_terms = [token for token in query.tokens if token not in STOP_WORDS]
    return bool(useful_terms) and match.score >= max(32, min(56, len(useful_terms) * 16))


def _mandatory_query_terms(query: HybridSearchQuery) -> set[str]:
    entity_terms = {token for token in query.tokens if token in STRICT_ENTITY_TERMS}
    return entity_terms if len(entity_terms) >= 2 else set()


def _article_contains_all_terms(article: Article, terms: set[str]) -> bool:
    source_text = ""
    if article.source:
        source_text = " ".join(part for part in (article.source.name, article.source.title, article.source.username) if part)
    text = normalize_for_hash(
        " ".join(
            part
            for part in (
                article.title,
                article.summary,
                article.clean_text,
                article.keywords,
                article.entities,
                source_text,
            )
            if part
        )
    )
    words = set(text.split())
    return all(term in words or (len(term) >= 5 and term in text) for term in terms)


def _looks_like_place_query(query: HybridSearchQuery) -> bool:
    if len(query.tokens) > 4:
        return False
    return any("-" in token for token in query.tokens) or any(
        token.endswith(("ск", "ово", "ево", "ино", "бург", "град", "дону")) for token in query.tokens
    )


def _article_has_query_concept(article: Article, query: HybridSearchQuery) -> bool:
    topic = (article.topic or "").lower()
    source_text = ""
    if article.source:
        source_text = " ".join(part for part in (article.source.name, article.source.title, article.source.username) if part)
    text = normalize_for_hash(
        " ".join(
            part
            for part in (
                article.title,
                article.summary,
                article.clean_text,
                article.keywords,
                article.entities,
                source_text,
            )
            if part
        )
    )
    for concept in query.concepts:
        specific_terms = _query_specific_terms(concept, query)
        if specific_terms:
            if _matched_terms(specific_terms, text):
                return True
            continue
        if topic in TOPIC_CONCEPTS.get(concept, set()):
            return True
        if _matched_terms(_query_concept_terms(concept, query), text):
            return True
    return False


def _query_specific_terms(concept: str, query: HybridSearchQuery) -> set[str]:
    if concept != "games":
        return set()
    generic = {
        "game",
        "games",
        "gaming",
        "игра",
        "игры",
        "игровой",
        "esports",
        "cybersport",
        "news",
        "новости",
    }
    terms = set(query.tokens) | expand_query_aliases(query.normalized)
    return {
        term
        for term in terms
        if term
        and term not in generic
        and term not in STOP_WORDS
    }


def _query_concept_terms(concept: str, query: HybridSearchQuery) -> set[str]:
    anchors: set[str] = set()
    query_words = set(query.normalized.split())
    query_stems = {_rough_stem(token) for token in query_words}
    for term in _normalized_concept_terms(concept):
        term_words = set(term.split())
        if " " in term:
            if term in query.normalized:
                anchors.add(term)
                anchors.update(term_words)
        else:
            term_stem = _rough_stem(term)
            if term in query_words or (term_stem and term_stem in query_stems):
                anchors.add(term)
    anchors.update(normalize_for_hash(term) for term in CONCEPT_STRONG_ALIASES.get(concept, set()))
    return anchors or _normalized_concept_terms(concept)


def _concept_score(
    article: Article,
    query: HybridSearchQuery,
    fields: dict[str, str],
    full_text: str,
) -> tuple[float, str]:
    score = 0.0
    matched = False
    topic = (article.topic or "").lower()
    for concept in query.concepts:
        concept_terms = _normalized_concept_terms(concept)
        topic_match = topic in TOPIC_CONCEPTS.get(concept, set())
        title_summary_match = bool(_matched_terms(concept_terms, f"{fields['title']} {fields['summary']}"))
        full_text_match = bool(_matched_terms(concept_terms, full_text))
        if topic_match:
            score += 8
        if title_summary_match:
            score += 44
            matched = True
        elif full_text_match:
            score += 24
            matched = True
    return (score, "Найдено по смыслу запроса" if matched else "")


def _concepts_for_text(text: str) -> set[str]:
    concepts: set[str] = set()
    normalized = normalize_for_hash(text)
    words = set(normalized.split())
    for concept, terms in CONCEPTS.items():
        for term in terms:
            normalized_term = normalize_for_hash(term)
            if " " in normalized_term:
                if normalized_term in normalized:
                    concepts.add(concept)
                    break
            elif normalized_term in words:
                concepts.add(concept)
                break
    return concepts


def _normalized_concept_terms(concept: str) -> set[str]:
    terms = set()
    for term in CONCEPTS.get(concept, set()):
        normalized = normalize_for_hash(term)
        if normalized:
            terms.add(normalized)
            terms.update(normalized.split())
    return {term for term in terms if term and term not in STOP_WORDS}


def _matched_terms(terms: set[str], text: str) -> set[str]:
    if not terms or not text:
        return set()
    words = set(text.split())
    matched = set()
    for term in terms:
        if not term or term in STOP_WORDS:
            continue
        if " " in term:
            if term in text:
                matched.add(term)
            continue
        if term in words or (len(term) >= 5 and term in text):
            matched.add(term)
            continue
        stem = _rough_stem(term)
        if stem and any(word.startswith(stem) for word in words):
            matched.add(term)
    return matched


def _fuzzy_matches(tokens: list[str], text: str, *, max_words: int | None = None) -> int:
    if not tokens or not text:
        return 0
    raw_words = text.split()
    if max_words:
        raw_words = raw_words[:max_words]
    words = set(raw_words)
    word_forms = set(words)
    for word in words:
        stem = _rough_stem(word)
        if stem:
            word_forms.add(stem)
    count = 0
    for token in tokens:
        if len(token) < 4:
            continue
        compact_token = _collapse_repeated_chars(token)
        token_forms = {token, compact_token}
        stem = _rough_stem(token)
        if stem and any(word.startswith(stem) for word in words):
            count += 1
            continue
        compact_stem = _rough_stem(compact_token)
        if compact_stem and any(_collapse_repeated_chars(word).startswith(compact_stem) for word in words):
            count += 1
            continue
        fuzzy_candidates = _fuzzy_word_candidates(token, word_forms)
        if any(_small_fuzzy_token_match(form, word) for form in token_forms for word in fuzzy_candidates):
            count += 1
            continue
        threshold = 0.78 if len(token) <= 5 else 0.84
        if any(
            SequenceMatcher(None, form, word).ratio() >= threshold
            for form in token_forms
            for word in fuzzy_candidates
        ):
            count += 1
    return count


def _fuzzy_word_candidates(token: str, words: set[str]) -> list[str]:
    if not token:
        return []
    first = token[0]
    compact = _collapse_repeated_chars(token)
    compact_first = compact[0] if compact else first
    candidates = [
        word
        for word in words
        if word
        and abs(len(word) - len(token)) <= 2
        and (word[0] == first or word[0] == compact_first)
    ]
    if candidates:
        return candidates[:80]
    return [word for word in words if word and abs(len(word) - len(token)) <= 1][:40]


@lru_cache(maxsize=50000)
def _collapse_repeated_chars(token: str) -> str:
    if len(token) < 4:
        return token
    compact = [token[0]]
    for char in token[1:]:
        if char != compact[-1]:
            compact.append(char)
    return "".join(compact)


def _small_fuzzy_token_match(left: str, right: str) -> bool:
    if left == right:
        return True
    if abs(len(left) - len(right)) > 2:
        return False
    if len(left) == len(right):
        for index in range(len(left) - 1):
            if left[:index] + left[index + 1] + left[index] + left[index + 2 :] == right:
                return True
    max_distance = 1 if max(len(left), len(right)) <= 5 else 2
    return _bounded_levenshtein(left, right, max_distance) <= max_distance


def _bounded_levenshtein(left: str, right: str, max_distance: int) -> int:
    if abs(len(left) - len(right)) > max_distance:
        return max_distance + 1
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, 1):
        current = [left_index]
        best_row = current[0]
        for right_index, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            current.append(
                min(
                    previous[right_index] + 1,
                    current[right_index - 1] + 1,
                    previous[right_index - 1] + cost,
                )
            )
            best_row = min(best_row, current[-1])
        if best_row > max_distance:
            return max_distance + 1
        previous = current
    return previous[-1]


@lru_cache(maxsize=50000)
def _rough_stem(token: str) -> str:
    endings = (
        "иями",
        "ями",
        "ами",
        "ого",
        "ему",
        "ыми",
        "ими",
        "иях",
        "ах",
        "ях",
        "ом",
        "ем",
        "ой",
        "ый",
        "ий",
        "ая",
        "ое",
        "ые",
        "их",
        "ых",
        "tion",
        "ing",
        "ies",
        "ed",
        "s",
        "а",
        "е",
        "у",
        "ы",
        "и",
    )
    for ending in endings:
        if token.endswith(ending) and len(token) - len(ending) >= 4:
            return token[: -len(ending)]
    return token if len(token) >= 5 else ""


def _json_text(value: str | None) -> str:
    if not value:
        return ""
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return normalize_for_hash(value)
    if isinstance(parsed, list):
        return normalize_for_hash(" ".join(str(item) for item in parsed))
    return normalize_for_hash(str(parsed))


def _freshness_score(article: Article) -> float:
    if not article.published_at:
        return 0.0
    published_at = article.published_at
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    age_hours = max((datetime.now(tz=UTC) - published_at.astimezone(UTC)).total_seconds() / 3600, 0)
    if age_hours <= 24:
        return 8.0
    if age_hours <= 72:
        return 4.0
    if age_hours <= 168:
        return 2.0
    return 0.0


def _embedding_score(query: HybridSearchQuery, article: Article) -> float:
    # Architecture hook for future vector search. When embeddings are stored as
    # normalized vectors, this function can return cosine similarity and the
    # caller will blend it into the same relevance score.
    if not getattr(article, "embedding", None):
        return 0.0
    return 0.0
