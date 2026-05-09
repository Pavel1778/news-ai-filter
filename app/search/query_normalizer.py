from __future__ import annotations

from difflib import SequenceMatcher

from app.utils.text_utils import normalize_for_hash


_RU_LAYOUT_FROM = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
_RU_LAYOUT_TO = (
    "\u0439\u0446\u0443\u043a\u0435\u043d\u0433\u0448\u0449\u0437\u0445\u044a"
    "\u0444\u044b\u0432\u0430\u043f\u0440\u043e\u043b\u0434\u0436\u044d"
    "\u044f\u0447\u0441\u043c\u0438\u0442\u044c\u0431\u044e\u0451"
)
_RU_LAYOUT = str.maketrans(_RU_LAYOUT_FROM + _RU_LAYOUT_FROM.upper(), _RU_LAYOUT_TO + _RU_LAYOUT_TO.upper())

_CONTROL_WORDS = {
    "\u043d\u043e\u0432\u043e\u0441\u0442\u0438",
    "\u043d\u043e\u0432\u043e\u0441\u0442\u044c",
    "\u043d\u0430\u0439\u0434\u0438",
    "\u043f\u043e\u043a\u0430\u0436\u0438",
    "\u043f\u043e\u0441\u043b\u0435\u0434\u043d\u0438\u0435",
    "\u0441\u0432\u0435\u0436\u0438\u0435",
    "\u0433\u043b\u0430\u0432\u043d\u044b\u0435",
    "\u0432\u0430\u0436\u043d\u044b\u0435",
    "\u0438\u043d\u0442\u0435\u0440\u0435\u0441\u043d\u044b\u0435",
    "\u0441\u0435\u0433\u043e\u0434\u043d\u044f",
    "\u0432\u0447\u0435\u0440\u0430",
    "\u0434\u0435\u043d\u044c",
    "\u0434\u043d\u044f",
    "\u0434\u043d\u0438",
    "\u0434\u043d\u0435\u0439",
    "\u0441\u0443\u0442\u043a\u0438",
    "\u0441\u0443\u0442\u043e\u043a",
    "\u0437\u0430",
    "\u043d\u0430",
    "\u043e\u0442",
    "\u043f\u0440\u043e",
    "\u043e",
    "news",
    "latest",
    "today",
    "yesterday",
}

_MONTH_WORDS = {
    "\u044f\u043d\u0432\u0430\u0440\u044f",
    "\u044f\u043d\u0432\u0430\u0440\u044c",
    "\u0444\u0435\u0432\u0440\u0430\u043b\u044f",
    "\u0444\u0435\u0432\u0440\u0430\u043b\u044c",
    "\u043c\u0430\u0440\u0442\u0430",
    "\u043c\u0430\u0440\u0442",
    "\u0430\u043f\u0440\u0435\u043b\u044f",
    "\u0430\u043f\u0440\u0435\u043b\u044c",
    "\u043c\u0430\u044f",
    "\u043c\u0430\u0439",
    "\u0438\u044e\u043d\u044f",
    "\u0438\u044e\u043d\u044c",
    "\u0438\u044e\u043b\u044f",
    "\u0438\u044e\u043b\u044c",
    "\u0430\u0432\u0433\u0443\u0441\u0442\u0430",
    "\u0430\u0432\u0433\u0443\u0441\u0442",
    "\u0441\u0435\u043d\u0442\u044f\u0431\u0440\u044f",
    "\u0441\u0435\u043d\u0442\u044f\u0431\u0440\u044c",
    "\u043e\u043a\u0442\u044f\u0431\u0440\u044f",
    "\u043e\u043a\u0442\u044f\u0431\u0440\u044c",
    "\u043d\u043e\u044f\u0431\u0440\u044f",
    "\u043d\u043e\u044f\u0431\u0440\u044c",
    "\u0434\u0435\u043a\u0430\u0431\u0440\u044f",
    "\u0434\u0435\u043a\u0430\u0431\u0440\u044c",
}

_TOPIC_WORDS = {
    "\u0438\u0438",
    "\u0431\u0438\u0437\u043d\u0435\u0441",
    "\u043a\u0440\u0438\u043f\u0442\u0430",
    "\u043a\u0440\u0438\u043f\u0442\u043e",
    "\u043f\u043e\u043b\u0438\u0442\u0438\u043a\u0430",
    "\u043d\u0430\u0443\u043a\u0430",
    "\u0435\u0434\u0430",
    "\u043a\u0443\u043b\u044c\u0442\u0443\u0440\u0430",
    "\u0441\u043f\u043e\u0440\u0442",
    "\u0441\u0442\u0430\u0440\u0442\u0430\u043f",
    "\u0441\u0442\u0430\u0440\u0442\u0430\u043f\u044b",
    "\u0442\u0435\u0445\u043d\u043e\u043b\u043e\u0433\u0438\u0438",
    "\u0442\u0435\u0445\u043d\u043e\u043b\u043e\u0433\u0438\u044f",
    "\u0438\u0433\u0440\u044b",
    "\u0438\u0433\u0440\u0430",
    "\u043a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442",
}

_KNOWN_WORDS = _CONTROL_WORDS | _MONTH_WORDS | _TOPIC_WORDS
_SAFE_SPELLCHECK_WORDS = _CONTROL_WORDS | _MONTH_WORDS


def normalize_query_text(query: str | None) -> str:
    normalized = normalize_for_hash(query or "").replace("\u0451", "\u0435")
    if not normalized:
        return ""
    layout_fixed = normalize_for_hash((query or "").translate(_RU_LAYOUT)).replace("\u0451", "\u0435")
    if _known_word_hits(layout_fixed) > _known_word_hits(normalized):
        normalized = layout_fixed
    return " ".join(_correct_token(token) for token in normalized.split())


def is_close_word(token: str, choices: set[str], threshold: float = 0.82) -> bool:
    if token in choices:
        return True
    return _best_match(token, choices, threshold) is not None


def _correct_token(token: str) -> str:
    if token.isdigit() or token in _KNOWN_WORDS or len(token) <= 2:
        return token
    threshold = 0.72 if len(token) <= 4 else 0.78
    safe_match = _best_match(token, _SAFE_SPELLCHECK_WORDS, threshold)
    if safe_match:
        return safe_match
    return _best_match(token, _TOPIC_WORDS, 0.88) or token


def _known_word_hits(text: str) -> int:
    words = set(text.split())
    return sum(1 for word in words if word in _KNOWN_WORDS)


def _best_match(token: str, choices: set[str], threshold: float) -> str | None:
    best_word = None
    best_score = 0.0
    for choice in choices:
        if abs(len(choice) - len(token)) > max(2, len(choice) // 3):
            continue
        if _small_typo_match(token, choice):
            return choice
        score = SequenceMatcher(None, token, choice).ratio()
        if score > best_score:
            best_score = score
            best_word = choice
    return best_word if best_score >= threshold else None


def _small_typo_match(left: str, right: str) -> bool:
    if left == right:
        return True
    if len(left) <= 4 and len(left) == len(right):
        for index in range(len(left) - 1):
            swapped = left[:index] + left[index + 1] + left[index] + left[index + 2 :]
            if swapped == right:
                return True
    return _levenshtein_distance(left, right, max_distance=1) <= 1


def _levenshtein_distance(left: str, right: str, max_distance: int) -> int:
    if abs(len(left) - len(right)) > max_distance:
        return max_distance + 1
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left, 1):
        current = [left_index]
        best_row = current[0]
        for right_index, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            current.append(
                min(
                    previous[right_index] + 1,
                    current[right_index - 1] + 1,
                    previous[right_index - 1] + cost,
                )
            )
            best_row = min(best_row, current[-1])
        if best_row > max_distance:
            return max_distance + 1
        previous = current
    return previous[-1]
