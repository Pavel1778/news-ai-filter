# RSS Layer

RSS is now the active ingestion path while Telegram API access is postponed.

Default sources live in `app/ingestion/rss/rss_sources.py`:

- Lenta.ru
- Interfax
- RBC
- Kommersant
- BBC World

`Source.type` is `rss`; `Source.invite_link` stores the feed URL. The parser fetches feeds, normalizes items into `Article`, extracts image candidates from `enclosure`, `media:content`, and `media:thumbnail`, probes only the first bytes of remote images to detect dimensions, and then sends candidates into the existing media selector.
