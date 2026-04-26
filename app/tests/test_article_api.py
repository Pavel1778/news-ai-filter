from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app.main import app


class ArticleApiTest(unittest.TestCase):
    def test_articles_endpoint_returns_feed_shape(self):
        with TestClient(app) as client:
            response = client.get("/articles?period=all")
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertIn("items", payload)
            self.assertIn("total", payload)

    def test_feed_presets_endpoint_contains_games(self):
        with TestClient(app) as client:
            response = client.get("/feed/presets")
            self.assertEqual(response.status_code, 200)
            keys = {item["key"] for item in response.json()["items"]}
            self.assertIn("games", keys)


if __name__ == "__main__":
    unittest.main()
