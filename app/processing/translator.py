from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from app.ai.llm_client import LLMClient
from app.config import Settings, get_settings


_TRANSLATION_CACHE: dict[tuple[str, str, str], str] = {}


@dataclass(slots=True)
class TranslatedArticleText:
    title: str
    summary: str
    clean_text: str
    translated: bool


class ArticleTranslator:
    def __init__(
        self,
        settings: Settings | None = None,
        llm_client: LLMClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.llm_client = llm_client or LLMClient(self.settings)

    def translate_article(
        self,
        *,
        title: str,
        summary: str,
        clean_text: str,
        source_language: str,
    ) -> TranslatedArticleText:
        if not self.settings.translation_enabled or source_language == "ru":
            return TranslatedArticleText(title, summary, clean_text, False)

        body = _lead_text(clean_text)
        parts = {
            "title": title[:260],
            "summary": summary[:900],
            "body": body[:1800],
        }
        translated_parts = self._translate_parts(parts, source_language)
        if translated_parts is None or all(translated_parts[key] == value for key, value in parts.items()):
            translated_title = self.translate_text(title, source_language, max_chars=260)
            translated_summary = self.translate_text(summary, source_language, max_chars=900)
            translated_body = self.translate_text(body, source_language, max_chars=1800)
        else:
            translated_title = translated_parts["title"]
            translated_summary = translated_parts["summary"]
            translated_body = translated_parts["body"]
        changed = any(
            [
                translated_title != title,
                translated_summary != summary,
                translated_body != body,
            ]
        )
        return TranslatedArticleText(
            title=translated_title or title,
            summary=translated_summary or summary,
            clean_text=_join_translated_text(translated_title or title, translated_body or translated_summary or summary),
            translated=changed,
        )

    def _translate_parts(self, parts: dict[str, str], source_language: str) -> dict[str, str] | None:
        markers = {key: f"ZXQPART{index}ZXQ" for index, key in enumerate(parts)}
        payload = "\n".join(f"{markers[key]}\n{value}" for key, value in parts.items() if value.strip())
        if not payload:
            return {key: "" for key in parts}
        translated = self.translate_text(payload, source_language, max_chars=3200)
        if not translated:
            return None
        positions = [(key, translated.find(marker)) for key, marker in markers.items()]
        if any(position < 0 for _, position in positions):
            return None
        positions.sort(key=lambda item: item[1])
        result: dict[str, str] = {}
        for index, (key, position) in enumerate(positions):
            start = position + len(markers[key])
            end = positions[index + 1][1] if index + 1 < len(positions) else len(translated)
            result[key] = translated[start:end].strip(" \n\r\t:;-")
        return {key: result.get(key, "") for key in parts}

    def translate_text(self, text: str, source_language: str, max_chars: int = 900) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        clipped = text[:max_chars].strip()
        cache_key = (self.settings.translation_provider.lower(), source_language, clipped)
        if cache_key in _TRANSLATION_CACHE:
            return _TRANSLATION_CACHE[cache_key]
        provider = self.settings.translation_provider.lower()
        if provider in {"ollama", "llm", "openai", "openai_compatible"} and self.llm_client.is_available():
            translated = self._translate_with_llm(clipped, source_language)
            if translated:
                _TRANSLATION_CACHE[cache_key] = translated
                return translated
        if provider == "google":
            translated = self._translate_with_google(clipped, source_language)
            if translated:
                _TRANSLATION_CACHE[cache_key] = translated
                return translated
        if provider in {"google", "mymemory"}:
            translated = self._translate_with_mymemory(clipped, source_language)
            if translated:
                _TRANSLATION_CACHE[cache_key] = translated
                return translated
        _TRANSLATION_CACHE[cache_key] = text
        return text

    def _translate_with_llm(self, text: str, source_language: str) -> str:
        prompt = (
            "Переведи новостной текст на русский язык.\n"
            "Сохрани факты, имена компаний, числа и даты. Не добавляй пояснений.\n"
            f"Язык оригинала: {source_language}.\n\n"
            f"Текст:\n{text}"
        )
        try:
            return _clean_translation(self.llm_client.complete_sync(prompt))
        except Exception:
            return ""

    def _translate_with_mymemory(self, text: str, source_language: str) -> str:
        langpair = f"{_external_lang(source_language)}|ru"
        translated_chunks: list[str] = []
        try:
            with httpx.Client(timeout=self.settings.translation_timeout_seconds) as client:
                for chunk in _split_chunks(text):
                    response = client.get(
                        "https://api.mymemory.translated.net/get",
                        params={"q": chunk, "langpair": langpair},
                    )
                    response.raise_for_status()
                    translated = response.json().get("responseData", {}).get("translatedText", "")
                    translated_chunks.append(_clean_translation(translated) or chunk)
        except (httpx.HTTPError, ValueError, KeyError):
            return ""
        return " ".join(part for part in translated_chunks if part).strip()

    def _translate_with_google(self, text: str, source_language: str) -> str:
        translated_chunks: list[str] = []
        try:
            with httpx.Client(timeout=self.settings.translation_timeout_seconds) as client:
                for chunk in _split_chunks(text, max_chars=1200):
                    response = client.get(
                        "https://translate.googleapis.com/translate_a/single",
                        params={
                            "client": "gtx",
                            "sl": _external_lang(source_language),
                            "tl": "ru",
                            "dt": "t",
                            "q": chunk,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json()
                    translated = "".join(part[0] for part in payload[0] if part and part[0])
                    translated_chunks.append(_clean_translation(translated) or chunk)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            return ""
        return " ".join(part for part in translated_chunks if part).strip()


def _external_lang(source_language: str) -> str:
    return "en" if source_language not in {"ru", "en"} else source_language


def _lead_text(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if len(lines) > 1:
        return " ".join(lines[1:])
    return text.strip()


def _join_translated_text(title: str, body: str) -> str:
    title = title.strip()
    body = body.strip()
    if not body:
        return title
    if body.startswith(title):
        return body
    return f"{title}\n{body}".strip()


def _split_chunks(text: str, max_chars: int = 450) -> list[str]:
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
    chunks: list[str] = []
    current = ""
    for sentence in sentences or [text]:
        if len(sentence) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(sentence[index : index + max_chars] for index in range(0, len(sentence), max_chars))
            continue
        candidate = f"{current} {sentence}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks[:4]


def _clean_translation(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    cleaned = cleaned.strip('"\'` ')
    return cleaned
