from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha1
from typing import Protocol

from app.config import Settings, get_settings


IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}


@dataclass(slots=True)
class MediaCandidate:
    telegram_message_id: int | None
    source_id: int
    local_path: str | None
    original_filename: str | None
    mime_type: str | None
    width: int | None
    height: int | None
    file_size: int | None
    media_kind: str
    grouped_id: str | None = None
    perceptual_hash: str | None = None
    is_attached_photo: bool = False
    has_caption: bool = False
    from_web_preview: bool = False


@dataclass(slots=True)
class ImageScoreResult:
    candidate: MediaCandidate
    score: float
    decision: str
    reason: str
    confidence: float


class ImageRelevanceScorer(Protocol):
    def score(
        self,
        candidate: MediaCandidate,
        article_text: str,
        seen_hashes: set[str],
    ) -> ImageScoreResult:
        pass


class RuleBasedImageRelevanceScorer:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def score(
        self,
        candidate: MediaCandidate,
        article_text: str,
        seen_hashes: set[str],
    ) -> ImageScoreResult:
        reasons: list[str] = []
        score = 0.0

        if candidate.mime_type not in IMAGE_MIME_TYPES:
            return self._reject(candidate, "not_supported_image_mime_type")

        filename = (candidate.original_filename or "").lower()
        if filename.endswith((".gif", ".mp4", ".webm", ".mov")):
            return self._reject(candidate, "animated_or_video_file")

        if candidate.media_kind in {"sticker", "emoji", "video", "video_thumbnail"}:
            return self._reject(candidate, f"blacklisted_media_kind:{candidate.media_kind}")

        if candidate.file_size and candidate.file_size > self.settings.max_media_file_size_bytes:
            return self._reject(candidate, "file_too_large")

        if not candidate.width or not candidate.height:
            return self._reject(candidate, "missing_dimensions")

        if candidate.width < self.settings.min_image_width or candidate.height < self.settings.min_image_height:
            return self._reject(candidate, "image_too_small")

        phash = candidate.perceptual_hash or self._fallback_hash(candidate)
        candidate.perceptual_hash = phash
        if phash in seen_hashes:
            return self._reject(candidate, "duplicate_image")

        pixels = candidate.width * candidate.height
        if pixels >= 1_000_000:
            score += 22
            reasons.append("high_resolution")
        elif pixels >= 500_000:
            score += 16
            reasons.append("good_resolution")
        else:
            score += 9
            reasons.append("acceptable_resolution")

        ratio = candidate.width / candidate.height
        if 1.2 <= ratio <= 2.2:
            score += 18
            reasons.append("feed_friendly_aspect_ratio")
        elif 0.8 <= ratio <= 1.2:
            score += 6
            reasons.append("square_image_lower_priority")
        else:
            score -= 8
            reasons.append("unusual_aspect_ratio")

        if candidate.is_attached_photo or candidate.media_kind == "photo":
            score += 22
            reasons.append("attached_photo")
        if candidate.media_kind == "rss_image":
            score += 18
            reasons.append("rss_feed_image")
        if candidate.grouped_id:
            score += 12
            reasons.append("album_item")
        if candidate.has_caption or len(article_text.strip()) > 60:
            score += 10
            reasons.append("has_news_text")
        if candidate.from_web_preview and candidate.media_kind != "rss_image":
            score -= 12
            reasons.append("web_preview_lower_priority")

        technical_name_markers = ("logo", "avatar", "icon", "sticker", "thumb", "preview", "ad")
        if any(marker in filename for marker in technical_name_markers):
            score -= 24
            reasons.append("technical_or_ad_like_filename")

        if len(article_text.strip()) < 20:
            score -= 10
            reasons.append("weak_text_context")

        score = max(0, min(100, score))
        if score < 45:
            return ImageScoreResult(
                candidate=candidate,
                score=score,
                decision="rejected",
                reason=";".join(reasons + ["score_below_threshold"]),
                confidence=0.72,
            )

        return ImageScoreResult(
            candidate=candidate,
            score=score,
            decision="selected",
            reason=";".join(reasons),
            confidence=0.82 if score >= 65 else 0.68,
        )

    def _reject(self, candidate: MediaCandidate, reason: str) -> ImageScoreResult:
        return ImageScoreResult(candidate, 0, "rejected", reason, 0.95)

    def _fallback_hash(self, candidate: MediaCandidate) -> str:
        payload = "|".join(
            [
                candidate.original_filename or "",
                str(candidate.width or ""),
                str(candidate.height or ""),
                str(candidate.file_size or ""),
                candidate.mime_type or "",
            ]
        )
        return sha1(payload.encode("utf-8")).hexdigest()[:24]


class MediaSelector:
    def __init__(self, scorer: ImageRelevanceScorer | None = None) -> None:
        self.scorer = scorer or RuleBasedImageRelevanceScorer()

    def select(
        self,
        candidates: list[MediaCandidate],
        article_text: str,
        max_selected: int = 1,
    ) -> tuple[list[ImageScoreResult], list[ImageScoreResult]]:
        seen_hashes: set[str] = set()
        results: list[ImageScoreResult] = []
        for candidate in candidates:
            result = self.scorer.score(candidate, article_text, seen_hashes)
            results.append(result)
            if candidate.perceptual_hash:
                seen_hashes.add(candidate.perceptual_hash)

        selected = sorted(
            [result for result in results if result.decision == "selected"],
            key=lambda result: result.score,
            reverse=True,
        )[:max_selected]
        selected_ids = {id(result) for result in selected}

        normalized_results: list[ImageScoreResult] = []
        for result in results:
            if result.decision == "selected" and id(result) not in selected_ids:
                normalized_results.append(
                    ImageScoreResult(
                        candidate=result.candidate,
                        score=result.score,
                        decision="rejected",
                        reason=f"{result.reason};lower_than_selected_images",
                        confidence=result.confidence,
                    )
                )
            else:
                normalized_results.append(result)
        return selected, normalized_results
