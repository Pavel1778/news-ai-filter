from __future__ import annotations

from datetime import UTC, datetime

from app.api.routes.articles import _article_matches_intent
from app.models.news import Article
from app.search.query_intent import parse_query_intent


def article(title: str, text: str, topic: str) -> Article:
    return Article(
        source_id=1,
        telegram_message_id=1,
        telegram_channel_id=1,
        title=title,
        raw_text=text,
        clean_text=text,
        summary=text,
        language="ru",
        topic=topic,
        published_at=datetime.now(tz=UTC),
        status="processed",
        importance_score=50,
        relevance_score=50,
        final_score=50,
        text_hash="hash",
    )


def test_esports_query_is_not_broadened_to_all_sports():
    intent = parse_query_intent("новости киберспорт")

    assert intent.preset == "games"
    assert intent.topics == {"games"}
    assert intent.broad is False


def test_specific_search_requires_text_match_not_topic_only():
    intent = parse_query_intent("киберспорт")
    tennis = article("Теннисист выиграл турнир", "Большой матч завершился победой.", "sports")
    esports = article("Киберспорт: финал турнира", "Команда выиграла карту в Counter-Strike.", "games")
    dota = article("Dota roster changes", "Team signs a new player before the major.", "games")
    ordinary_strike = article("Deadly Israeli strikes hit region", "Politics update with anecdotal evidence.", "world")

    assert _article_matches_intent(tennis, intent) is False
    assert _article_matches_intent(esports, intent) is True
    assert _article_matches_intent(dota, intent) is True
    assert _article_matches_intent(ordinary_strike, intent) is False


def test_general_sport_query_can_still_use_sports_topic():
    intent = parse_query_intent("новости спорт")
    tennis = article("Теннисист выиграл турнир", "Большой матч завершился победой.", "sports")

    assert intent.preset == "sports"
    assert intent.broad is True
    assert _article_matches_intent(tennis, intent) is True
