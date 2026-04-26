from __future__ import annotations

from typing import Protocol


class BaseParser(Protocol):
    async def run(self, limit: int | None = None) -> dict:
        pass
