"""بودجه‌بان سهمیه (Quota Governor) و کنترلر هزینه (Cost Governor) — لایه L1/L7."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.models import AgentActionAudit, Order, SellerPolicy


def compute_sync_priority(
    *,
    p_new_post: float,
    commercial_value: float,
    ttl_expiry_risk: float,
    quota_pressure: float = 0.0,
) -> float:
    """فرمول اولویت‌بندی همگام‌سازی (بخش ۵.۳ سند نهایی):
    priority = P(پست جدید) + ارزش تجاری فیلد + ریسک انقضای TTL - فشار مصرف سهمیه.
    """
    score = (
        float(p_new_post) + float(commercial_value) + float(ttl_expiry_risk) - float(quota_pressure)
    )
    return round(max(0.0, min(3.0, score)), 4)


async def evaluate_quota_budget(
    session: AsyncSession,
    page_id: int,
    *,
    calls_used_24h: int = 0,
) -> dict[str, Any]:
    """برآورد سقف تماس مجاز متا (`4800 * impressions_24h` طبق مستندات رسمی) و ریسک نرخ."""
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()
    impressions = int(pol.impressions_24h) if pol is not None else 1000
    daily_limit = max(4800, 4800 * max(1, impressions // 100))
    ratio = round(calls_used_24h / daily_limit, 4)
    return {
        "page_id": page_id,
        "impressions_24h": impressions,
        "daily_api_budget": daily_limit,
        "calls_used_24h": calls_used_24h,
        "utilization_ratio": ratio,
        "throttle_active": ratio >= 0.85,
    }


async def evaluate_cost_governor(
    session: AsyncSession,
    page_id: int | None = None,
    *,
    usd_to_toman: int = 75_000,
    estimated_take_rate: float = 0.015,
) -> dict[str, Any]:
    """پایش «هزینه به ازای هر AICO» (بخش ۱۰.۳ و ۱۵ سند نهایی: >25% درآمد ⇒ هشدار و افت به مدل سبک)."""
    audit_stmt = select(func.coalesce(func.sum(AgentActionAudit.cost_micro_usd), 0))
    order_stmt = select(
        func.count(Order.id),
        func.coalesce(func.sum(Order.total_toman), 0),
    ).where(
        Order.agent_initiated.is_(True),
        Order.status.in_(("paid", "packed", "shipped", "delivered")),
    )
    if page_id is not None:
        audit_stmt = audit_stmt.where(AgentActionAudit.page_id == page_id)
        order_stmt = order_stmt.where(Order.page_id == page_id)

    total_micro_usd = int((await session.execute(audit_stmt)).scalar() or 0)
    aico_count, gmv_toman = (await session.execute(order_stmt)).one()
    aico_count = int(aico_count or 0)
    gmv_toman = int(gmv_toman or 0)

    total_cost_toman = round((total_micro_usd / 1_000_000.0) * usd_to_toman)
    est_revenue_toman = round(gmv_toman * estimated_take_rate)
    cost_ratio = round(total_cost_toman / est_revenue_toman, 4) if est_revenue_toman > 0 else 0.0
    return {
        "total_micro_usd": total_micro_usd,
        "total_cost_toman": total_cost_toman,
        "aico_count": aico_count,
        "aico_gmv_toman": gmv_toman,
        "cost_per_aico_toman": round(total_cost_toman / aico_count) if aico_count else 0,
        "cost_to_revenue_ratio": cost_ratio,
        "cascade_degrade_recommended": est_revenue_toman > 0 and cost_ratio > 0.25,
    }
