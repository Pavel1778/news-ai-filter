from __future__ import annotations

import re

from app.ai.llm_client import LLMClient
from app.utils.sentences import split_sentences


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
        char_limits = {"short": 320, "medium": 760, "detailed": 1100}
        max_sentences = max_sentences or sentence_limits.get(mode, 2)
        char_limit = char_limits.get(mode, 420)
        if self.use_llm and self.llm_client.is_available():
            llm_summary = self._summarize_with_llm(text, max_sentences=max_sentences)
            if llm_summary:
                return llm_summary[:char_limit]
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) > 1:
            text = " ".join(lines)
        sentences = split_sentences(text)
        if not sentences:
            return text[:char_limit]
        facts = [_short_fact(sentence) for sentence in sentences if _looks_factual(sentence)]
        facts = [fact for fact in facts if fact]
        summary = " ".join(facts[:max_sentences] or [_short_fact(sentences[0])])
        if len(summary) > char_limit:
            clipped = summary[:char_limit].rsplit(" ", 1)[0]
            return clipped or summary[:char_limit]
        return summary

    def _summarize_with_llm(self, text: str, max_sentences: int) -> str:
        prompt = (
            "Сожми новости в 3-5 фактов.\n\n"
            "Правила:\n"
            "- только факты\n"
            "- без мнений\n"
            "- короткие предложения\n"
            "- максимум 20 слов на факт\n\n"
            f"Верни не больше {max_sentences} фактов.\n\n"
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


def _short_fact(sentence: str) -> str:
    cleaned = re.sub(r"\s+", " ", sentence.strip(" -•\t"))
    words = cleaned.split()
    if len(words) > 20:
        cleaned = " ".join(words[:20]).rstrip(",;:")
        cleaned = _drop_dangling_tail(cleaned)
        if not cleaned.endswith((".", "!", "?")):
            cleaned += "."
    return cleaned


def _drop_dangling_tail(text: str) -> str:
    words = text.split()
    while words and words[-1].strip(".,;:!?").lower() in TRAILING_FRAGMENT_WORDS:
        words.pop()
    return " ".join(words)
