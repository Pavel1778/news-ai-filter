from __future__ import annotations

import re
from functools import lru_cache

from app.utils.text_utils import normalize_for_hash


ALLOWED_ALIAS_SHORT_WORDS = {"cs", "cs2", "кс", "кс2", "gta", "гта", "cod", "wot", "lol"}


PHRASE_ALIAS_GROUPS = (
    ("dota", "dota 2", "\u0434\u043e\u0442\u0430", "\u0434\u043e\u0442\u0430 2"),
    ("counter strike", "counter strike 2", "counter-strike", "counter-strike 2", "cs", "cs2", "\u043a\u0441", "\u043a\u04412", "\u043a\u0430\u0443\u043d\u0442\u0435\u0440 \u0441\u0442\u0440\u0430\u0439\u043a"),
    ("grand theft auto", "gta", "gta 5", "gta 6", "\u0433\u0442\u0430", "\u0433\u0442\u0430 5", "\u0433\u0442\u0430 6"),
    ("call of duty", "cod", "\u043a\u043e\u043b \u043e\u0444 \u0434\u044c\u044e\u0442\u0438", "\u043a\u043e\u0434"),
    ("league of legends", "lol", "\u043b\u0438\u0433\u0430 \u043b\u0435\u0433\u0435\u043d\u0434"),
    ("world of tanks", "wot", "\u043c\u0438\u0440 \u0442\u0430\u043d\u043a\u043e\u0432", "\u0432\u043e\u0442"),
    ("minecraft", "\u043c\u0430\u0439\u043d\u043a\u0440\u0430\u0444\u0442"),
    ("roblox", "\u0440\u043e\u0431\u043b\u043e\u043a\u0441"),
    ("fortnite", "\u0444\u043e\u0440\u0442\u043d\u0430\u0439\u0442"),
    ("valorant", "\u0432\u0430\u043b\u043e\u0440\u0430\u043d\u0442"),
    ("pubg", "\u043f\u0430\u0431\u0433"),
    ("genshin impact", "genshin", "\u0433\u0435\u043d\u0448\u0438\u043d", "\u0433\u0435\u043d\u0448\u0438\u043d \u0438\u043c\u043f\u0430\u043a\u0442"),
    ("brawl stars", "\u0431\u0440\u0430\u0432\u043b \u0441\u0442\u0430\u0440\u0441"),
    ("mobile legends", "\u043c\u043e\u0431\u0430\u0439\u043b \u043b\u0435\u0433\u0435\u043d\u0434\u0441"),
    ("stalker", "s.t.a.l.k.e.r", "\u0441\u0442\u0430\u043b\u043a\u0435\u0440"),
    ("cyberpunk", "cyberpunk 2077", "\u043a\u0438\u0431\u0435\u0440\u043f\u0430\u043d\u043a", "\u043a\u0438\u0431\u0435\u0440\u043f\u0430\u043d\u043a 2077"),
    ("war thunder", "\u0432\u0430\u0440 \u0442\u0430\u043d\u0434\u0435\u0440"),
    ("steam", "\u0441\u0442\u0438\u043c"),
    ("playstation", "ps", "ps5", "\u043f\u043b\u0435\u0439\u0441\u0442\u0435\u0439\u0448\u0435\u043d", "\u043f\u0441", "\u043f\u04415"),
    ("xbox", "\u0438\u043a\u0441\u0431\u043e\u043a\u0441"),
    ("nintendo", "\u043d\u0438\u043d\u0442\u0435\u043d\u0434\u043e"),
    ("switch", "\u0441\u0432\u0438\u0442\u0447"),
    ("iphone", "\u0430\u0439\u0444\u043e\u043d"),
    ("ipad", "\u0430\u0439\u043f\u0430\u0434"),
    ("macbook", "\u043c\u0430\u043a\u0431\u0443\u043a"),
    ("android", "\u0430\u043d\u0434\u0440\u043e\u0438\u0434"),
    ("google", "\u0433\u0443\u0433\u043b"),
    ("microsoft", "\u043c\u0430\u0439\u043a\u0440\u043e\u0441\u043e\u0444\u0442"),
    ("openai", "open ai", "\u043e\u043f\u0435\u043d\u0430\u0438", "\u043e\u043f\u0435\u043d \u0430\u0438"),
)


LATIN_TO_CYRILLIC_CHUNKS = (
    ("shch", "\u0449"),
    ("yo", "\u0435"),
    ("yu", "\u044e"),
    ("ya", "\u044f"),
    ("zh", "\u0436"),
    ("kh", "\u0445"),
    ("ts", "\u0446"),
    ("ch", "\u0447"),
    ("sh", "\u0448"),
    ("ye", "\u0435"),
)

LATIN_TO_CYRILLIC_LETTERS = {
    "a": "\u0430",
    "b": "\u0431",
    "c": "\u043a",
    "d": "\u0434",
    "e": "\u0435",
    "f": "\u0444",
    "g": "\u0433",
    "h": "\u0445",
    "i": "\u0438",
    "j": "\u0434\u0436",
    "k": "\u043a",
    "l": "\u043b",
    "m": "\u043c",
    "n": "\u043d",
    "o": "\u043e",
    "p": "\u043f",
    "q": "\u043a",
    "r": "\u0440",
    "s": "\u0441",
    "t": "\u0442",
    "u": "\u0443",
    "v": "\u0432",
    "w": "\u0432",
    "x": "\u043a\u0441",
    "y": "\u0438",
    "z": "\u0437",
}

CYRILLIC_TO_LATIN_CHUNKS = (
    ("\u0449", "shch"),
    ("\u044e", "yu"),
    ("\u044f", "ya"),
    ("\u0436", "zh"),
    ("\u0445", "kh"),
    ("\u0446", "ts"),
    ("\u0447", "ch"),
    ("\u0448", "sh"),
    ("\u0451", "yo"),
)

CYRILLIC_TO_LATIN_LETTERS = {
    "\u0430": "a",
    "\u0431": "b",
    "\u0432": "v",
    "\u0433": "g",
    "\u0434": "d",
    "\u0435": "e",
    "\u0437": "z",
    "\u0438": "i",
    "\u0439": "y",
    "\u043a": "k",
    "\u043b": "l",
    "\u043c": "m",
    "\u043d": "n",
    "\u043e": "o",
    "\u043f": "p",
    "\u0440": "r",
    "\u0441": "s",
    "\u0442": "t",
    "\u0443": "u",
    "\u0444": "f",
    "\u044b": "y",
    "\u044d": "e",
}

LATIN_INITIAL_TO_CYRILLIC = {
    "a": "\u0430",
    "b": "\u0431",
    "c": "\u043a",
    "d": "\u0434",
    "e": "\u0435",
    "f": "\u0444",
    "g": "\u0433",
    "h": "\u0445",
    "i": "\u0438",
    "j": "\u0434\u0436",
    "k": "\u043a",
    "l": "\u043b",
    "m": "\u043c",
    "n": "\u043d",
    "o": "\u043e",
    "p": "\u043f",
    "q": "\u043a",
    "r": "\u0440",
    "s": "\u0441",
    "t": "\u0442",
    "u": "\u0443",
    "v": "\u0432",
    "w": "\u0432",
    "x": "\u0438\u043a\u0441",
    "y": "\u0438",
    "z": "\u0437",
}


def expand_query_aliases(text: str | None) -> set[str]:
    normalized = normalize_for_hash(text or "")
    aliases: set[str] = set()
    words = normalized.split()
    for token in words:
        aliases.update(aliases_for_token(token))
    aliases.update(_phrase_aliases_for_text(normalized))
    aliases.update(_acronym_aliases(normalized))
    return _clean_aliases(aliases)


def expand_terms(terms: set[str] | list[str], text: str | None = None) -> set[str]:
    expanded = {normalize_for_hash(term) for term in terms if term}
    if text:
        expanded.update(expand_query_aliases(text))
    for term in list(expanded):
        expanded.update(aliases_for_token(term))
    return _clean_aliases(expanded)


@lru_cache(maxsize=10000)
def aliases_for_token(token: str) -> frozenset[str]:
    normalized = normalize_for_hash(token)
    aliases = set(_ALIAS_BY_TERM.get(normalized, set()))
    aliases.update(_transliteration_aliases(normalized))
    return frozenset(_clean_aliases(aliases))


def _phrase_aliases_for_text(text: str) -> set[str]:
    aliases: set[str] = set()
    for term, group in _ALIAS_BY_TERM.items():
        if " " in term:
            if term in text:
                aliases.update(group)
        elif re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text):
            aliases.update(group)
    return aliases


def _acronym_aliases(text: str) -> set[str]:
    aliases: set[str] = set()
    words = [word for word in text.split() if word and not word.isdigit()]
    if len(words) < 2:
        return aliases
    trailing_number = _trailing_number(text)
    if all(_is_latin_word(word) for word in words[:4]):
        acronym = "".join(word[0] for word in words[:4])
        if len(acronym) >= 2:
            aliases.add(acronym)
            aliases.add(_latin_acronym_to_cyrillic(acronym))
            if trailing_number:
                aliases.add(f"{acronym}{trailing_number}")
                aliases.add(f"{_latin_acronym_to_cyrillic(acronym)}{trailing_number}")
    return aliases


def _transliteration_aliases(term: str) -> set[str]:
    if len(term) < 3:
        return set()
    if _is_latin_word(term):
        variants = {_latin_to_cyrillic(term)}
        if term.endswith("s") and len(term) > 4:
            variants.add(_latin_to_cyrillic(term[:-1]))
        return variants
    if _has_cyrillic(term):
        return {_cyrillic_to_latin(term)}
    return set()


def _latin_to_cyrillic(value: str) -> str:
    result = []
    index = 0
    while index < len(value):
        for latin, cyrillic in LATIN_TO_CYRILLIC_CHUNKS:
            if value.startswith(latin, index):
                result.append(cyrillic)
                index += len(latin)
                break
        else:
            char = value[index]
            result.append(LATIN_TO_CYRILLIC_LETTERS.get(char, char))
            index += 1
    return "".join(result)


def _cyrillic_to_latin(value: str) -> str:
    result = []
    index = 0
    while index < len(value):
        for cyrillic, latin in CYRILLIC_TO_LATIN_CHUNKS:
            if value.startswith(cyrillic, index):
                result.append(latin)
                index += len(cyrillic)
                break
        else:
            char = value[index]
            result.append(CYRILLIC_TO_LATIN_LETTERS.get(char, ""))
            index += 1
    return "".join(result)


def _latin_acronym_to_cyrillic(value: str) -> str:
    return "".join(LATIN_INITIAL_TO_CYRILLIC.get(char, char) for char in value)


def _trailing_number(text: str) -> str:
    match = re.search(r"\b(\d{1,3})\s*$", text)
    return match.group(1) if match else ""


def _clean_aliases(values: set[str]) -> set[str]:
    return {
        value
        for value in (normalize_for_hash(item) for item in values)
        if value and (len(value) >= 3 or value in ALLOWED_ALIAS_SHORT_WORDS)
    }


def _is_latin_word(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9]+", value))


def _has_cyrillic(value: str) -> bool:
    return any("\u0430" <= char <= "\u044f" or char == "\u0451" for char in value)


def _build_alias_map() -> dict[str, set[str]]:
    mapping: dict[str, set[str]] = {}
    for group in PHRASE_ALIAS_GROUPS:
        normalized_group = _clean_aliases(set(group))
        for term in normalized_group:
            mapping.setdefault(term, set()).update(normalized_group)
            mapping[term].update(_transliteration_aliases(term))
            mapping[term].update(_acronym_aliases(term))
    return {term: _clean_aliases(values | {term}) for term, values in mapping.items()}


_ALIAS_BY_TERM = _build_alias_map()
