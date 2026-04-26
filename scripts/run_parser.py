from __future__ import annotations

import asyncio

from app.db.session import SessionLocal
from app.services.parser_service import ParserService


async def main() -> None:
    with SessionLocal() as db:
        print(await ParserService(db).run())


if __name__ == "__main__":
    asyncio.run(main())
