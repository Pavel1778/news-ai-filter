from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class UserProfile:
    topics: list[str] = field(default_factory=list)
    language: str | None = None
    only_important: bool = False
    summary_length: str = "short"

