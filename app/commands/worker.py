from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.db.session import SessionLocal
from app.processing.background_worker import BackgroundArticleProcessor


async def main_async() -> None:
    settings = get_settings()
    interval = max(settings.background_process_interval_seconds, 5)
    batch_size = max(settings.background_process_batch_size, 1)
    while True:
        with SessionLocal() as db:
            result = await BackgroundArticleProcessor(db).process_pending(limit=batch_size)
        print(json.dumps({"worker": "ok", **result}, ensure_ascii=False, default=str), flush=True)
        await asyncio.sleep(interval)


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
