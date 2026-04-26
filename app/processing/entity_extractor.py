from __future__ import annotations

import re


ENTITY_RE = re.compile(r"\b[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9-]{2,}(?:\s+[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё0-9-]{2,})?\b")


def extract_entities(text: str) -> list[str]:
    seen: set[str] = set()
    entities: list[str] = []
    for match in ENTITY_RE.finditer(text):
        entity = match.group(0).strip()
        if entity not in seen:
            seen.add(entity)
            entities.append(entity)
    return entities[:12]

