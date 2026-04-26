from __future__ import annotations

import unittest

from app.processing.cleaner import clean_text, extract_title
from app.processing.similarity import cosine_similarity, news_similarity


class PipelineTextTest(unittest.TestCase):
    def test_title_extraction_uses_first_meaningful_line(self):
        text = "\n\nOpenAI обновила модель\nПодробности и факты"
        self.assertEqual(extract_title(clean_text(text)), "OpenAI обновила модель")

    def test_cleaner_removes_links_and_ad_tail(self):
        cleaned = clean_text("Новость дня https://example.com\nПодписывайтесь на канал")
        self.assertEqual(cleaned, "Новость дня")

    def test_cleaner_removes_html_and_noise_blocks(self):
        cleaned = clean_text("<p>Market update</p><div>Advertisement</div><p>Company reported revenue growth.</p>")
        self.assertEqual(cleaned, "Market update\nCompany reported revenue growth.")

    def test_title_is_neutral_and_limited(self):
        title = extract_title("Shock!!! Company announces a very long neutral product update for customers today")
        self.assertLessEqual(len(title.split()), 12)
        self.assertNotIn("!!!", title)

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
