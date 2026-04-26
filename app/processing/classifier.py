from __future__ import annotations

from app.utils.text_utils import normalize_for_hash


TOPIC_KEYWORDS: dict[str, set[str]] = {
    "ai": {
        "ии",
        "ai",
        "artificial intelligence",
        "нейросет",
        "openai",
        "chatgpt",
        "llm",
        "model",
        "модель",
        "machine learning",
        "deepmind",
        "anthropic",
    },
    "startups": {
        "стартап",
        "startup",
        "founder",
        "venture",
        "венчур",
        "seed",
        "series a",
        "раунд",
        "инвестиц",
        "product hunt",
        "techcrunch",
        "venturebeat",
    },
    "technology": {
        "ии",
        "ai",
        "нейросеть",
        "модель",
        "software",
        "стартап",
        "apple",
        "google",
        "openai",
        "чип",
        "процессор",
        "платформ",
        "технолог",
        "цифров",
        "робот",
        "гаджет",
        "данных",
        "кибер",
        "cnews",
        "habr",
    },
    "games": {
        "gaming",
        "video game",
        "videogame",
        "гейм",
        "геймдев",
        "playstation",
        "xbox",
        "nintendo",
        "steam",
        "console",
        "консоль",
        "trailer",
        "rpg",
        "esports",
        "polygon",
        "ign",
        "gamespot",
        "eurogamer",
        "dtf",
    },
    "business": {
        "рынок",
        "акции",
        "компания",
        "выручка",
        "сделка",
        "инвест",
        "бизнес",
        "банк",
        "эконом",
        "рубл",
        "доллар",
        "нефть",
        "прибыль",
        "ведомости",
        "цб",
        "налог",
    },
    "politics": {
        "закон",
        "правительство",
        "президент",
        "выборы",
        "парламент",
        "министр",
        "санкции",
        "госдум",
        "суд",
        "следств",
        "прокурат",
        "депутат",
        "кремл",
    },
    "science": {
        "ученые",
        "исследование",
        "космос",
        "медицина",
        "лаборатория",
        "открытие",
        "nasa",
        "наса",
        "археолог",
        "биолог",
        "физик",
        "астроном",
        "ген",
        "n+1",
    },
    "crypto": {"crypto", "bitcoin", "биткоин", "крипто", "ethereum", "токен", "блокчейн"},
    "sports": {
        "матч",
        "спорт",
        "футбол",
        "хоккей",
        "лига",
        "турнир",
        "гол",
        "чемпионат",
        "теннис",
        "баскетбол",
        "формула",
        "команда",
    },
    "world": {
        "сша",
        "европа",
        "китай",
        "оон",
        "международ",
        "граница",
        "страны",
        "украин",
        "всу",
        "войск",
        "военн",
        "армия",
        "гру",
        "израил",
        "колумби",
        "переговор",
    },
    "local": {"москва", "регион", "город", "область", "район", "метро", "улиц", "мэр", "подмосков"},
}


class TopicClassifier:
    def classify(self, text: str) -> str:
        lowered = text.lower()
        words = set(normalize_for_hash(text).split())
        scores = {
            topic: sum(1 for keyword in keywords if _keyword_matches(keyword, lowered, words))
            for topic, keywords in TOPIC_KEYWORDS.items()
        }
        topic, score = max(scores.items(), key=lambda item: item[1])
        return topic if score > 0 else "other"


def _keyword_matches(keyword: str, lowered: str, words: set[str]) -> bool:
    if len(keyword) <= 2:
        return keyword in words
    return keyword in lowered


def detect_language(text: str) -> str:
    cyrillic = sum(1 for char in text if "а" <= char.lower() <= "я" or char.lower() == "ё")
    latin = sum(1 for char in text if "a" <= char.lower() <= "z")
    if cyrillic >= latin:
        return "ru"
    return "en"
