from __future__ import annotations

import unittest
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.ingestion.rss.rss_pipeline import RSSItem
from app.ingestion.rss.rss_client import parse_image_dimensions
from app.ingestion.rss.rss_pipeline import RSSPipeline
from app.ingestion.website_pipeline import WebsitePipeline
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401
from app.models.news import Article
from app.models.source import Source


def _session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _source(db, source_type: str = "rss") -> Source:
    item = Source(
        title="Test source",
        name="Test source",
        username=f"test_{source_type}",
        type=source_type,
        rss_url="https://example.com/rss" if source_type == "rss" else None,
        url="https://example.com" if source_type == "website" else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _stored_article(db, source_id: int, url: str, external_id: str | None = None) -> None:
    db.add(
        Article(
            source_id=source_id,
            external_id=external_id,
            title="Stored article",
            raw_text="Stored article body",
            clean_text="Stored article body",
            summary="Stored article body",
            language="en",
            topic="other",
            published_at=datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
            source_url=url,
            url=url,
            canonical_url=url,
            status="processed",
            text_hash=f"text-{external_id or url}",
        )
    )
    db.commit()


class RSSTest(unittest.TestCase):
    def test_rss_parser_extracts_item(self):
        xml = b"""<?xml version="1.0"?>
        <rss><channel><item>
          <title>Test news</title>
          <link>https://example.com/news/1</link>
          <description><![CDATA[<p>News body</p>]]></description>
          <pubDate>Sun, 26 Apr 2026 13:20:00 +0300</pubDate>
          <enclosure url="https://example.com/image.jpg" type="image/jpeg" />
        </item></channel></rss>"""
        pipeline = RSSPipeline.__new__(RSSPipeline)
        items = pipeline.parse_feed(xml)
        self.assertEqual(items[0].title, "Test news")
        self.assertEqual(items[0].media_urls, ["https://example.com/image.jpg"])

    def test_png_dimension_parser(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (800).to_bytes(4, "big") + (450).to_bytes(4, "big")
        self.assertEqual(parse_image_dimensions(png), (800, 450))

    def test_rss_pipeline_skips_existing_items_before_fetching_articles(self):
        db = _session()
        source = _source(db)
        _stored_article(db, source.id, "https://example.com/news/1", external_id="rss-1")
        pipeline = RSSPipeline(db)
        items = [
            RSSItem("rss-1", "Known", "https://example.com/news/1", "", datetime.now(tz=UTC), []),
            RSSItem("rss-2", "New", "https://example.com/news/2", "", datetime.now(tz=UTC), []),
        ]

        new_items, skipped = pipeline._split_new_items(source.id, items)

        self.assertEqual(skipped, 1)
        self.assertEqual([item.external_id for item in new_items], ["rss-2"])

    def test_website_pipeline_skips_existing_links_before_fetching_articles(self):
        db = _session()
        source = _source(db, "website")
        _stored_article(db, source.id, "https://example.com/news/1")
        pipeline = WebsitePipeline(db)

        new_links, skipped = pipeline._split_new_links(
            ["https://example.com/news/1", "https://example.com/news/2"]
        )

        self.assertEqual(skipped, 1)
        self.assertEqual(new_links, ["https://example.com/news/2"])


if __name__ == "__main__":
    unittest.main()
