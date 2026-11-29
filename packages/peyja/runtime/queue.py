"""صف کار ناهمگام، زمان‌بند هوشمند سهمیه‌آگاه (Smart Poller)، جاروگر TTL و Outbox مقاوم در قطعی اینترنت (§15)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import is_offer_stale
from peyja.commerce.orders import release_expired_reservations
from peyja.models import Offer, OutboxMessage, Page, Product, RawItem, utcnow
from peyja.runtime.governor import compute_sync_priority, evaluate_quota_budget


async def enqueue_outbox(
    session: AsyncSession,
    *,
    channel: str,
    payload: dict[str, Any],
    page_id: int | None = None,
    idempotency_key: str | None = None,
) -> OutboxMessage:
    """صف پایدار Offline-First: حتی در قطعی اینترنت یا API متا هیچ اکشنی گم نمی‌شود."""
    idem = idempotency_key or f"obx_{uuid.uuid4().hex[:16]}"
    existing = (
        await session.execute(select(OutboxMessage).where(OutboxMessage.idempotency_key == idem))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    row = OutboxMessage(
        page_id=page_id,
        channel=channel[:32],
        idempotency_key=idem,
        payload=payload,
        status="pending",
    )
    session.add(row)
    await session.flush()
    return row


async def flush_outbox(
    session: AsyncSession,
    dispatcher: Callable[[OutboxMessage], Awaitable[bool]],
    *,
    max_attempts: int = 5,
    limit: int = 50,
) -> dict[str, int]:
    """ارسال یا بازتلاش نمایی پیام‌های Outbox وقتی شبکه/سرویس در دسترس است."""
    now = utcnow()
    rows = (
        (
            await session.execute(
                select(OutboxMessage)
                .where(OutboxMessage.status.in_(("pending", "failed")))
                .order_by(OutboxMessage.id.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    sent = 0
    retried = 0
    dead = 0
    for row in rows:
        nxt = (
            row.next_attempt_at
            if row.next_attempt_at.tzinfo is not None
            else row.next_attempt_at.replace(tzinfo=dt.UTC)
        )
        if nxt > now:
            continue
        row.attempts = int(row.attempts or 0) + 1
        try:
            ok = await dispatcher(row)
        except Exception as err:
            ok = False
            row.last_error = str(err)[:500]
        if ok:
            row.status = "sent"
            sent += 1
        elif row.attempts >= max_attempts:
            row.status = "dead"
            dead += 1
        else:
            row.status = "failed"
            backoff_sec = min(3600, 15 * (2 ** (row.attempts - 1)))
            row.next_attempt_at = now + dt.timedelta(seconds=backoff_sec)
            retried += 1
    await session.flush()
    return {"sent": sent, "retried": retried, "dead": dead}


async def expire_stale_offers(session: AsyncSession) -> int:
    """بستن خودکار Offerهای منقضی‌شده طبق TTL (۲۴ ساعت قیمت / ۶ ساعت موجودی)."""
    offers = (await session.execute(select(Offer).where(Offer.stale.is_(False)))).scalars().all()
    expired = 0
    for off in offers:
        if is_offer_stale(off):
            off.stale = True
            expired += 1
    if expired:
        await session.flush()
    return expired


async def plan_adaptive_sync_schedule(session: AsyncSession) -> list[dict[str, Any]]:
    """محاسبه‌ی اولویت همگام‌سازی پیج‌ها بر اساس ارزش تجاری، ریسک TTL و فشار سهمیه متا (§5.3)."""
    pages = (await session.execute(select(Page).order_by(Page.id.asc()))).scalars().all()
    plan: list[dict[str, Any]] = []
    for pg in pages:
        quota = await evaluate_quota_budget(session, pg.id)
        prods = (
            (await session.execute(select(Product).where(Product.page_id == pg.id))).scalars().all()
        )
        raws = (
            (await session.execute(select(RawItem).where(RawItem.page_id == pg.id))).scalars().all()
        )
        pressure = min(
            1.0,
            float(quota.get("calls_used_24h", 0))
            / max(1, int(quota.get("daily_api_budget", 4800))),
        )
        comm_val = min(1.0, len(prods) / 25.0)
        ttl_risk = 0.8 if len(raws) > len(prods) else 0.35
        prio = compute_sync_priority(
            p_new_post=0.6 if raws else 0.3,
            commercial_value=comm_val,
            ttl_expiry_risk=ttl_risk,
            quota_pressure=pressure,
        )
        plan.append(
            {
                "page_id": pg.id,
                "username": pg.username,
                "priority": prio,
                "quota_pressure": round(pressure, 3),
                "unextracted_raws": max(0, len(raws) - len(prods)),
            }
        )
    plan.sort(key=lambda x: float(x["priority"]), reverse=True)
    return plan


async def run_maintenance_sweep(session: AsyncSession) -> dict[str, int]:
    """جاروگر دوره‌ای: آزادسازی رزروهای منقضی + منقضی‌سازی TTL پیشنهادهای کهنه."""
    rsv_released = await release_expired_reservations(session)
    offers_expired = await expire_stale_offers(session)
    return {"reservations_released": rsv_released, "offers_expired": offers_expired}
