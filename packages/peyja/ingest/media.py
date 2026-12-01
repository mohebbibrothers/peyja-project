"""آرشیو رسانه — «URL منقضی‌شونده = داده‌ی ازدست‌رفته».

دانلود فوری + sha256 + ذخیره‌ی محلی + حذف تکراری‌ها. هرگز فقط media_url نگه نمی‌داریم.
"""

from __future__ import annotations

import hashlib
import ipaddress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings
from peyja.models import MediaFile, RawItem

_EXT_BY_MAGIC: dict[bytes, str] = {
    b"\xff\xd8\xff": "jpg",
    b"\x89PNG\r\n\x1a\n": "png",
    b"GIF8": "gif",
    b"RIFF": "webp",
}


_EXT_BY_CTYPE: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/webm": "webm",
    "audio/wav": "wav",
}


def _guess_ext(data: bytes, url: str, content_type: str = "") -> str:
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "mp4"
    for magic, ext in _EXT_BY_MAGIC.items():
        if data.startswith(magic):
            return ext
    ctype = content_type.split(";", 1)[0].strip().lower()
    if ctype in _EXT_BY_CTYPE:
        return _EXT_BY_CTYPE[ctype]
    base = url.split("?")[0].lower()
    for cand in ("jpg", "jpeg", "png", "webp", "mp4", "gif"):
        if base.endswith(f".{cand}") or f".{cand}" in base[-12:]:
            return cand
    return "bin"


def _is_public_media_url(url: str) -> bool:
    """جلوگیری از SSRF هنگام دانلود خودکار مدیا از پیلود وب‌هوک یا کرال."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    return True


class MediaArchiver:
    def __init__(
        self,
        session: AsyncSession,
        client: httpx.AsyncClient | None = None,
        media_dir: str | Path | None = None,
    ):
        self.session = session
        self._client = client or httpx.AsyncClient(timeout=60.0, follow_redirects=True)
        self._dir = Path(media_dir or get_settings().media_dir)
        self._dir.mkdir(parents=True, exist_ok=True)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def archive_urls(
        self, raw_item: RawItem, urls: list[str], max_per_item: int = 3
    ) -> list[MediaFile]:
        """چند URL اول را دانلود و آرشیو می‌کند؛ هش تکراری دوباره ذخیره نمی‌شود."""
        saved: list[MediaFile] = []
        for url in [u for u in dict.fromkeys(urls) if u][:max_per_item]:
            mf = await self._archive_one(raw_item, url)
            if mf:
                saved.append(mf)
        return saved

    async def _archive_one(self, raw_item: RawItem, url: str) -> MediaFile | None:
        if not _is_public_media_url(url):
            return None
        # اول جستجو در DB — از دانلود تکراری جلوگیری می‌شود
        existing_by_url = (
            await self.session.execute(select(MediaFile).where(MediaFile.url_original == url))
        ).scalar_one_or_none()
        if existing_by_url:
            return existing_by_url

        try:
            resp = await self._client.get(url)
            if resp.status_code != 200:
                return None
            data = resp.content
            ctype = str(resp.headers.get("content-type") or "")
        except httpx.HTTPError:
            return None

        sha = hashlib.sha256(data).hexdigest()
        existing = (
            await self.session.execute(select(MediaFile).where(MediaFile.sha256 == sha))
        ).scalar_one_or_none()
        if existing:
            return existing  # حذف تکراری — همان فایل قبلی

        ext = _guess_ext(data, url, ctype)
        sub = self._dir / sha[:2]
        sub.mkdir(parents=True, exist_ok=True)
        path = sub / f"{sha}.{ext}"
        path.write_bytes(data)

        mf = MediaFile(
            raw_item_id=raw_item.id,
            url_original=url,
            sha256=sha,
            local_path=str(path),
        )
        self.session.add(mf)
        await self.session.flush()
        return mf


def _best_candidate_url(candidates: list[dict[str, Any]]) -> str | None:
    """انتخاب بالاترین کیفیت تصویر از candidates (بدون تکرار ۶ رزولوشن از یک اسلاید)."""
    best_url: str | None = None
    best_area = -1
    for c in candidates:
        u = c.get("url")
        if not isinstance(u, str) or not u.startswith("http"):
            continue
        area = int(c.get("width") or 0) * int(c.get("height") or 0)
        if area > best_area or best_url is None:
            best_area = area
            best_url = u
    return best_url


def media_urls_from_raw(raw: dict[str, Any]) -> list[str]:
    """استخراج یک URL باکیفیت برای هر اسلاید (کاور + همه‌ی اسلایدهای کاروسل، بدون تکرار)."""
    urls: list[str] = []
    item = raw
    carousel = item.get("carousel_media") or []
    if carousel:
        # برای کاروسل، تک‌تک اسلایدها (اسلاید ۱..N) با بهترین رزولوشن استخراج می‌شوند
        for sub in carousel:
            u = _best_candidate_url((sub.get("image_versions2") or {}).get("candidates") or [])
            if not u and isinstance(sub.get("display_url"), str):
                u = sub["display_url"]
            if not u and isinstance(sub.get("image_url"), str):
                u = sub["image_url"]
            if u:
                urls.append(u)
    for key in ("media_urls",):
        extra = item.get(key)
        if isinstance(extra, list):
            for u in extra:
                if isinstance(u, str) and u.startswith("http"):
                    urls.append(u)
    if not urls:
        u = _best_candidate_url((item.get("image_versions2") or {}).get("candidates") or [])
        if u:
            urls.append(u)
    for k in ("media_url", "image_url", "thumbnail_url"):
        u = item.get(k)
        if isinstance(u, str) and u.startswith("http"):
            urls.append(u)
    for edge in (item.get("edge_sidecar_to_children") or {}).get("edges") or []:
        child = (edge or {}).get("node") or {}
        if isinstance(child.get("display_url"), str) and child["display_url"].startswith("http"):
            urls.append(child["display_url"])
    return list(dict.fromkeys(urls))


def video_urls_from_raw(raw: dict[str, Any]) -> list[str]:
    """استخراج URL ویدیوهای ریلز/پست یا اسلایدهای ویدیویی کاروسل."""
    urls: list[str] = []
    for v in raw.get("video_versions") or []:
        if isinstance(v, dict) and isinstance(v.get("url"), str) and v["url"].startswith("http"):
            urls.append(v["url"])
            break
    if isinstance(raw.get("video_url"), str) and raw["video_url"].startswith("http"):
        urls.append(raw["video_url"])
    for sub in raw.get("carousel_media") or []:
        for v in sub.get("video_versions") or []:
            if (
                isinstance(v, dict)
                and isinstance(v.get("url"), str)
                and v["url"].startswith("http")
            ):
                urls.append(v["url"])
                break
        if isinstance(sub.get("video_url"), str) and sub["video_url"].startswith("http"):
            urls.append(sub["video_url"])
    for edge in (raw.get("edge_sidecar_to_children") or {}).get("edges") or []:
        child = (edge or {}).get("node") or {}
        if isinstance(child.get("video_url"), str) and child["video_url"].startswith("http"):
            urls.append(child["video_url"])
    return list(dict.fromkeys(urls))
