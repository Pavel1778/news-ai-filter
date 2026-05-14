from __future__ import annotations

import re

from app.ai.llm_client import LLMClient
from app.utils.sentences import split_sentences
from app.utils.text_utils import normalize_for_hash, normalize_spaces


TRAILING_FRAGMENT_WORDS = {
    "в",
    "во",
    "на",
    "по",
    "с",
    "со",
    "к",
    "ко",
    "о",
    "об",
    "от",
    "для",
    "и",
    "а",
    "но",
    "the",
    "of",
    "in",
    "on",
    "at",
    "by",
    "for",
    "with",
    "and",
}


class NewsSummarizer:
    def __init__(self, use_llm: bool = False, llm_client: LLMClient | None = None) -> None:
        self.use_llm = use_llm
        self.llm_client = llm_client or LLMClient()

    def summarize_many(self, texts: list[str], max_sentences: int | None = None, mode: str = "medium") -> str:
        joined = "\n\n".join(text for text in texts if text.strip())
        return self.summarize(joined, max_sentences=max_sentences, mode=mode)

    def summarize(self, text: str, max_sentences: int | None = None, mode: str = "medium") -> str:
        sentence_limits = {"short": 2, "medium": 4, "detailed": 6}
        char_limits = {"short": 420, "medium": 900, "detailed": 1500}
        max_sentences = max_sentences or sentence_limits.get(mode, 2)
        char_limit = char_limits.get(mode, 420)
        if self.use_llm and self.llm_client.is_available():
            llm_summary = self._summarize_with_llm(text, max_sentences=max_sentences)
            if llm_summary:
                return llm_summary[:char_limit]
        text = _normalize_numbered_text(text)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) > 1:
            text = " ".join(lines)
        sentences = split_sentences(text)
        if not sentences:
            return text[:char_limit]
        structured = _structured_summary(sentences, max_sentences=max_sentences, mode=mode, char_limit=char_limit)
        if structured:
            return structured
        ranked = sorted(
            (
                (index, sentence, _sentence_score(sentence, index))
                for index, sentence in enumerate(sentences)
                if _looks_factual(sentence)
            ),
            key=lambda item: item[2],
            reverse=True,
        )
        selected = sorted(ranked[: max_sentences + 1], key=lambda item: item[0])[:max_sentences]
        facts = [_short_fact(sentence, mode=mode) for _, sentence, _ in selected]
        facts = [fact for fact in facts if fact]
        summary = " ".join(facts[:max_sentences] or [_short_fact(sentences[0], mode=mode)])
        if len(summary) > char_limit:
            clipped = summary[:char_limit].rsplit(" ", 1)[0]
            return clipped or summary[:char_limit]
        return summary

    def _summarize_with_llm(self, text: str, max_sentences: int) -> str:
        prompt = (
            "Сожми новость в короткий связный пост.\n\n"
            "Правила:\n"
            "- только факты\n"
            "- без мнений\n"
            "- короткие предложения\n"
            "- максимум 22 слова на предложение\n"
            "- без заголовков, нумерации и слов 'что произошло', 'почему важно', 'что дальше'\n"
            "- порядок смысла: событие, важность/последствия, следующий шаг; если следующего шага нет в тексте, не выдумывай\n\n"
            f"Верни не больше {max_sentences} предложений.\n\n"
            f"Тексты:\n{text[:6000]}"
        )
        try:
            return self.llm_client.complete_sync(prompt)
        except Exception:
            return ""


def _looks_factual(sentence: str) -> bool:
    lowered = sentence.lower()
    opinion_markers = ("я думаю", "кажется", "мнение", "по мнению автора", "лучший", "худший")
    return "?" not in sentence and not any(marker in lowered for marker in opinion_markers)


def _short_fact(sentence: str, mode: str = "medium") -> str:
    cleaned = _strip_numbering(re.sub(r"\s+", " ", sentence.strip(" -•\t")))
    words = cleaned.split()
    word_limit = {"short": 34, "medium": 44, "detailed": 58}.get(mode, 42)
    if len(words) > word_limit:
        cleaned = " ".join(words[:word_limit]).rstrip(",;:")
        cleaned = _drop_dangling_tail(cleaned)
        if not cleaned.endswith((".", "!", "?")):
            cleaned += "."
    return cleaned


def _structured_summary(sentences: list[str], *, max_sentences: int, mode: str, char_limit: int) -> str:
    factual = [
        (index, _short_fact(sentence, mode=mode), _sentence_score(sentence, index))
        for index, sentence in enumerate(sentences)
        if _looks_factual(sentence)
    ]
    factual = [(index, sentence, score) for index, sentence, score in factual if sentence]
    if not factual:
        return ""
    selected: list[tuple[int, str]] = []
    for role in ("event", "importance", "next"):
        candidate = _best_role_sentence(factual, role, selected)
        if candidate is not None:
            selected.append((candidate[0], candidate[1]))
    if len(selected) < min(max_sentences, 3):
        for index, sentence, _score in sorted(factual, key=lambda item: item[2], reverse=True):
            if len(selected) >= max_sentences:
                break
            if _sentence_already_selected(sentence, selected):
                continue
            selected.append((index, sentence))
    selected = sorted(selected[:max_sentences], key=lambda item: _role_order(item[1], item[0]))
    summary = " ".join(sentence for _index, sentence in selected)
    summary = _remove_forbidden_role_labels(summary)
    if len(summary) > char_limit:
        clipped = summary[:char_limit].rsplit(" ", 1)[0]
        summary = clipped or summary[:char_limit]
    return summary if not summary or summary.endswith((".", "!", "?")) else f"{summary}."


def _best_role_sentence(
    factual: list[tuple[int, str, float]],
    role: str,
    selected: list[tuple[int, str]],
) -> tuple[int, str, float] | None:
    candidates: list[tuple[int, str, float]] = []
    for index, sentence, score in factual:
        if _sentence_already_selected(sentence, selected):
            continue
        role_score = _role_score(sentence, role)
        if role == "event":
            role_score += max(0.0, 4.0 - index * 0.35)
        if role_score <= 0:
            continue
        candidates.append((index, sentence, score + role_score))
    if not candidates and role == "event" and factual:
        return max(factual, key=lambda item: item[2])
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[2])


def _role_score(sentence: str, role: str) -> float:
    normalized = normalize_for_hash(sentence)
    if role == "event":
        markers = (
            "\u0441\u043e\u043e\u0431\u0449\u0438\u043b",
            "\u0437\u0430\u044f\u0432\u0438\u043b",
            "\u0440\u0430\u0441\u0441\u043a\u0430\u0437\u0430\u043b",
            "\u043e\u0431\u044a\u044f\u0432\u0438\u043b",
            "\u043e\u0442\u043a\u0440\u044b\u043b",
            "\u0437\u0430\u043f\u0443\u0441\u0442\u0438\u043b",
            "\u043d\u0430\u0447\u0430\u043b",
            "\u043f\u0440\u0438\u043d\u044f\u043b",
            "\u0432\u044b\u0448\u0435\u043b",
            "\u043f\u0440\u043e\u0438\u0437\u043e\u0448",
        )
    elif role == "importance":
        markers = (
            "\u043f\u043e\u0442\u043e\u043c\u0443",
            "\u0438\u0437 \u0437\u0430",
            "\u043f\u043e\u044d\u0442\u043e\u043c\u0443",
            "\u044d\u0442\u043e \u043f\u043e\u0437\u0432\u043e\u043b",
            "\u044d\u0442\u043e \u043c\u043e\u0436\u0435\u0442",
            "\u043f\u0440\u0438\u0432\u0435\u0434",
            "\u043f\u043e\u0432\u043b\u0438\u044f",
            "\u043e\u0437\u043d\u0430\u0447\u0430",
            "\u0432\u0430\u0436\u043d",
            "\u0440\u0438\u0441\u043a",
            "\u0443\u0449\u0435\u0440\u0431",
            "\u0434\u0435\u0444\u0438\u0446\u0438\u0442",
            "\u0438\u043d\u0444\u043b\u044f\u0446",
            "\u0440\u043e\u0441\u0442 \u0446\u0435\u043d",
            "\u044d\u043a\u043e\u043d\u043e\u043c",
            "\u0431\u0435\u0437\u043e\u043f\u0430\u0441",
            "\u0440\u044b\u043d\u043e\u043a",
        )
    else:
        markers = (
            "\u0431\u0443\u0434\u0435\u0442",
            "\u0431\u0443\u0434\u0443\u0442",
            "\u043f\u043b\u0430\u043d\u0438\u0440",
            "\u0441\u043e\u0431\u0438\u0440\u0430",
            "\u043d\u0430\u043c\u0435\u0440\u0435\u043d",
            "\u043e\u0436\u0438\u0434\u0430",
            "\u043f\u0440\u043e\u0434\u043e\u043b\u0436",
            "\u043e\u0431\u0441\u0443\u0434",
            "\u0432\u0441\u0442\u0443\u043f\u0438\u0442",
            "\u043d\u0430\u0447\u043d",
            "\u0441\u043e\u0441\u0442\u043e\u0438\u0442",
            "\u043f\u0440\u043e\u0439\u0434\u0435\u0442",
            "\u0440\u0435\u0448\u0438\u0442",
            "\u0432\u043b\u0430\u0441\u0442\u0438",
            "\u0441\u0443\u0434",
        )
    return sum(4.0 for marker in markers if marker in normalized)


def _role_order(sentence: str, original_index: int) -> tuple[int, int]:
    if _role_score(sentence, "event") > 0:
        return (0, original_index)
    if _role_score(sentence, "importance") > 0:
        return (1, original_index)
    if _role_score(sentence, "next") > 0:
        return (2, original_index)
    return (3, original_index)


def _sentence_already_selected(sentence: str, selected: list[tuple[int, str]]) -> bool:
    normalized = normalize_for_hash(sentence)
    if not normalized:
        return True
    words = {word for word in normalized.split() if len(word) >= 4}
    for _index, existing in selected:
        existing_norm = normalize_for_hash(existing)
        if normalized == existing_norm or normalized in existing_norm or existing_norm in normalized:
            return True
        existing_words = {word for word in existing_norm.split() if len(word) >= 4}
        if words and existing_words and len(words & existing_words) / max(min(len(words), len(existing_words)), 1) >= 0.78:
            return True
    return False


def _remove_forbidden_role_labels(text: str) -> str:
    text = re.sub(
        r"\b(?:\u0447\u0442\u043e\s+\u043f\u0440\u043e\u0438\u0437\u043e\u0448\u043b\u043e|\u043f\u043e\u0447\u0435\u043c\u0443\s+\u044d\u0442\u043e\s+\u0432\u0430\u0436\u043d\u043e|\u0447\u0442\u043e\s+\u0431\u0443\u0434\u0435\u0442\s+\u0434\u0430\u043b\u044c\u0448\u0435)\b\s*[:\-]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return normalize_spaces(text)


def _drop_dangling_tail(text: str) -> str:
    words = text.split()
    while words and words[-1].strip(".,;:!?").lower() in TRAILING_FRAGMENT_WORDS:
        words.pop()
    return " ".join(words)


def _normalize_numbered_text(text: str) -> str:
    text = re.sub(r"(?<!\d)\b\d{1,2}\.\s+", " ", text or "")
    return normalize_spaces(text)


def _strip_numbering(text: str) -> str:
    return re.sub(r"^(?:\d{1,2}[.)]\s*)+", "", text).lstrip(" .,:;-").strip()


def _sentence_score(sentence: str, index: int) -> float:
    normalized = normalize_for_hash(sentence)
    words = normalized.split()
    if len(words) < 6:
        return -20.0
    score = max(0.0, 8.0 - index * 0.45)
    if re.search(r"\d|%|₽|\$|€", sentence):
        score += 4.0
    important_markers = (
        "по данным",
        "сообщил",
        "сообщила",
        "заявил",
        "заявила",
        "рассказал",
        "рассказала",
        "объяснил",
        "отметил",
        "отметили",
        "источник",
        "источники",
        "причин",
        "решени",
        "планир",
        "собира",
        "намерен",
        "надеет",
        "рассчитыва",
        "вынуд",
        "отказ",
        "заблокир",
        "ущерб",
        "дефицит",
        "инфляц",
        "рост цен",
        "рухнет",
        "впервые",
        "главн",
    )
    score += sum(3.0 for marker in important_markers if marker in normalized)
    if any(marker in normalized for marker in ("подпис", "читайте", "реклама", "смотрите", "фото", "видео")):
        score -= 8.0
    if len(words) > 12:
        score += 2.0
    if len(words) > 40:
        score -= 2.0
    return score
