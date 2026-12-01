"""کرالر بودجه‌دار — CrawlBudgetGuard برای خطوط اشتراکی.

«ماشین بازی‌خور»: هر fetch با ردیابی بودجه و resume cursor ثبت می‌شود.
رسانه‌ها بلافاصله دانلود و آرشیو می‌شوند (URL منقضی‌شونده = داده‌ی ازدست‌رفته).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings
from peyja.ingest.media import MediaArchiver, media_urls_from_raw, video_urls_from_raw
from peyja.models import Page, RawItem, utcnow
from peyja.provider.boxapi_data import BoxApiDataProvider


class BudgetExceeded(Exception):
    """بودجه‌ی کرال تمام شد — resume بعدی از sync_cursor ادامه می‌دهد."""


class CrawlBudgetGuard:
    def __init__(self, max_requests: int | None = None):
        self.max_requests = max_requests or get_settings().crawl_max_requests
        self.used = 0

    def consume(self, n: int = 1) -> None:
        self.used += n
        if self.used > self.max_requests:
            raise BudgetExceeded(f"بودجه‌ی کرال تمام شد ({self.used}/{self.max_requests})")

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.used)


class Crawler:
    def __init__(
        self,
        session: AsyncSession,
        provider: BoxApiDataProvider,
        budget: CrawlBudgetGuard | None = None,
    ):
        self.session = session
        self.provider = provider
        self.budget = budget or CrawlBudgetGuard()

    async def crawl_page(
        self, username: str, max_media: int = 60, download_media: bool = True
    ) -> dict[str, Any]:
        """یک پیج عمومی را کرال می‌کند؛ هر رسانه در raw_items آرشیو و فایل‌ها دانلود می‌شوند."""
        self.budget.consume()
        profile = await self.provider.get_user_by_username(username)

        page = (
            await self.session.execute(select(Page).where(Page.username == profile.username))
        ).scalar_one_or_none()
        if page is None:
            page = Page(username=profile.username, ig_user_id=profile.ig_user_id, source="data")
            self.session.add(page)
            await self.session.flush()
        elif not page.ig_user_id and profile.ig_user_id:
            page.ig_user_id = profile.ig_user_id
            await self.session.flush()

        # پروفایل هم آرشیو می‌شود
        await self._archive(page.id, "profile", profile.ig_user_id, profile.raw)

        archiver = MediaArchiver(self.session) if download_media else None
        downloads = 0
        max_downloads = get_settings().crawl_max_downloads

        cursor = (page.sync_cursor or {}).get("next_max_id")
        # استفاده از PK واقعیِ Data API (نه Graph IG User ID صفحهٔ رسمی مثل 178414...)
        data_ig_id = profile.ig_user_id or page.ig_user_id or ""
        fetched = 0
        used_username_fallback = False
        fallback_error: str | None = None
        try:
            if data_ig_id:
                while fetched < max_media:
                    self.budget.consume()
                    media_page, next_cursor = await self.provider.get_media_page(
                        data_ig_id, count=12, max_id=cursor
                    )
                    for m in media_page:
                        raw_item = await self._archive(page.id, "media", m.ig_media_id, m.raw)
                        if archiver and raw_item is not None and downloads < max_downloads:
                            all_urls = [*media_urls_from_raw(m.raw), *video_urls_from_raw(m.raw)]
                            saved = await archiver.archive_urls(raw_item, all_urls, max_per_item=20)
                            downloads += len(saved)
                        fetched += 1
                    cursor = next_cursor
                    page.sync_cursor = {"next_max_id": cursor}
                    if not cursor or not media_page:
                        break
            if (
                fetched == 0
                and not profile.is_private
                and (profile.media_count is None or profile.media_count > 0)
            ):
                edges = ((profile.raw or {}).get("edge_owner_to_timeline_media") or {}).get(
                    "edges"
                ) or []
                for ed in edges:
                    node = ed.get("node") if isinstance(ed, dict) else None
                    if not isinstance(node, dict):
                        continue
                    norm_node = self.provider._normalize_media(node)
                    if not norm_node.ig_media_id:
                        continue
                    raw_item = await self._archive(
                        page.id, "media", norm_node.ig_media_id, norm_node.raw
                    )
                    if archiver and raw_item is not None and downloads < max_downloads:
                        all_urls = [
                            *media_urls_from_raw(norm_node.raw),
                            *video_urls_from_raw(norm_node.raw),
                        ]
                        saved = await archiver.archive_urls(raw_item, all_urls, max_per_item=20)
                        downloads += len(saved)
                    fetched += 1
            if (
                fetched == 0
                and not profile.is_private
                and (profile.media_count is None or profile.media_count > 0)
            ):
                used_username_fallback = True
                self.budget.consume()
                try:
                    by_uname = await self.provider.get_media_by_username(
                        profile.username, count=min(max_media, 12)
                    )
                    for m in by_uname:
                        raw_item = await self._archive(page.id, "media", m.ig_media_id, m.raw)
                        if archiver and raw_item is not None and downloads < max_downloads:
                            all_urls = [*media_urls_from_raw(m.raw), *video_urls_from_raw(m.raw)]
                            saved = await archiver.archive_urls(raw_item, all_urls, max_per_item=20)
                            downloads += len(saved)
                        fetched += 1
                except Exception as exc:
                    fallback_error = f"{type(exc).__name__}: {exc}"
        except BudgetExceeded:
            page.sync_cursor = {"next_max_id": cursor}  # رزومه از همین‌جا
            await self.session.commit()
            raise
        finally:
            if archiver:
                await archiver.aclose()

        page.last_synced_at = utcnow()
        await self.session.commit()
        return {
            "username": profile.username,
            "profile_pk": profile.ig_user_id or None,
            "page_ig_user_id": page.ig_user_id,
            "is_private": profile.is_private,
            "media_count": profile.media_count,
            "fetched": fetched,
            "media_downloaded": downloads,
            "used_username_fallback": used_username_fallback,
            "fallback_error": fallback_error,
            "budget_remaining": self.budget.remaining,
        }

    async def _archive(
        self, page_id: int, kind: str, ig_id: str, raw: dict[str, Any]
    ) -> RawItem | None:
        """آرشیو خام + آپدیت در صورت تغییر — «منبع حقیقت اولیه»."""
        existing = (
            await self.session.execute(
                select(RawItem).where(
                    RawItem.page_id == page_id,
                    RawItem.kind == kind,
                    RawItem.ig_id == str(ig_id),
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.raw = raw
            existing.fetched_at = utcnow()
            return existing
        new_item = RawItem(page_id=page_id, kind=kind, ig_id=str(ig_id), raw=raw)
        self.session.add(new_item)
        await self.session.flush()
        return new_item
