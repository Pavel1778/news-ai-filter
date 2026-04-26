from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Awaitable, Callable


class Scheduler:
    def __init__(self) -> None:
        self._tasks: list[asyncio.Task] = []

    def every(self, seconds: int, job: Callable[[], Awaitable[None]]) -> None:
        self._tasks.append(asyncio.create_task(self._loop(seconds, job)))

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with suppress(asyncio.CancelledError):
                await task

    async def _loop(self, seconds: int, job: Callable[[], Awaitable[None]]) -> None:
        while True:
            await asyncio.sleep(seconds)
            await job()
