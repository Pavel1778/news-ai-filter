from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal, init_db
from app.ingestion.loader import IngestionLoader


async def main() -> None:
    init_db()
    with SessionLocal() as db:
        stats = await IngestionLoader(db).run()
        print(stats)


if __name__ == "__main__":
    asyncio.run(main())
