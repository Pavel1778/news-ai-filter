from __future__ import annotations


MOJIBAKE_DIGRAPHS = (
    "Р°",
    "Р±",
    "РІ",
    "Рі",
    "Рґ",
    "Рµ",
    "Рё",
    "Р№",
    "Рє",
    "Р»",
    "Рј",
    "РЅ",
    "Рѕ",
    "Рї",
    "СЂ",
    "СЃ",
    "С‚",
    "Сѓ",
    "С„",
    "С…",
    "С†",
    "С‡",
    "С€",
    "С‰",
    "СЊ",
    "С‹",
    "СЌ",
    "СЋ",
    "СЏ",
    "Рђ",
    "Р‘",
    "Р’",
    "Р“",
    "Р”",
    "Р–",
    "Р—",
    "Р",
    "Рљ",
    "Р›",
    "Рњ",
    "Рќ",
    "Рџ",
    "Р ",
    "РЎ",
    "Рў",
    "РЈ",
    "РҐ",
    "Р¦",
    "Р§",
    "РЁ",
    "Р­",
    "Р®",
    "РЇ",
)

BAD_CHARS = set("ÐÑÂâðï�")


def repair_text(value: str | None) -> str:
    if not value:
        return value or ""
    best = value
    for _ in range(3):
        candidates = {best}
        for encoding in ("latin1", "cp1251"):
            try:
                candidates.add(best.encode(encoding).decode("utf-8"))
            except UnicodeError:
                pass
        try:
            candidates.add(_encode_cp1251_mojibake(best).decode("utf-8"))
        except UnicodeError:
            pass
        next_best = min(candidates, key=_badness)
        if _badness(next_best) >= _badness(best):
            break
        best = next_best
    return best


def looks_mojibake(value: str | None) -> bool:
    return bool(value) and _badness(value or "")[0] >= 2


def _badness(value: str) -> tuple[int, int]:
    bad = sum(1 for char in value if char in BAD_CHARS)
    bad += sum(1 for char in value if 0x80 <= ord(char) <= 0x9F)
    bad += sum(value.count(digraph) for digraph in MOJIBAKE_DIGRAPHS)
    cyrillic = sum(1 for char in value if "А" <= char <= "я" or char in {"ё", "Ё"})
    return bad, -cyrillic


def _encode_cp1251_mojibake(value: str) -> bytes:
    result = bytearray()
    for char in value:
        codepoint = ord(char)
        if codepoint <= 0xFF:
            result.append(codepoint)
        else:
            result.extend(char.encode("cp1251"))
    return bytes(result)
