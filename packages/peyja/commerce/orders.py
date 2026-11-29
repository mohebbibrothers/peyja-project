"""ماشین حالت سفارش، رزرو موجودی و هسته‌ی قطعی قیمت/تخفیف/ارسال (L6 — عدد از کد، نه LLM)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import is_offer_stale
from peyja.models import (
    InventoryReservation,
    Offer,
    Order,
    OrderEvent,
    Product,
    SellerPolicy,
    Variant,
    utcnow,
)
from peyja.runtime.knowledge import get_or_create_seller_policy

VALID_ORDER_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"reserved", "awaiting_payment", "cancelled"},
    "reserved": {"awaiting_payment", "paid", "cancelled"},
    "awaiting_payment": {"paid", "cancelled"},
    "paid": {"packed", "shipped", "cancelled", "disputed"},
    "packed": {"shipped", "cancelled", "disputed"},
    "shipped": {"delivered", "returned", "disputed"},
    "delivered": {"returned", "disputed"},
    "returned": set(),
    "disputed": set(),
    "cancelled": set(),
}


class OrderError(ValueError):
    """خطای منطقی/تراکنشی در جریان سفارش یا رزرو موجودی."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def compute_order_totals(
    *,
    unit_price_toman: int,
    quantity: int,
    buyer_city: str,
    policy: SellerPolicy,
    discount_pct: float = 0.0,
    buyer_fee_pct: float = 0.0,
) -> dict[str, int]:
    """محاسبه‌ی ۱۰۰٪ قطعی سبد خرید، تخفیف کریدوری، کرایه‌ی ارسال و کارمزد حفاظت خریدار (هرگز توسط LLM)."""
    if unit_price_toman <= 0:
        raise OrderError("invalid_price", "قیمت واحد نامعتبر است.")
    if quantity <= 0 or quantity > 100:
        raise OrderError("invalid_qty", "تعداد سفارش باید بین ۱ تا ۱۰۰ باشد.")
    req_disc = max(0.0, float(discount_pct))
    max_disc = float(policy.max_discount_pct or 0.0)
    if req_disc > max_disc + 1e-6:
        raise OrderError(
            "discount_exceeds_corridor",
            f"تخفیف درخواستی ({req_disc}٪) از سقف کریدور فروشنده ({max_disc}٪) بیشتر است.",
        )
    subtotal = int(unit_price_toman) * int(quantity)
    discount_toman = round(subtotal * (req_disc / 100.0))
    net_subtotal = subtotal - discount_toman
    eff_buyer_fee_pct = max(0.0, min(10.0, float(buyer_fee_pct)))
    buyer_fee_toman = round(net_subtotal * (eff_buyer_fee_pct / 100.0))

    free_thr = policy.free_shipping_threshold_toman
    if free_thr is not None and net_subtotal >= int(free_thr):
        shipping = 0
    else:
        city_clean = (buyer_city or "").strip()
        is_tehran = city_clean in ("تهران", "tehran", "Tehran", "")
        shipping = int(policy.shipping_tehran_toman if is_tehran else policy.shipping_other_toman)
    return {
        "unit_price_toman": int(unit_price_toman),
        "subtotal_toman": subtotal,
        "discount_toman": discount_toman,
        "shipping_toman": shipping,
        "buyer_fee_toman": buyer_fee_toman,
        "total_toman": net_subtotal + shipping + buyer_fee_toman,
    }


async def _load_verified_variant(
    session: AsyncSession, variant_id: int
) -> tuple[Product, Variant, Offer]:
    var = (
        await session.execute(select(Variant).where(Variant.id == variant_id))
    ).scalar_one_or_none()
    if var is None:
        raise OrderError("variant_not_found", "واریانت محصول پیدا نشد.")
    prod = (
        await session.execute(select(Product).where(Product.id == var.product_id))
    ).scalar_one_or_none()
    if prod is None or prod.status != "confirmed":
        raise OrderError(
            "product_unverified",
            "کالا هنوز توسط فروشنده تأیید نشده و اجازه‌ی فروش ندارد (قانون صفر).",
        )
    offer = (
        (
            await session.execute(
                select(Offer).where(Offer.variant_id == var.id).order_by(Offer.id.desc())
            )
        )
        .scalars()
        .first()
    )
    if offer is None or not offer.price_minor or offer.price_minor <= 0:
        raise OrderError("offer_missing_price", "قیمت معتبر برای این محصول ثبت نشده است.")
    if is_offer_stale(offer):
        raise OrderError("offer_stale", "قیمت/موجودی محصول منقضی شده و نیازمند تأیید تازگی است.")
    if offer.stock_state == "out_of_stock":
        raise OrderError("out_of_stock", "این محصول در حال حاضر ناموجود است.")
    return prod, var, offer


async def _active_reserved_qty(
    session: AsyncSession, variant_id: int, *, exclude_reservation_id: int | None = None
) -> int:
    rows = (
        (
            await session.execute(
                select(InventoryReservation).where(
                    InventoryReservation.variant_id == variant_id,
                    InventoryReservation.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    now = utcnow()
    total = 0
    for r in rows:
        if exclude_reservation_id is not None and r.id == exclude_reservation_id:
            continue
        exp = (
            r.expires_at if r.expires_at.tzinfo is not None else r.expires_at.replace(tzinfo=dt.UTC)
        )
        if exp > now:
            total += int(r.quantity)
    return total


async def release_expired_reservations(session: AsyncSession) -> int:
    """آزادسازی رزروهای منقضی‌شده تا موجودی مسدود باقی نماند (M5 Unified Inventory)."""
    rows = (
        (
            await session.execute(
                select(InventoryReservation).where(InventoryReservation.status == "active")
            )
        )
        .scalars()
        .all()
    )
    now = utcnow()
    released = 0
    for r in rows:
        exp = (
            r.expires_at if r.expires_at.tzinfo is not None else r.expires_at.replace(tzinfo=dt.UTC)
        )
        if exp <= now:
            r.status = "expired"
            released += 1
    if released:
        await session.flush()
    return released


async def create_reservation(
    session: AsyncSession,
    *,
    variant_id: int,
    quantity: int = 1,
    buyer_ref: str,
    channel: str = "storefront",
    ttl_minutes: int = 15,
    idempotency_key: str | None = None,
) -> InventoryReservation:
    """ایجاد رزرو زمان‌دار و Idempotent روی واریانت تأییدشده با قفل موجودی `on_hand`."""
    if quantity <= 0 or quantity > 50:
        raise OrderError("invalid_qty", "تعداد رزرو نامعتبر است.")
    idem = idempotency_key or f"rsv_{uuid.uuid4().hex[:16]}"
    existing = (
        await session.execute(
            select(InventoryReservation).where(InventoryReservation.idempotency_key == idem)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    _, var, _ = await _load_verified_variant(session, variant_id)
    if var.on_hand is not None:
        reserved = await _active_reserved_qty(session, variant_id)
        avail = int(var.on_hand) - reserved
        if quantity > avail:
            raise OrderError(
                "insufficient_stock",
                f"موجودی قابل‌رزرو ({max(0, avail)}) کمتر از تعداد درخواستی ({quantity}) است.",
            )
    rsv = InventoryReservation(
        variant_id=variant_id,
        quantity=quantity,
        buyer_ref=buyer_ref[:96],
        channel=channel[:24],
        idempotency_key=idem,
        status="active",
        expires_at=utcnow() + dt.timedelta(minutes=max(1, min(120, ttl_minutes))),
    )
    session.add(rsv)
    await session.flush()
    return rsv


async def create_order(
    session: AsyncSession,
    *,
    variant_id: int | None = None,
    reservation_id: int | None = None,
    quantity: int = 1,
    buyer_id: str,
    buyer_name: str | None = None,
    buyer_phone: str | None = None,
    buyer_city: str = "تهران",
    channel: str = "storefront",
    agent_id: str | None = None,
    agent_initiated: bool = True,
    discount_pct: float = 0.0,
    buyer_fee_pct: float = 0.0,
    idempotency_key: str | None = None,
) -> Order:
    """ثبت سفارش Idempotent با محاسبه‌ی قطعی، قید کریدور تخفیف و ثبت OrderEvent."""
    idem = idempotency_key or f"ord_{uuid.uuid4().hex[:16]}"
    existing = (
        await session.execute(select(Order).where(Order.idempotency_key == idem))
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    rsv: InventoryReservation | None = None
    eff_variant_id = variant_id
    eff_qty = quantity
    if reservation_id is not None:
        rsv = (
            await session.execute(
                select(InventoryReservation).where(InventoryReservation.id == reservation_id)
            )
        ).scalar_one_or_none()
        if rsv is None:
            raise OrderError("reservation_not_found", "رزرو پیدا نشد.")
        exp = (
            rsv.expires_at
            if rsv.expires_at.tzinfo is not None
            else rsv.expires_at.replace(tzinfo=dt.UTC)
        )
        if rsv.status != "active" or utcnow() > exp:
            rsv.status = "expired" if utcnow() > exp and rsv.status == "active" else rsv.status
            raise OrderError("reservation_expired", "مهلت رزرو به پایان رسیده یا مصرف شده است.")
        if eff_variant_id is not None and int(eff_variant_id) != int(rsv.variant_id):
            raise OrderError("variant_mismatch", "شناسه واریانت با رزرو تطابق ندارد.")
        eff_variant_id = rsv.variant_id
        eff_qty = rsv.quantity

    if eff_variant_id is None:
        raise OrderError("missing_variant", "شناسه واریانت یا رزرو الزامی است.")

    prod, var, offer = await _load_verified_variant(session, eff_variant_id)
    if var.on_hand is not None:
        reserved = await _active_reserved_qty(
            session, var.id, exclude_reservation_id=rsv.id if rsv else None
        )
        avail = int(var.on_hand) - reserved
        if eff_qty > avail:
            raise OrderError(
                "insufficient_stock",
                f"موجودی واقعی ({max(0, avail)}) برای ثبت {eff_qty} عدد کافی نیست.",
            )
        var.on_hand = int(var.on_hand) - int(eff_qty)
        var.version = int(var.version or 1) + 1
    policy = await get_or_create_seller_policy(session, prod.page_id)
    if policy.kill_switch:
        raise OrderError("kill_switch_active", "فروش خودکار برای این فروشگاه موقتاً متوقف است.")
    if agent_initiated and policy.autonomy_level == "A0":
        raise OrderError(
            "autonomy_observe_only", "سطح A0 (فقط مشاهده) فعال است؛ ثبت سفارش ایجنتی مجاز نیست."
        )

    totals = compute_order_totals(
        unit_price_toman=int(offer.price_minor or 0),
        quantity=eff_qty,
        buyer_city=buyer_city,
        policy=policy,
        discount_pct=discount_pct,
        buyer_fee_pct=buyer_fee_pct,
    )
    initial_status = (
        "draft" if (agent_initiated and policy.autonomy_level == "A1") else "awaiting_payment"
    )
    order_no = f"PJ-{uuid.uuid4().hex[:8].upper()}"
    order = Order(
        order_no=order_no,
        page_id=prod.page_id,
        reservation_id=rsv.id if rsv else None,
        buyer_id=buyer_id[:96],
        buyer_name=buyer_name,
        buyer_phone=buyer_phone,
        buyer_city=buyer_city or "تهران",
        channel=channel[:24],
        autonomy_tier=policy.autonomy_level,
        agent_id=agent_id,
        agent_initiated=agent_initiated,
        status=initial_status,
        subtotal_toman=totals["subtotal_toman"],
        discount_toman=totals["discount_toman"],
        shipping_toman=totals["shipping_toman"],
        buyer_fee_toman=totals["buyer_fee_toman"],
        total_toman=totals["total_toman"],
        escrow_held=bool(policy.escrow_enabled),
        idempotency_key=idem,
        items_snapshot=[
            {
                "product_id": prod.id,
                "variant_id": var.id,
                "title_fa": prod.title_fa,
                "unit_price_toman": totals["unit_price_toman"],
                "quantity": eff_qty,
            }
        ],
    )
    session.add(order)
    await session.flush()
    if rsv is not None:
        rsv.status = "converted"
    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=None,
            to_status=initial_status,
            actor=agent_id or channel,
            note="ثبت پیش‌نویس در حالت A1" if initial_status == "draft" else "ثبت سفارش جدید",
            meta={"totals": totals},
        )
    )
    await session.flush()
    return order


async def verify_and_mark_paid(
    session: AsyncSession,
    order_no: str,
    *,
    payment_ref: str,
    paid_amount_toman: int,
    actor: str = "payment_gateway",
) -> Order:
    """تطبیق سمت سرور مبلغ پرداخت‌شده با مبلغ سفارش (ضد رسید جعلی)."""
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        raise OrderError("order_not_found", "سفارش پیدا نشد.")
    if order.status == "paid":
        return order
    if "paid" not in VALID_ORDER_TRANSITIONS.get(order.status, set()):
        raise OrderError(
            "invalid_transition", f"امکان ثبت پرداخت در وضعیت «{order.status}» وجود ندارد."
        )
    if int(paid_amount_toman) != int(order.total_toman):
        raise OrderError(
            "amount_mismatch",
            f"مبلغ پرداختی ({paid_amount_toman:,}) با جمع کل سفارش ({order.total_toman:,}) برابر نیست.",
        )
    prev = order.status
    order.status = "paid"
    order.payment_ref = payment_ref[:96]
    order.updated_at = utcnow()
    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=prev,
            to_status="paid",
            actor=actor,
            note=f"تأیید پرداخت بانکی ({payment_ref})",
            meta={"paid_amount_toman": paid_amount_toman},
        )
    )
    await session.flush()
    return order


async def transition_order_status(
    session: AsyncSession,
    order_no: str,
    to_status: str,
    *,
    actor: str = "seller",
    tracking_code: str | None = None,
    note: str | None = None,
) -> Order:
    """گذار قطعی وضعیت سفارش روی ماشین حالت با ثبت Event تغییرناپذیر."""
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        raise OrderError("order_not_found", "سفارش پیدا نشد.")
    allowed = VALID_ORDER_TRANSITIONS.get(order.status, set())
    if to_status not in allowed:
        raise OrderError(
            "invalid_transition",
            f"تغییر وضعیت از «{order.status}» به «{to_status}» مجاز نیست.",
        )
    prev = order.status
    order.status = to_status
    if tracking_code:
        order.tracking_code = tracking_code[:64]
    if to_status in ("delivered", "cancelled", "returned"):
        order.escrow_held = False
    order.updated_at = utcnow()
    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=prev,
            to_status=to_status,
            actor=actor,
            note=note,
            meta={"tracking_code": tracking_code} if tracking_code else {},
        )
    )
    await session.flush()
    return order


def serialize_order(order: Order, events: Sequence[OrderEvent] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": order.id,
        "order_no": order.order_no,
        "page_id": order.page_id,
        "buyer_id": order.buyer_id,
        "buyer_city": order.buyer_city,
        "channel": order.channel,
        "agent_initiated": order.agent_initiated,
        "status": order.status,
        "subtotal_toman": order.subtotal_toman,
        "discount_toman": order.discount_toman,
        "shipping_toman": order.shipping_toman,
        "buyer_fee_toman": int(getattr(order, "buyer_fee_toman", 0) or 0),
        "total_toman": order.total_toman,
        "escrow_held": order.escrow_held,
        "payment_ref": order.payment_ref,
        "tracking_code": order.tracking_code,
        "items": order.items_snapshot,
        "created_at": order.created_at.isoformat() if order.created_at else None,
    }
    if events is not None:
        out["events"] = [
            {
                "from_status": ev.from_status,
                "to_status": ev.to_status,
                "actor": ev.actor,
                "note": ev.note,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ]
    return out


async def list_orders(
    session: AsyncSession,
    *,
    page_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    stmt = select(Order).order_by(Order.id.desc()).limit(limit)
    if page_id is not None:
        stmt = stmt.where(Order.page_id == page_id)
    if status:
        stmt = stmt.where(Order.status == status)
    rows = (await session.execute(stmt)).scalars().all()
    return [serialize_order(o) for o in rows]


async def request_order_return(
    session: AsyncSession,
    order_no: str,
    *,
    reason: str,
    evidence: list[str] | None = None,
    actor: str = "buyer",
) -> Order:
    """ثبت درخواست مرجوعی/اختلاف با مدرک (بخش ۹.۵ سند نهایی: request_return)."""
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        raise OrderError("order_not_found", "سفارش پیدا نشد.")
    target = "returned" if order.status in ("shipped", "delivered") else "disputed"
    if target not in VALID_ORDER_TRANSITIONS.get(order.status, set()):
        raise OrderError(
            "invalid_transition",
            f"درخواست مرجوعی در وضعیت «{order.status}» مجاز نیست.",
        )
    prev = order.status
    order.status = target
    order.escrow_held = False
    order.updated_at = utcnow()
    session.add(
        OrderEvent(
            order_id=order.id,
            from_status=prev,
            to_status=target,
            actor=actor,
            note=f"درخواست مرجوعی/اختلاف: {reason[:200]}",
            meta={"reason": reason, "evidence": list(evidence or ())},
        )
    )
    await session.flush()
    return order


async def get_order_detail(session: AsyncSession, order_no: str) -> dict[str, Any] | None:
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        return None
    events = (
        (
            await session.execute(
                select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id)
            )
        )
        .scalars()
        .all()
    )
    return serialize_order(order, events)
