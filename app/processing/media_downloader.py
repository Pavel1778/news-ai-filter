from __future__ import annotations

from pathlib import Path

from app.config import get_settings


class MediaDownloader:
    def storage_path(self) -> Path:
        path = get_settings().media_storage_path
        path.mkdir(parents=True, exist_ok=True)
        return path

