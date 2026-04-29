from __future__ import annotations

import json
import re

from app.utils.text_utils import normalize_for_hash


STOP_WORDS = {
    "а", "без", "бы", "был", "была", "были", "в", "во", "все", "для", "до", "его", "ее",
    "из", "или", "как", "ко", "к", "на", "над", "не", "но", "о", "об", "от", "по", "под",
    "при", "про", "с", "со", "так", "то", "у", "что", "это", "этот", "эта", "эти", "за",
    "новости", "новость", "сегодня", "вчера", "последние", "свежие", "найди", "покажи",
    "произошло", "происходит", "случилось", "сфере", "сфера",
    "the", "and", "for", "with", "from", "about", "news", "latest", "show", "find", "what",
    "happened", "happens",
}


def build_search_vector(*parts: str | None) -> str:
    text = " ".join(part for part in parts if part)
    return normalize_for_hash(text)


def extract_keywords(text: str, limit: int = 30) -> str:
    counts: dict[str, int] = {}
    for token in normalize_for_hash(text).split():
        if len(token) < 3 or token in STOP_WORDS:
            continue
        counts[token] = counts.get(token, 0) + 1
    ranked = sorted(counts, key=lambda token: (counts[token], len(token)), reverse=True)
    return json.dumps(ranked[:limit], ensure_ascii=False)


def extract_entities(text: str, limit: int = 24) -> str:
    entities: list[str] = []
    for match in re.finditer(r"\b(?:[A-ZА-ЯЁ][\wА-Яа-яЁё-]{2,})(?:\s+[A-ZА-ЯЁ][\wА-Яа-яЁё-]{2,}){0,3}", text or ""):
        value = match.group(0).strip()
        normalized = normalize_for_hash(value)
        if len(normalized) < 3 or normalized in entities:
            continue
        entities.append(normalized)
        if len(entities) >= limit:
            break
    return json.dumps(entities, ensure_ascii=False)
