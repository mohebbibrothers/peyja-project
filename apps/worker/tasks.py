"""کارگر ناهمگام پس‌زمینه (Arq-ready Worker + Adaptive Poller + Maintenance + Outbox Flush)."""

from __future__ import annotations

from typing import Any

from peyja.db import ensure_schema, get_session_factory
from peyja.extract.pipeline import ExtractionPipeline
from peyja.provider.llm import get_ai_provider
from peyja.runtime.queue import (
    OutboxMessage,
    flush_outbox,
    plan_adaptive_sync_schedule,
    run_maintenance_sweep,
)


async def process_extraction(page_id: int) -> dict[str, Any]:
    """استخراج یک پیج با مدیریت ایمن AI و نشست دیتابیس."""
    await ensure_schema()
    factory = get_session_factory()
    ai = get_ai_provider()
    try:
        async with factory() as session:
            pipeline = ExtractionPipeline(session, ai=ai)
            stats = await pipeline.run_for_page(page_id)
            await session.commit()
            return stats
    finally:
        await ai.aclose()


async def run_scheduled_cycle(max_pages: int = 5) -> dict[str, Any]:
    """یک چرخه‌ی کامل worker: جاروگر TTL/رزرو ← برنامه‌ریز هوشمند ← ارسال Outbox آفلاین."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        maint = await run_maintenance_sweep(session)
        schedule = await plan_adaptive_sync_schedule(session)

        async def _dispatch(msg: OutboxMessage) -> bool:
            if msg.channel in ("dm", "private_reply") and msg.payload.get("dry_run"):
                return True
            return msg.channel == "marketplace_sync"

        outbox_res = await flush_outbox(session, _dispatch)
        await session.commit()
    return {
        "maintenance": maint,
        "scheduled_pages": schedule[:max_pages],
        "outbox": outbox_res,
    }


async def extract_all_pending_pages() -> dict[int, dict[str, Any]]:
    """اجرای پایپ‌لاین استخراج روی همه پیج‌هایی که هنوز محصولی ندارند (گام داده‌ای قانون ۱)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        schedule = await plan_adaptive_sync_schedule(session)
        target_ids = [int(x["page_id"]) for x in schedule if int(x["unextracted_raws"]) > 0]
    results: dict[int, dict[str, Any]] = {}
    for pid in target_ids:
        results[pid] = await process_extraction(pid)
    return results
