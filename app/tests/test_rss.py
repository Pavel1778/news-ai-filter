from __future__ import annotations

import unittest

from app.ingestion.rss.rss_client import parse_image_dimensions
from app.ingestion.rss.rss_pipeline import RSSPipeline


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


if __name__ == "__main__":
    unittest.main()
