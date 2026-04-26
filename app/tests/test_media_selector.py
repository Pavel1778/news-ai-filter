from __future__ import annotations

import unittest

from app.processing.media_selector import MediaCandidate, MediaSelector


def candidate(**overrides):
    values = {
        "telegram_message_id": 1,
        "source_id": 1,
        "local_path": None,
        "original_filename": "news.jpg",
        "mime_type": "image/jpeg",
        "width": 1200,
        "height": 700,
        "file_size": 320000,
        "media_kind": "photo",
        "perceptual_hash": "hash-1",
        "is_attached_photo": True,
        "has_caption": True,
    }
    values.update(overrides)
    return MediaCandidate(**values)


class MediaSelectorTest(unittest.TestCase):
    def test_post_without_picture_selects_nothing(self):
        selected, results = MediaSelector().select([], "Большая новость")
        self.assertEqual(selected, [])
        self.assertEqual(results, [])

    def test_single_normal_picture_is_selected(self):
        selected, results = MediaSelector().select([candidate()], "Большая новость о рынке и технологиях")
        self.assertEqual(len(selected), 1)
        self.assertEqual(results[0].decision, "selected")

    def test_video_thumbnail_is_rejected(self):
        selected, results = MediaSelector().select(
            [candidate(mime_type="video/mp4", media_kind="video_thumbnail")],
            "Новость с видео",
        )
        self.assertEqual(selected, [])
        self.assertIn("not_supported_image_mime_type", results[0].reason)

    def test_sticker_is_rejected(self):
        selected, results = MediaSelector().select(
            [candidate(media_kind="sticker", original_filename="sticker.webp", mime_type="image/webp")],
            "Новость",
        )
        self.assertEqual(selected, [])
        self.assertIn("blacklisted_media_kind", results[0].reason)

    def test_best_of_many_is_first_selected(self):
        low = candidate(original_filename="secondary.jpg", width=900, height=600, perceptual_hash="hash-2")
        high = candidate(original_filename="main.jpg", width=1600, height=900, perceptual_hash="hash-3")
        selected, results = MediaSelector().select([low, high], "Большая новость о важной компании")
        self.assertEqual(selected[0].candidate.original_filename, "main.jpg")
        self.assertEqual(len(selected), 1)
        self.assertIn("lower_than_selected_images", results[0].reason)

    def test_album_image_gets_album_reason(self):
        selected, _ = MediaSelector().select(
            [candidate(grouped_id="album-1")],
            "Большая новость с альбомом",
        )
        self.assertIn("album_item", selected[0].reason)

    def test_small_image_is_rejected(self):
        selected, results = MediaSelector().select(
            [candidate(width=200, height=120, perceptual_hash="small")],
            "Новость",
        )
        self.assertEqual(selected, [])
        self.assertEqual(results[0].reason, "image_too_small")

    def test_duplicate_image_is_rejected(self):
        selected, results = MediaSelector().select(
            [
                candidate(perceptual_hash="same"),
                candidate(original_filename="copy.jpg", perceptual_hash="same"),
            ],
            "Большая новость",
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(results[1].reason, "duplicate_image")

    def test_weak_text_context_lowers_score(self):
        selected, results = MediaSelector().select(
            [candidate(original_filename="logo-ad.jpg", perceptual_hash="weak")],
            "Коротко",
        )
        self.assertEqual(selected, [])
        self.assertIn("technical_or_ad_like_filename", results[0].reason)

    def test_photo_is_preferred_to_web_preview(self):
        web = candidate(
            original_filename="preview.jpg",
            perceptual_hash="web",
            media_kind="web_preview",
            from_web_preview=True,
            is_attached_photo=False,
        )
        photo = candidate(original_filename="photo.jpg", perceptual_hash="photo", media_kind="photo")
        selected, _ = MediaSelector().select([web, photo], "Большая новость")
        self.assertEqual(selected[0].candidate.original_filename, "photo.jpg")


if __name__ == "__main__":
    unittest.main()
