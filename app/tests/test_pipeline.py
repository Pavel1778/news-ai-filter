from __future__ import annotations

import unittest

from app.processing.cleaner import clean_text, extract_title, neutralize_title
from app.processing.news_quality import cleanup_news_text
from app.processing.similarity import cosine_similarity, news_similarity
from app.processing.summarizer import NewsSummarizer
from app.processing.thesizer import make_theses


class PipelineTextTest(unittest.TestCase):
    def test_title_extraction_uses_first_meaningful_line(self):
        text = "\n\nOpenAI обновила модель\nПодробности и факты"
        self.assertEqual(extract_title(clean_text(text)), "OpenAI обновила модель")

    def test_cleaner_removes_links_and_ad_tail(self):
        cleaned = clean_text("Новость дня https://example.com\nПодписывайтесь на канал")
        self.assertEqual(cleaned, "Новость дня")

    def test_cleaner_removes_source_domains_from_news_text(self):
        cleaned = clean_text("INTERFAX.RU Important market news today https://interfax.ru/news/1")
        self.assertEqual(cleaned, "Important market news today")
        self.assertEqual(neutralize_title("INTERFAX.RU Important market news today"), "Important market news today")

    def test_display_cleanup_removes_domains_from_existing_articles(self):
        cleaned = cleanup_news_text("Read this on INTERFAX.RU\nImportant market news today https://example.com/news")
        self.assertNotIn("INTERFAX.RU", cleaned)
        self.assertNotIn("http", cleaned)

    def test_display_cleanup_removes_embedded_site_service_text(self):
        text = (
            "\u041f\u043e\u0445\u043e\u0436\u0435, \u043e\u0434\u043d\u043e \u0438\u0437 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439 \u0432\u0430\u0448\u0435\u0433\u043e \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0430 \u0431\u043b\u043e\u043a\u0438\u0440\u0443\u0435\u0442 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0443 \u0432\u0438\u0434\u0435\u043e\u043f\u043b\u0435\u0435\u0440\u0430. "
            "\u0427\u0442\u043e\u0431\u044b \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0435\u0442\u044c \u044d\u0442\u043e\u0442 \u043a\u043e\u043d\u0442\u0435\u043d\u0442, \u0432\u0430\u043c \u043c\u043e\u0436\u0435\u0442 \u043f\u043e\u0442\u0440\u0435\u0431\u043e\u0432\u0430\u0442\u044c\u0441\u044f \u043e\u0442\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0435\u0433\u043e \u043d\u0430 \u044d\u0442\u043e\u043c \u0441\u0430\u0439\u0442\u0435. "
            "\u0412\u044b\u043f\u0443\u0449\u0435\u043d\u043e: 28.04.2026 - 22:18 \u0418\u0437\u043c\u0435\u043d\u0435\u043d\u043e: 28.04.2026 - 22:22 "
            "\u041e\u0410\u042d \u0432\u044b\u0439\u0434\u0443\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+."
        )
        cleaned = cleanup_news_text(text)
        self.assertNotIn("\u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439", cleaned)
        self.assertNotIn("\u0412\u044b\u043f\u0443\u0449\u0435\u043d\u043e", cleaned)
        self.assertIn("\u041e\u0410\u042d \u0432\u044b\u0439\u0434\u0443\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a", cleaned)

    def test_cleaner_removes_html_and_noise_blocks(self):
        cleaned = clean_text("<p>Market update</p><div>Advertisement</div><p>Company reported revenue growth.</p>")
        self.assertEqual(cleaned, "Market update\nCompany reported revenue growth.")

    def test_title_is_neutral_and_limited(self):
        title = extract_title("Shock!!! Company announces a very long neutral product update for customers today")
        self.assertLessEqual(len(title.split()), 12)
        self.assertNotIn("!!!", title)

    def test_theses_keep_measurement_abbreviations_together(self):
        text = (
            "В Туапсе собрано и вывезено 13,3 тыс. куб. м загрязненного грунта и мазута "
            "в рамках ликвидации последствий атак на нефтяные объекты в округе."
        )
        theses = make_theses(text, limit=2)
        self.assertEqual(len(theses), 1)
        self.assertIn("13,3 тыс. куб. м загрязненного грунта", theses[0])

    def test_theses_merge_broken_measurement_fragments(self):
        text = (
            "В Туапсе собрано и вывезено 13,3 тыс.\n"
            "м загрязненного грунта и мазута в рамках ликвидации последствий атак."
        )
        theses = make_theses(text, limit=4)
        self.assertEqual(len(theses), 1)
        self.assertIn("13,3 тыс. м загрязненного грунта", theses[0])

    def test_summary_keeps_measurement_abbreviations_together(self):
        text = (
            "В Туапсе собрано и вывезено 13,3 тыс. куб. м загрязненного грунта и мазута. "
            "Оперативный штаб сообщил о продолжении работ."
        )
        summary = NewsSummarizer().summarize(text, mode="short")
        self.assertIn("13,3 тыс. куб. м загрязненного грунта", summary)
        self.assertNotIn("тыс. м загрязненного", summary)

    def test_summary_chooses_important_context_from_body(self):
        text = (
            "Трамп увидел выгоду в конфликте с Ираном. "
            "США заключили сделки с Южной Кореей и Японией. "
            "По данным Yahoo Finance, президент США Дональд Трамп собрался надолго заблокировать Ормузский пролив, "
            "надеясь, что это вынудит Иран отказаться от ядерной программы. "
            "Трамп надеется, что зависимая от экспорта экономика Ирана рухнет раньше, чем рост цен на топливо, "
            "дефицит поставок и возобновившаяся инфляция нанесут ущерб американским потребителям и союзникам."
        )

        summary = NewsSummarizer().summarize(text, mode="short")

        self.assertIn("Ормузский пролив", summary)
        self.assertIn("ядерной программы", summary)
        self.assertNotIn("1.", summary)

    def test_summary_keeps_event_importance_and_next_step_without_labels(self):
        text = (
            "Правительство объявило о запуске новой программы поддержки промышленности. "
            "Это важно для рынка, потому что компании смогут быстрее заменить импортное оборудование. "
            "Заявки будут принимать с июня, а первые субсидии планируют выдать осенью."
        )

        summary = NewsSummarizer().summarize(text, mode="short")

        self.assertIn("запуске новой программы", summary)
        self.assertIn("компании смогут быстрее", summary)
        self.assertIn("Заявки будут принимать", summary)
        self.assertNotIn("Что произошло", summary)
        self.assertNotIn("Почему это важно", summary)
        self.assertNotIn("Что будет дальше", summary)

    def test_summary_removes_numbered_dump_format(self):
        text = "1. Облепиха содержит витамины. 2. Она улучшила показатели печени. 3. Полисахариды нормализуют обмен веществ."

        summary = NewsSummarizer().summarize(text, mode="short")

        self.assertNotIn("1.", summary)
        self.assertNotIn("2.", summary)
        self.assertFalse(summary.startswith("."))

    def test_cosine_similarity_detects_duplicates(self):
        left = "Central bank kept the key rate unchanged after the meeting"
        right = "The central bank kept key rate unchanged after meeting"
        self.assertGreater(cosine_similarity(left, right), 0.85)

    def test_news_similarity_detects_cluster_candidate(self):
        left = "Apple released new iPad\nApple released a new iPad model with updated chip."
        right = "Apple announces new iPad\nThe company announced a new iPad model with a faster chip."
        self.assertGreater(news_similarity("Apple released new iPad", left, "Apple announces new iPad", right), 0.75)


if __name__ == "__main__":
    unittest.main()
