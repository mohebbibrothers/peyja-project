"""لایه پرداخت (IPG زرین‌پال + درگاه امضاشده Sandbox) و دفترکل مالی فروشنده (M7 Finance)."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.commerce.orders import OrderError, verify_and_mark_paid
from peyja.config import get_settings
from peyja.models import Order, SellerPolicy
from peyja.runtime.knowledge import DEFAULT_CHANNEL_FEES


@dataclass(frozen=True)
class PaymentIntent:
    order_no: str
    authority: str
    payment_url: str
    amount_toman: int
    signature: str
    gateway: str


def sign_payment_authority(order_no: str, amount_toman: int, authority: str, secret: str) -> str:
    """امضای HMAC-SHA256 برای اطمینان از دست‌نخوردگی مبلغ و سفارش در callback."""
    msg = f"{order_no}:{amount_toman}:{authority}".encode()
    return hmac.new((secret or "peyja-dev-ipg").encode("utf-8"), msg, hashlib.sha256).hexdigest()


class ZarinpalGateway:
    """آداپتر استاندارد درگاه پرداخت زرین‌پال v4 (تبدیل خودکار تومان → ریال و تأیید سمت سرور)."""

    def __init__(self, merchant_id: str, *, sandbox: bool = False) -> None:
        self.merchant_id = merchant_id
        host = "sandbox.zarinpal.com" if sandbox else "payment.zarinpal.com"
        self.api_base = f"https://{host}/pg/v4/payment"
        self.start_pay_base = f"https://{host}/pg/StartPay"

    async def request_payment(
        self, *, order_no: str, amount_toman: int, callback_url: str, description: str
    ) -> PaymentIntent:
        payload = {
            "merchant_id": self.merchant_id,
            "amount": int(amount_toman) * 10,  # زرین‌پال v4 بر حسب ریال است
            "callback_url": callback_url,
            "description": description[:255],
            "metadata": {"order_id": order_no},
        }
        async with httpx.AsyncClient(timeout=20.0) as cli:
            resp = await cli.post(f"{self.api_base}/request.json", json=payload)
            body = resp.json()
        data = body.get("data") or {}
        if data.get("code") != 100 or not data.get("authority"):
            raise OrderError("ipg_request_failed", f"خطای درگاه زرین‌پال: {body}")
        auth = str(data["authority"])
        sig = sign_payment_authority(
            order_no, amount_toman, auth, get_settings().boxapi_webhook_secret
        )
        return PaymentIntent(
            order_no=order_no,
            authority=auth,
            payment_url=f"{self.start_pay_base}/{auth}",
            amount_toman=amount_toman,
            signature=sig,
            gateway="zarinpal",
        )

    async def verify_payment(self, *, authority: str, amount_toman: int) -> dict[str, Any]:
        payload = {
            "merchant_id": self.merchant_id,
            "amount": int(amount_toman) * 10,
            "authority": authority,
        }
        async with httpx.AsyncClient(timeout=20.0) as cli:
            resp = await cli.post(f"{self.api_base}/verify.json", json=payload)
            body = resp.json()
        data = body.get("data") or {}
        if data.get("code") not in (100, 101):
            raise OrderError("ipg_verify_failed", f"تراکنش در زرین‌پال تأیید نشد: {body}")
        return {"verified": True, "ref_id": str(data.get("ref_id") or authority)}


async def create_order_payment_intent(
    session: AsyncSession,
    order_no: str,
    *,
    callback_url: str = "",
    zarinpal_merchant_id: str | None = None,
    sandbox: bool = True,
) -> dict[str, Any]:
    """ایجاد شناسه پرداخت و لینک درگاه برای سفارش در انتظار پرداخت."""
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        raise OrderError("order_not_found", "سفارش پیدا نشد.")
    if order.status not in ("awaiting_payment", "reserved"):
        raise OrderError("invalid_order_state", f"سفارش در وضعیت «{order.status}» قابل‌پرداخت نیست.")

    eff_cb = callback_url or f"{get_settings().app_url.rstrip('/')}/api/v1/payments/callback"
    if zarinpal_merchant_id and not sandbox:
        gw = ZarinpalGateway(zarinpal_merchant_id, sandbox=False)
        intent = await gw.request_payment(
            order_no=order.order_no,
            amount_toman=int(order.total_toman),
            callback_url=eff_cb,
            description=f"پرداخت سفارش {order.order_no}",
        )
    else:
        auth = f"A{uuid.uuid4().hex[:24].upper()}"
        sig = sign_payment_authority(
            order.order_no, int(order.total_toman), auth, get_settings().boxapi_webhook_secret
        )
        intent = PaymentIntent(
            order_no=order.order_no,
            authority=auth,
            payment_url=f"{eff_cb}?order_no={order.order_no}&Authority={auth}&Status=OK&sig={sig}",
            amount_toman=int(order.total_toman),
            signature=sig,
            gateway="sandbox_signed",
        )
    return {
        "order_no": intent.order_no,
        "authority": intent.authority,
        "payment_url": intent.payment_url,
        "amount_toman": intent.amount_toman,
        "signature": intent.signature,
        "gateway": intent.gateway,
    }


async def verify_payment_callback(
    session: AsyncSession,
    *,
    order_no: str,
    authority: str,
    status: str,
    signature: str,
    paid_amount_toman: int | None = None,
    zarinpal_merchant_id: str | None = None,
    sandbox: bool = True,
) -> Order:
    """تأیید callback درگاه با امضای HMAC، استعلام سرور-به-سرور زرین‌پال (در صورت اتصال) و مبلغ واقعی سرور."""
    if status.upper() != "OK":
        raise OrderError("payment_cancelled_by_user", "پرداخت توسط کاربر لغو یا ناموفق بوده است.")
    order = (
        await session.execute(select(Order).where(Order.order_no == order_no))
    ).scalar_one_or_none()
    if order is None:
        raise OrderError("order_not_found", "سفارش پیدا نشد.")
    expected_sig = sign_payment_authority(
        order.order_no, int(order.total_toman), authority, get_settings().boxapi_webhook_secret
    )
    if not hmac.compare_digest(expected_sig, signature or ""):
        raise OrderError("invalid_payment_signature", "امضای درگاه پرداخت نامعتبر است.")
    payment_ref = authority
    if zarinpal_merchant_id and not sandbox:
        gw = ZarinpalGateway(zarinpal_merchant_id, sandbox=False)
        v_res = await gw.verify_payment(authority=authority, amount_toman=int(order.total_toman))
        payment_ref = str(v_res.get("ref_id") or authority)
    eff_amount = int(order.total_toman) if paid_amount_toman is None else int(paid_amount_toman)
    return await verify_and_mark_paid(
        session,
        order.order_no,
        payment_ref=payment_ref,
        paid_amount_toman=eff_amount,
        actor="ipg_callback",
    )


async def compute_seller_finance_pnl(
    session: AsyncSession,
    page_id: int,
    *,
    rasta_take_rate: float = 0.015,
    ipg_fee_rate: float = 0.01,
) -> dict[str, Any]:
    """دفترکل مالی فروشنده (M7 Finance — سود خالص، کارمزد کانال، درگاه و مبالغ امانی)."""
    orders = (await session.execute(select(Order).where(Order.page_id == page_id))).scalars().all()
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()
    ch_fees = {**DEFAULT_CHANNEL_FEES, **(pol.channel_fees if pol and pol.channel_fees else {})}

    settled_statuses = {"paid", "packed", "shipped", "delivered"}
    gmv = 0
    aico_gmv = 0
    discounts = 0
    shipping_total = 0
    buyer_fees_total = 0
    channel_fee_toman = 0
    gateway_fee_toman = 0
    rasta_fee_toman = 0
    escrow_held_toman = 0
    refunded_or_disputed_toman = 0

    for o in orders:
        if o.status in settled_statuses:
            tot = int(o.total_toman)
            sub = int(o.subtotal_toman)
            gmv += tot
            if o.agent_initiated:
                aico_gmv += tot
            discounts += int(o.discount_toman)
            shipping_total += int(o.shipping_toman)
            buyer_fees_total += int(getattr(o, "buyer_fee_toman", 0) or 0)
            fee_r = float(ch_fees.get(o.channel, 0.0))
            channel_fee_toman += round(sub * fee_r)
            gateway_fee_toman += min(4_000, round(tot * ipg_fee_rate))  # سقف کارمزد شاپرکی
            rasta_fee_toman += round(tot * (rasta_take_rate if o.agent_initiated else 0.0))
            if o.escrow_held:
                escrow_held_toman += tot
        elif o.status in ("returned", "disputed"):
            refunded_or_disputed_toman += int(o.total_toman)

    net_seller_payout = max(
        0,
        gmv
        - buyer_fees_total
        - channel_fee_toman
        - gateway_fee_toman
        - rasta_fee_toman
        - escrow_held_toman,
    )
    return {
        "page_id": page_id,
        "orders_settled_count": sum(1 for o in orders if o.status in settled_statuses),
        "gross_gmv_toman": gmv,
        "aico_gmv_toman": aico_gmv,
        "total_discounts_toman": discounts,
        "total_shipping_collected_toman": shipping_total,
        "buyer_protection_fees_toman": buyer_fees_total,
        "channel_fees_toman": channel_fee_toman,
        "gateway_fees_toman": gateway_fee_toman,
        "peyja_fees_toman": rasta_fee_toman,
        "rasta_fees_toman": rasta_fee_toman,  # سازگاری با نسخه‌ی پیشین
        "escrow_held_toman": escrow_held_toman,
        "refunded_or_disputed_toman": refunded_or_disputed_toman,
        "net_available_payout_toman": net_seller_payout,
    }
