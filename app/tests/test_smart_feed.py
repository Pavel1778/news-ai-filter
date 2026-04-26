from __future__ import annotations

from datetime import UTC, datetime

from app.ai.news_filter import RuleBasedArticleFilter
from app.api.routes.articles import diversify_by_source, diversify_by_topic, diversify_by_topic_and_source
from app.models.news import Article
from app.processing.clickbait import is_clickbait
from app.processing.classifier import TopicClassifier
from app.processing.fact_checker import basic_fact_check
from app.processing.summarizer import NewsSummarizer
from app.processing.thesizer import make_theses


def article(title: str, text: str, topic: str = "technology") -> Article:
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


def test_make_theses_skips_title_line():
    result = make_theses("Заголовок\nПервый важный факт. Второй важный факт.")
    assert result[0] == "Первый важный факт."


def test_basic_fact_check_single_source():
    item = article("Новость", "Новость\nВедомство сообщило детали события.")
    result = basic_fact_check(item, [item])
    assert result.status == "single_source"
    assert result.confidence > 0.35


def test_rule_based_ai_filter_keeps_matching_instruction():
    item = article("Новая модель ИИ", "Новая модель ИИ улучшила фильтрацию новостей.")
    decision = RuleBasedArticleFilter().filter(item, "оставь новости про ИИ")
    assert decision.keep is True


def test_rule_based_ai_filter_drops_unmatched_instruction():
    item = article("Футбольный матч", "Команда выиграла матч.", topic="sports")
    decision = RuleBasedArticleFilter().filter(item, "оставь новости про банки")
    assert decision.keep is False


def test_rule_based_ai_filter_respects_negative_terms():
    item = article("Спортивная новость", "Футбол и спорт сегодня в центре внимания.", topic="sports")
    decision = RuleBasedArticleFilter().filter(item, "политика без спорта")
    assert decision.keep is False


def test_summary_size_changes_output_length():
    text = "Заголовок\nПервый важный факт. Второй важный факт. Третий важный факт."
    summarizer = NewsSummarizer()
    assert len(summarizer.summarize(text, mode="short")) < len(summarizer.summarize(text, mode="detailed"))


def test_clickbait_detector_flags_hype_title():
    assert is_clickbait("ШОК!! Вы не поверите, что произошло")


def test_classifier_does_not_match_short_ai_inside_words():
    assert TopicClassifier().classify("Движение восстановлено на улице") != "technology"


def test_diversify_by_topic_caps_default_feed_topics():
    clusters = []
    for index in range(5):
        item = article(f"Политика {index}", "Текст")
        item.id = index + 1
        item.topic = "politics"
        clusters.append([item])
    tech = article("Технологии", "ИИ")
    tech.id = 100
    tech.topic = "technology"
    clusters.append([tech])

    result = diversify_by_topic(clusters, max_per_topic=2)
    topics = [cluster[0].topic for cluster in result]
    assert topics.count("politics") == 2
    assert topics.count("technology") == 1


def test_diversify_by_source_caps_dominant_source_first():
    clusters = []
    for index in range(4):
        item = article(f"News {index}", "Text")
        item.id = index + 1
        item.source_id = 1
        clusters.append([item])
    second = article("Other source", "Text")
    second.id = 10
    second.source_id = 2
    clusters.append([second])

    result = diversify_by_source(clusters, max_per_source=2)
    first_sources = [cluster[0].source_id for cluster in result[:3]]
    assert first_sources.count(1) == 2
    assert 2 in first_sources


def test_diversify_by_topic_and_source_keeps_strict_source_cap():
    clusters = []
    for index in range(6):
        item = article(f"Politics {index}", "Text", topic="politics")
        item.id = index + 1
        item.source_id = 1
        clusters.append([item])
    for index in range(3):
        item = article(f"Tech {index}", "Text", topic="technology")
        item.id = 100 + index
        item.source_id = 2
        clusters.append([item])

    result = diversify_by_topic_and_source(clusters, max_per_topic=4, max_per_source=2)
    sources = [cluster[0].source_id for cluster in result]
    topics = [cluster[0].topic for cluster in result]
    assert sources.count(1) == 2
    assert sources.count(2) == 2
    assert topics.count("politics") == 2
