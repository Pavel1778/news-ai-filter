from __future__ import annotations

import asyncio
import json

from app.api.routes.parser import ParserRunRequest, run_parser
from app.config import get_settings
from app.db.session import SessionLocal


async def _run_once(period: str) -> dict:
    with SessionLocal() as db:
        return await run_parser(ParserRunRequest(period=period), db)


async def main_async() -> None:
    settings = get_settings()
    interval_seconds = max(settings.parser_schedule_minutes, 1) * 60
    await asyncio.sleep(10)
    while True:
        try:
            result = await _run_once(settings.parser_default_period)
            print(json.dumps({"scheduler": "ok", **result}, ensure_ascii=False, default=str), flush=True)
        except Exception as exc:
            print(json.dumps({"scheduler": "error", "error_type": exc.__class__.__name__, "error": str(exc)}, ensure_ascii=False), flush=True)
        await asyncio.sleep(interval_seconds)


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
