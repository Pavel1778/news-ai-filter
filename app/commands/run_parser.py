from __future__ import annotations

import argparse
import asyncio
import json

from app.api.routes.parser import ParserRunRequest, run_parser
from app.config import get_settings
from app.db.session import SessionLocal


async def _run(period: str, limit: int | None) -> dict:
    with SessionLocal() as db:
        return await run_parser(ParserRunRequest(period=period, limit=limit), db)


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Run PixelNews parser once.")
    parser.add_argument("--period", default=settings.parser_default_period)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    result = asyncio.run(_run(args.period, args.limit))
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
