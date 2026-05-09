from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.microservices.fanout_service import _process_message
from app.platform.message_queue import fanout_queue


async def main_async() -> None:
    settings = get_settings()
    interval = max(settings.background_process_interval_seconds, 5)
    while True:
        queue = fanout_queue()
        message = queue.pop()
        if message is None:
            await asyncio.sleep(interval)
            continue
        result = _process_message(message)
        queue.ack(message, result)
        print(
            json.dumps(
                {"fanout_worker": "ok", "message_id": message.id, "result": result, "queue_size": queue.size()},
                ensure_ascii=False,
                default=str,
            ),
            flush=True,
        )


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
