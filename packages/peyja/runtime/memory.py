"""حافظه‌ی ۴-لایه‌ی ایجنت (L3 — §2.3 و §4.1 سند نهایی):
1. Working State (سبد، نیت، مرحله‌ی فعلی گفتگو)
2. Conversation Summary (خلاصه‌ی فشرده برای مکالمه‌های طولانی بدون انفجار توکن)
3. Task Artifacts (سفارش‌ها، رزروها، مذاکرات A2A)
4. Long-Term Org & Buyer Memory (ترجیحات خریدار + سیاست فروشنده)
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.models import ConversationMemory, SellerPolicy, utcnow


async def load_agent_memory(
    session: AsyncSession, *, page_id: int, ig_user_id: str
) -> dict[str, Any]:
    """بارگذاری یکپارچه‌ی هر ۴ لایه‌ی حافظه برای مکالمه یا مذاکره‌ی ایجنتی."""
    mem = (
        await session.execute(
            select(ConversationMemory).where(
                ConversationMemory.page_id == page_id,
                ConversationMemory.ig_user_id == ig_user_id,
            )
        )
    ).scalar_one_or_none()
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()

    return {
        "working_state": dict(mem.working_state or {}) if mem else {},
        "summary_fa": mem.summary_fa if mem else None,
        "artifacts": dict(mem.artifacts or {}) if mem else {},
        "buyer_preferences": dict(mem.buyer_preferences or {}) if mem else {},
        "org_policy": {
            "autonomy_level": pol.autonomy_level if pol else "A2",
            "max_discount_pct": pol.max_discount_pct if pol else 0.0,
            "return_window_days": pol.return_window_days if pol else 7,
        },
    }


async def upsert_agent_memory(
    session: AsyncSession,
    *,
    page_id: int,
    ig_user_id: str,
    working_patch: dict[str, Any] | None = None,
    summary_fa: str | None = None,
    artifact_patch: dict[str, Any] | None = None,
    preference_patch: dict[str, Any] | None = None,
) -> ConversationMemory:
    """به‌روزرسانی لایه‌ای حافظه بدون بازنویسی کل آبجکت‌های قبلی."""
    mem = (
        await session.execute(
            select(ConversationMemory).where(
                ConversationMemory.page_id == page_id,
                ConversationMemory.ig_user_id == ig_user_id,
            )
        )
    ).scalar_one_or_none()
    if mem is None:
        mem = ConversationMemory(page_id=page_id, ig_user_id=ig_user_id)
        session.add(mem)
        await session.flush()

    if working_patch:
        ws = dict(mem.working_state or {})
        ws.update(working_patch)
        mem.working_state = ws
    if summary_fa is not None:
        mem.summary_fa = summary_fa[:2000]
    if artifact_patch:
        art = dict(mem.artifacts or {})
        art.update(artifact_patch)
        mem.artifacts = art
    if preference_patch:
        pref = dict(mem.buyer_preferences or {})
        pref.update(preference_patch)
        mem.buyer_preferences = pref
    mem.updated_at = utcnow()
    await session.flush()
    return mem
