from __future__ import annotations

import asyncio
import getpass
import os

from app.config import get_settings
from app.ingestion.parsers.telegram_parser import TelegramClientService


async def _login() -> None:
    if not os.getenv("TELEGRAM_PHONE"):
        os.environ["TELEGRAM_PHONE"] = input("Telegram phone: ").strip()
        get_settings.cache_clear()
    settings = get_settings()
    print(f"Telegram phone: {settings.masked_phone or 'not configured'}")
    service = TelegramClientService(settings)
    state = await service.start_auth()
    print(state.message)
    if state.authorized:
        return
    code = input("Telegram code: ").strip()
    password = getpass.getpass("2FA password, empty if none: ").strip() or None
    state = await service.confirm_auth(code=code, password=password)
    print(state.message)


def main() -> None:
    asyncio.run(_login())


if __name__ == "__main__":
    main()
