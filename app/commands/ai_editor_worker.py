from __future__ import annotations

import argparse
import asyncio
import json

from app.ai.post_editor_worker import BackgroundPostEditor
from app.config import get_settings
from app.db.session import SessionLocal


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Warm AI-edited article presentation cache.")
    parser.add_argument("--once", action="store_true", help="Run one batch and exit.")
    parser.add_argument("--force", action="store_true", help="Run even when AI_POST_EDITOR_BACKGROUND_ENABLED=false.")
    parser.add_argument("--limit", type=int, default=None, help="Maximum edit variants per batch.")
    parser.add_argument("--summary-sizes", default=None, help="Comma-separated sizes: short,medium,detailed.")
    return parser


def _summary_sizes(value: str | None) -> list[str] | None:
    if not value:
        return None
    allowed = {"short", "medium", "detailed"}
    sizes = [item.strip() for item in value.split(",") if item.strip() in allowed]
    return sizes or None


async def main_async() -> None:
    args = _parser().parse_args()
    settings = get_settings()
    interval = max(settings.ai_post_editor_background_interval_seconds, 5)
    sizes = _summary_sizes(args.summary_sizes)
    while True:
        with SessionLocal() as db:
            result = BackgroundPostEditor(db).process_pending(
                limit=args.limit,
                summary_sizes=sizes,
                force=args.force,
            )
        print(json.dumps({"ai_editor_worker": "ok", **result}, ensure_ascii=False, default=str), flush=True)
        if args.once:
            return
        await asyncio.sleep(interval)


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
