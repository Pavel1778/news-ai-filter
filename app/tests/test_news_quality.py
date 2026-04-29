from __future__ import annotations

from app.processing.news_quality import cleanup_news_text, is_newsworthy, reject_reason_for_text
from app.processing.summarizer import NewsSummarizer


def test_telegram_cleanup_removes_subscription_tail():
    text = """
    Компания X представила новый сервис для анализа новостей. Запуск начался сегодня в России.

    Подписывайтесь на наш канал
    Сайт без VPN | Telegram | WhatsApp | YouTube | Рассылка
    """

    cleaned = cleanup_news_text(text)

    assert "представила новый сервис" in cleaned
    assert "Подписывайтесь" not in cleaned
    assert "WhatsApp" not in cleaned


def test_cleanup_removes_rbc_app_tail_and_rejects_infographic_teaser():
    text = (
        "Атаки украинских дронов на российские регионы в ночь на 28 апреля — "
        "в инфографике РБК. ▪ Канал РБК в «Максе» ▪ Приложение РБК для iOS и Android"
    )

    cleaned = cleanup_news_text(text)

    assert "Канал РБК" not in cleaned
    assert "Приложение РБК" not in cleaned
    assert reject_reason_for_text(text) == "not_news"


def test_stream_announcement_is_rejected_as_not_news():
    text = "Стрим «Утренние новости» онлайн"

    assert reject_reason_for_text(text, views=10000, reactions=100) == "not_news"


def test_real_event_is_newsworthy():
    text = "Компания X объявила о запуске сервиса персональных новостей. Пользователи смогут получать краткую ленту по интересам."

    assert is_newsworthy(text)


def test_summary_keeps_main_context_not_only_tail():
    text = """
    Компания X объявила о запуске сервиса персональных новостей.
    Сервис будет учитывать интересы пользователя, дату публикации и надежность источника.
    Запуск начался сегодня в тестовом режиме.
    """

    summary = NewsSummarizer().summarize(text)

    assert "Компания X" in summary
    assert "интересы пользователя" in summary
