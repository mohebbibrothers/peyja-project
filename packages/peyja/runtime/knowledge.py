"""پروتکل دانش L3 («یک‌بار بپرس، همیشه بدان») + سیاست به‌عنوان کد (`SellerPolicy`)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.models import (
    Evidence,
    KnowledgeRequest,
    Offer,
    Product,
    SellerPolicy,
    Variant,
    utcnow,
)

DEFAULT_CHANNEL_FEES: dict[str, float] = {
    "storefront": 0.0,
    "ig_dm": 0.0,
    "telegram": 0.0,
    "mcp": 0.0,
    "torob": 0.03,
    "basalam": 0.07,
}


async def get_or_create_seller_policy(session: AsyncSession, page_id: int) -> SellerPolicy:
    """دریافت یا ساخت سیاست پیش‌فرض فروشنده (بدون دست‌کاری داده‌های قبلی)."""
    row = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()
    if row is None:
        row = SellerPolicy(
            page_id=page_id,
            autonomy_level="A2",
            kill_switch=False,
            impressions_24h=1000,
            shipping_tehran_toman=65_000,
            shipping_other_toman=85_000,
            free_shipping_threshold_toman=1_500_000,
            return_window_days=7,
            max_discount_pct=5.0,
            escrow_enabled=True,
            channel_fees=dict(DEFAULT_CHANNEL_FEES),
            policies_json={
                "authenticity": "تضمین اصالت کالا",
                "packaging": "بسته‌بندی ایمن و ضدضربه",
            },
        )
        session.add(row)
        await session.flush()
    return row


async def update_seller_policy(
    session: AsyncSession,
    page_id: int,
    *,
    autonomy_level: str | None = None,
    kill_switch: bool | None = None,
    shipping_tehran_toman: int | None = None,
    shipping_other_toman: int | None = None,
    free_shipping_threshold_toman: int | None = None,
    return_window_days: int | None = None,
    max_discount_pct: float | None = None,
    escrow_enabled: bool | None = None,
    extra_policies: dict[str, Any] | None = None,
) -> SellerPolicy:
    """به‌روزرسانی سیاست‌های فروشنده با حفظ قیدهای مجاز."""
    pol = await get_or_create_seller_policy(session, page_id)
    if autonomy_level is not None:
        if autonomy_level not in ("A0", "A1", "A2", "A3", "A4"):
            raise ValueError(f"سطح خودمختاری نامعتبر: {autonomy_level}")
        pol.autonomy_level = autonomy_level
    if kill_switch is not None:
        pol.kill_switch = bool(kill_switch)
    if shipping_tehran_toman is not None:
        pol.shipping_tehran_toman = max(0, int(shipping_tehran_toman))
    if shipping_other_toman is not None:
        pol.shipping_other_toman = max(0, int(shipping_other_toman))
    if free_shipping_threshold_toman is not None:
        pol.free_shipping_threshold_toman = (
            max(0, int(free_shipping_threshold_toman))
            if free_shipping_threshold_toman >= 0
            else None
        )
    if return_window_days is not None:
        pol.return_window_days = max(0, min(90, int(return_window_days)))
    if max_discount_pct is not None:
        pol.max_discount_pct = max(0.0, min(50.0, float(max_discount_pct)))
    if escrow_enabled is not None:
        pol.escrow_enabled = bool(escrow_enabled)
    if extra_policies:
        merged = dict(pol.policies_json or {})
        merged.update(extra_policies)
        pol.policies_json = merged
    pol.updated_at = utcnow()
    await session.flush()
    return pol


async def record_knowledge_gap(
    session: AsyncSession,
    *,
    page_id: int,
    topic: str,
    question_fa: str,
    product_id: int | None = None,
    urgency: str = "normal",
) -> KnowledgeRequest:
    """ثبت و تجمیع شکاف دانش: به‌جای پرسیدن تکراری، شمارنده‌ی مکالماتِ معطل را بالا می‌برد."""
    q_stmt = select(KnowledgeRequest).where(
        KnowledgeRequest.page_id == page_id,
        KnowledgeRequest.topic == topic,
        KnowledgeRequest.status == "open",
    )
    if product_id is not None:
        q_stmt = q_stmt.where(KnowledgeRequest.product_id == product_id)
    else:
        q_stmt = q_stmt.where(KnowledgeRequest.product_id.is_(None))
    existing = (await session.execute(q_stmt.limit(1))).scalars().first()
    if existing is not None:
        existing.blocking_conversations += 1
        if urgency == "high":
            existing.urgency = "high"
        await session.flush()
        return existing

    row = KnowledgeRequest(
        page_id=page_id,
        topic=topic,
        question_fa=question_fa.strip()[:500],
        product_id=product_id,
        blocking_conversations=1,
        urgency=urgency if urgency in ("low", "normal", "high") else "normal",
        status="open",
    )
    session.add(row)
    await session.flush()
    return row


async def list_knowledge_queue(
    session: AsyncSession,
    *,
    page_id: int | None = None,
    status: str = "open",
    limit: int = 30,
) -> list[dict[str, Any]]:
    """صف تجمیعی اولویت‌دار: «۳ چیز را بگو تا N مکالمه بسته شود»."""
    stmt = select(KnowledgeRequest).where(KnowledgeRequest.status == status)
    if page_id is not None:
        stmt = stmt.where(KnowledgeRequest.page_id == page_id)
    stmt = stmt.order_by(
        KnowledgeRequest.blocking_conversations.desc(), KnowledgeRequest.id.desc()
    ).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "page_id": r.page_id,
            "topic": r.topic,
            "question_fa": r.question_fa,
            "product_id": r.product_id,
            "blocking_conversations": r.blocking_conversations,
            "urgency": r.urgency,
            "status": r.status,
            "answer_text": r.answer_text,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def answer_knowledge_request(
    session: AsyncSession,
    req_id: int,
    *,
    answer_text: str,
    price_toman: int | None = None,
    reviewer: str = "seller",
) -> dict[str, Any] | None:
    """پاسخ فروشنده به شکاف دانش → تبدیل خودکار به Policy-as-Code یا Offer تأییدشده."""
    req = (
        await session.execute(select(KnowledgeRequest).where(KnowledgeRequest.id == req_id))
    ).scalar_one_or_none()
    if req is None:
        return None
    req.answer_text = answer_text.strip()
    req.status = "answered"
    req.answered_at = utcnow()

    pol = await get_or_create_seller_policy(session, req.page_id)
    merged = dict(pol.policies_json or {})
    merged[req.topic] = req.answer_text
    pol.policies_json = merged
    pol.updated_at = utcnow()

    if req.product_id is not None and price_toman and price_toman > 0:
        prod = (
            await session.execute(select(Product).where(Product.id == req.product_id))
        ).scalar_one_or_none()
        if prod is not None:
            prod.status = "confirmed"
            var = (
                (await session.execute(select(Variant).where(Variant.product_id == prod.id)))
                .scalars()
                .first()
            )
            if var is None:
                var = Variant(product_id=prod.id, options=None)
                session.add(var)
                await session.flush()
            offer = Offer(
                variant_id=var.id,
                price_minor=int(price_toman),
                stock_state="in_stock",
                valid_from=utcnow(),
                ttl_hours=24,
                stale=False,
            )
            session.add(offer)
            await session.flush()
            session.add(
                Evidence(
                    offer_id=offer.id,
                    product_id=prod.id,
                    source_type="seller_echo",
                    source_id=f"knowledge:{req.id}",
                    method="knowledge_answer",
                    confidence=1.0,
                    verified_by=reviewer,
                    verified_at=utcnow(),
                )
            )
    await session.flush()
    return {
        "id": req.id,
        "topic": req.topic,
        "status": req.status,
        "blocking_conversations": req.blocking_conversations,
        "answer_text": req.answer_text,
    }
