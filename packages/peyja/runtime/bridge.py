"""پل کارگر بدون تونل (Split-Brain Bridge) بین هاست cPanel و Qwen روی WireGuard.

چرا وجود دارد؟
در هاست‌های اشتراکی cPanel (فاقد root و کرنل WireGuard)، سرور نمی‌تواند مستقیم به
IP داخلی `10.1.231.22:8000` متصل شود — مگر یک پروکسی HTTPS عمومی روی سرور مدل
قرار گیرد. این ماژول مسیر دوم (بدون نیاز به باز کردن پورت ورودی روی WireGuard)
را هم فراهم می‌کند: کلاینت داخل WireGuard کارهای معطل را از cPanel می‌گیرد، با
Qwen محلی استخراج می‌کند و JSON معتبر را به هاست برمی‌گرداند.
"""

from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings
from peyja.extract.pipeline import ExtractionPipeline
from peyja.extract.schema import SafeProductExtraction
from peyja.models import Evidence, MediaFile, RawItem


def verify_bridge_token(provided_token: str | None) -> bool:
    """احراز هویت ثابت‌زمان (constant-time) برای پل کارگر cPanel ↔ WireGuard."""
    expected = get_settings().effective_bridge_token
    if not expected or not provided_token:
        return False
    token = provided_token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return hmac.compare_digest(expected, token)


async def fetch_pending_bridge_jobs(
    session: AsyncSession,
    *,
    page_id: int | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """استخراج فهرست پست‌هایی که هنوز هیچ محصول/مدرک VLM ندارند برای پردازش توسط Qwen."""
    ev_sources = {
        str(sid)
        for (sid,) in (
            await session.execute(select(Evidence.source_id).where(Evidence.method.contains("vlm")))
        ).all()
        if sid
    }
    stmt = select(RawItem).order_by(RawItem.id.desc()).limit(max(1, min(limit * 4, 200)))
    if page_id is not None:
        stmt = stmt.where(RawItem.page_id == page_id)
    raws = (await session.execute(stmt)).scalars().all()

    jobs: list[dict[str, Any]] = []
    for item in raws:
        if str(item.ig_id) in ev_sources:
            continue
        raw = dict(item.raw or {})
        cap = raw.get("caption")
        if isinstance(cap, dict):
            cap = cap.get("text")
        mfs = (
            (await session.execute(select(MediaFile).where(MediaFile.raw_item_id == item.id)))
            .scalars()
            .all()
        )
        media_entries = []
        for mf in mfs[:12]:
            p = Path(mf.local_path)
            media_entries.append(
                {
                    "id": mf.id,
                    "local_path": mf.local_path,
                    "url_original": mf.url_original,
                    "exists": p.is_file(),
                    "ext": p.suffix.lower(),
                }
            )
        jobs.append(
            {
                "raw_item_id": item.id,
                "page_id": item.page_id,
                "ig_id": item.ig_id,
                "kind": item.kind,
                "caption": str(cap or ""),
                "media": media_entries,
            }
        )
        if len(jobs) >= limit:
            break
    return jobs


async def submit_bridge_extraction(
    session: AsyncSession,
    *,
    raw_item_id: int,
    vlm_payload: dict[str, Any],
    video_transcript: str | None = None,
) -> dict[str, Any]:
    """ذخیره نتیجه‌ی استخراج‌شده توسط Qwen روی WireGuard در پایپ‌لاین اصلی با قوانین ایمنی M1 و قانون ۵."""
    item = (
        await session.execute(select(RawItem).where(RawItem.id == raw_item_id))
    ).scalar_one_or_none()
    if item is None:
        raise ValueError(f"آیتم خام {raw_item_id} پیدا نشد")
    vlm = SafeProductExtraction.model_validate(vlm_payload)
    pipe = ExtractionPipeline(session, ai=None)
    stats = await pipe.process_raw_item(
        item,
        item.page_id,
        precomputed_vlm=vlm,
        video_transcript_override=video_transcript,
    )
    await session.flush()
    return {
        "ok": True,
        "raw_item_id": item.id,
        "ig_id": item.ig_id,
        "page_id": item.page_id,
        "stats": stats,
    }
