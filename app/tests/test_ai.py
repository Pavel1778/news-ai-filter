from __future__ import annotations

import unittest

from app.processing.classifier import TopicClassifier
from app.ranking.scoring import final_score
from app.utils.time_utils import utc_now


class AiBoundariesTest(unittest.TestCase):
    def test_topic_classifier_detects_technology(self):
        topic = TopicClassifier().classify("Новый процессор и платформа улучшили работу устройств")
        self.assertEqual(topic, "technology")

    def test_topic_classifier_detects_ai(self):
        topic = TopicClassifier().classify("Новая модель ИИ улучшила обработку новостей")
        self.assertEqual(topic, "ai")

    def test_ranking_returns_positive_score(self):
        score = final_score(40, 12, utc_now(), 1000, 50, 5)
        self.assertGreater(score, 50)


if __name__ == "__main__":
    unittest.main()
