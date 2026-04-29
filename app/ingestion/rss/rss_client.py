from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_settings


@dataclass(slots=True)
class ImageProbe:
    width: int | None = None
    height: int | None = None
    file_size: int | None = None
    mime_type: str | None = None


class RSSClient:
    def __init__(self, timeout: float = 12.0) -> None:
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._playwright: Any | None = None
        self._request_context: Any | None = None
        self._use_playwright = get_settings().parser_engine.lower() == "playwright_selectolax"

    async def __aenter__(self) -> "RSSClient":
        if self._use_playwright:
            try:
                from playwright.async_api import async_playwright

                self._playwright = await async_playwright().start()
                self._request_context = await self._playwright.request.new_context(
                    user_agent="NewsAIFilterMVP/0.1",
                    ignore_https_errors=True,
                )
            except Exception:
                self._playwright = None
                self._request_context = None
        if self._request_context is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers={"User-Agent": "NewsAIFilterMVP/0.1"},
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._request_context is not None:
            await self._request_context.dispose()
            self._request_context = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch(self, url: str) -> bytes:
        if self._request_context is not None:
            response = await self._request_context.get(url, timeout=self.timeout * 1000)
            if not response.ok:
                raise httpx.HTTPStatusError(
                    f"Playwright request failed with HTTP {response.status}",
                    request=httpx.Request("GET", url),
                    response=httpx.Response(response.status),
                )
            return await response.body()
        response = await self._get_httpx(url)
        response.raise_for_status()
        return response.content

    async def probe_image(self, url: str) -> ImageProbe:
        headers = {"User-Agent": "NewsAIFilterMVP/0.1", "Range": "bytes=0-65535"}
        try:
            if self._request_context is not None:
                response = await self._request_context.get(url, headers=headers, timeout=self.timeout * 1000)
                if not response.ok:
                    return ImageProbe()
                body = await response.body()
                content_type = response.headers.get("content-type", "").split(";")[0].lower() or None
                content_length = response.headers.get("content-length")
                file_size = int(content_length) if content_length and content_length.isdigit() else None
                width, height = parse_image_dimensions(body)
                return ImageProbe(width=width, height=height, file_size=file_size, mime_type=content_type)
            response = await self._get_httpx(url, headers=headers)
            response.raise_for_status()
        except httpx.HTTPError:
            return ImageProbe()

        content_type = response.headers.get("content-type", "").split(";")[0].lower() or None
        content_length = response.headers.get("content-length")
        file_size = int(content_length) if content_length and content_length.isdigit() else None
        width, height = parse_image_dimensions(response.content)
        return ImageProbe(width=width, height=height, file_size=file_size, mime_type=content_type)

    async def _get_httpx(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        if self._client is not None:
            return await self._client.get(url, headers=headers)
        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": "NewsAIFilterMVP/0.1"},
        ) as client:
            return await client.get(url, headers=headers)


def parse_image_dimensions(data: bytes) -> tuple[int | None, int | None]:
    if len(data) >= 24 and data.startswith(b"\x89PNG\r\n\x1a\n"):
        width, height = struct.unpack(">II", data[16:24])
        return int(width), int(height)
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _parse_webp_dimensions(data)
    if len(data) >= 4 and data[0:2] == b"\xff\xd8":
        return _parse_jpeg_dimensions(data)
    return None, None


def _parse_jpeg_dimensions(data: bytes) -> tuple[int | None, int | None]:
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        index += 2
        if marker in {0xD8, 0xD9}:
            continue
        if index + 2 > len(data):
            break
        length = struct.unpack(">H", data[index : index + 2])[0]
        if length < 2:
            break
        if marker in {
            0xC0,
            0xC1,
            0xC2,
            0xC3,
            0xC5,
            0xC6,
            0xC7,
            0xC9,
            0xCA,
            0xCB,
            0xCD,
            0xCE,
            0xCF,
        }:
            if index + 7 <= len(data):
                height = struct.unpack(">H", data[index + 3 : index + 5])[0]
                width = struct.unpack(">H", data[index + 5 : index + 7])[0]
                return int(width), int(height)
            break
        index += length
    return None, None


def _parse_webp_dimensions(data: bytes) -> tuple[int | None, int | None]:
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if chunk == b"VP8 " and len(data) >= 30:
        start = data.find(b"\x9d\x01\x2a")
        if start != -1 and start + 7 <= len(data):
            width = struct.unpack("<H", data[start + 3 : start + 5])[0] & 0x3FFF
            height = struct.unpack("<H", data[start + 5 : start + 7])[0] & 0x3FFF
            return int(width), int(height)
    if chunk == b"VP8L" and len(data) >= 25:
        b0, b1, b2, b3 = data[21], data[22], data[23], data[24]
        width = 1 + (((b1 & 0x3F) << 8) | b0)
        height = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
        return int(width), int(height)
    return None, None
