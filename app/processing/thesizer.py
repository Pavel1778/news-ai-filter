from __future__ import annotations

import re


def make_theses(text: str, limit: int = 4) -> list[str]:
    lines = [line.strip(" -•\t") for line in text.splitlines() if line.strip()]
    body = " ".join(lines[1:] if len(lines) > 1 else lines)
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", body) if part.strip()]
    theses: list[str] = []
    for sentence in sentences:
        cleaned = sentence.strip()
        if len(cleaned) < 18:
            continue
        theses.append(cleaned[:220])
        if len(theses) >= limit:
            break
    if not theses and lines:
        theses.append(lines[0][:220])
    return theses

