from __future__ import annotations


class EmbeddingClient:
    """Placeholder boundary for future embedding search."""

    def is_available(self) -> bool:
        return False

    async def embed(self, text: str) -> list[float]:
        raise RuntimeError("Embedding client is not configured for this MVP")

