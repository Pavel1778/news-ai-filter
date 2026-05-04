from __future__ import annotations

import re


_DOT_PLACEHOLDER = "\uE000"
_ABBREVIATIONS = (
    "тыс.",
    "млн.",
    "млрд.",
    "трлн.",
    "руб.",
    "коп.",
    "куб.",
    "кв.",
    "пог.",
    "см.",
    "мм.",
    "км.",
    "г.",
    "гг.",
    "в.",
    "вв.",
    "ул.",
    "д.",
    "стр.",
    "рис.",
    "табл.",
    "им.",
    "т.д.",
    "т.п.",
    "т.е.",
    "т.к.",
)
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-ZА-ЯЁ0-9\"'«(])")


def split_sentences(text: str) -> list[str]:
    protected = _protect_abbreviation_dots(text)
    parts = [
        _restore_abbreviation_dots(part).strip()
        for part in _SENTENCE_BOUNDARY_RE.split(protected)
        if part.strip()
    ]
    return parts


def _protect_abbreviation_dots(text: str) -> str:
    protected = text
    for abbreviation in _ABBREVIATIONS:
        protected = re.sub(
            re.escape(abbreviation),
            lambda match: match.group(0).replace(".", _DOT_PLACEHOLDER),
            protected,
            flags=re.IGNORECASE,
        )
    return protected


def _restore_abbreviation_dots(text: str) -> str:
    return text.replace(_DOT_PLACEHOLDER, ".")
