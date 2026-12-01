"""پروتکل دوجانبه A2A (ایجنت خریدار ↔ ایجنت فروشنده) + احراز هویت رمزنگاری RFC 9421 + صورتحساب سیستم‌های ایجنتی (سمت ۴).

ویژگی‌های کلیدی:
  - Agent Card استاندارد در `/.well-known/agent.json`
  - احراز هویت رمزنگاری HMAC-SHA256 روی `(METHOD|PATH|TIMESTAMP|BODY_SHA256)` + ضدتکرار Nonce + Rate-Limit
  - مذاکره‌ی خودکار ایجنت خریدار با ایجنت فروشنده در سقف کریدور تخفیف و قفل موجودی `on_hand`
  - دفترکل مالی سیستم‌های ایجنتی (پشتیبانی از درآمدزایی مستقیم به ازای هر Call و هر AICO)
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import query_catalog
from peyja.commerce.orders import OrderError, create_order, serialize_order
from peyja.models import AgentClient, AgentUsageLedger, NegotiationSession, utcnow
from peyja.runtime.knowledge import get_or_create_seller_policy
from peyja.runtime.tenancy import TokenVault
from peyja.runtime.verifier import record_agent_audit


def sign_rfc9421_request(
    *,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    body_bytes: bytes,
    secret: str,
) -> str:
    """امضای قطعی هم‌تراز با HTTP Message Signatures (RFC 9421)."""
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    canonical = f"{method.upper()}|{path}|{timestamp}|{nonce}|{body_hash}".encode()
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


async def register_agent_client(
    session: AsyncSession,
    *,
    agent_id: str,
    name: str,
    tier: str = "verified",
    rate_limit_rpm: int = 120,
    fee_per_call_toman: int = 100,
    fee_per_aico_toman: int = 5_000,
) -> dict[str, Any]:
    """ثبت‌نام یک سیستم ایجنتی بیرونی با صدور کلید رمزنگاری‌شده در TokenVault."""
    existing = (
        await session.execute(select(AgentClient).where(AgentClient.agent_id == agent_id))
    ).scalar_one_or_none()
    raw_secret = f"pja_{secrets.token_hex(24)}"
    enc = TokenVault().encrypt(raw_secret)
    if existing is None:
        cli = AgentClient(
            agent_id=agent_id[:96],
            name=name[:120],
            hmac_secret_enc=enc,
            tier=tier,
            rate_limit_rpm=rate_limit_rpm,
            fee_per_call_toman=fee_per_call_toman,
            fee_per_aico_toman=fee_per_aico_toman,
            active=True,
        )
        session.add(cli)
    else:
        existing.name = name[:120]
        existing.hmac_secret_enc = enc
        existing.tier = tier
        existing.rate_limit_rpm = rate_limit_rpm
        existing.fee_per_call_toman = fee_per_call_toman
        existing.fee_per_aico_toman = fee_per_aico_toman
        existing.active = True
    await session.flush()
    return {
        "agent_id": agent_id,
        "name": name,
        "tier": tier,
        "hmac_secret": raw_secret,
        "fee_per_call_toman": fee_per_call_toman,
        "fee_per_aico_toman": fee_per_aico_toman,
    }


async def verify_and_meter_agent_request(
    session: AsyncSession,
    *,
    headers: dict[str, str],
    method: str,
    path: str,
    body_bytes: bytes,
    protocol: str = "a2a",
    action: str = "call",
    page_id: int | None = None,
    require_registered_sig: bool = False,
) -> dict[str, Any]:
    """اعتبارسنجی رمزنگاری RFC 9421 + ضدتکرار Nonce + Rate-Limit + ثبت هزینه مصرف ایجنت (سمت ۴)."""
    hdr = {str(k).lower(): str(v) for k, v in headers.items()}
    agent_id = (hdr.get("x-agent-id") or hdr.get("user-agent") or "anonymous-agent")[:96]
    sig = hdr.get("signature") or ""
    sig_input = hdr.get("signature-input") or ""
    ts_str = hdr.get("x-timestamp") or ""
    nonce = hdr.get("x-nonce") or ""

    client = (
        await session.execute(select(AgentClient).where(AgentClient.agent_id == agent_id))
    ).scalar_one_or_none()

    verified_crypto = False
    fee_toman = 0
    if client is not None:
        if not client.active:
            raise OrderError("agent_disabled", "دسترسی این سیستم ایجنتی غیرفعال است.")
        # کنترل Rate Limit دقیقه‌ای
        minute_ago = utcnow() - dt.timedelta(minutes=1)
        rpm_count = (
            await session.execute(
                select(func.count(AgentUsageLedger.id)).where(
                    AgentUsageLedger.agent_id == agent_id,
                    AgentUsageLedger.created_at >= minute_ago,
                )
            )
        ).scalar() or 0
        if int(rpm_count) >= int(client.rate_limit_rpm):
            raise OrderError(
                "rate_limit_exceeded", "سقف درخواست در دقیقه برای این ایجنت پر شده است."
            )

        if sig and ts_str and nonce:
            try:
                ts_val = int(ts_str)
            except ValueError as err:
                raise OrderError("invalid_timestamp", "هدر x-timestamp نامعتبر است.") from err
            now_ts = int(utcnow().timestamp())
            if abs(now_ts - ts_val) > 300:
                raise OrderError("stale_signature", "مهر زمانی امضای RFC 9421 منقضی شده است.")

            seen_nonce = (
                await session.execute(
                    select(AgentUsageLedger).where(AgentUsageLedger.nonce == nonce)
                )
            ).scalar_one_or_none()
            if seen_nonce is not None:
                raise OrderError(
                    "replay_detected", "حمله‌ی تکرار (Nonce Replay) شناسایی و مسدود شد."
                )

            secret = TokenVault().decrypt(client.hmac_secret_enc)
            expected = sign_rfc9421_request(
                method=method,
                path=path,
                timestamp=ts_str,
                nonce=nonce,
                body_bytes=body_bytes,
                secret=secret,
            )
            if not hmac.compare_digest(expected, sig):
                raise OrderError("invalid_signature", "امضای رمزنگاری RFC 9421 نامعتبر است.")
            verified_crypto = True
        elif require_registered_sig or protocol == "a2a":
            # هر کلاینت ثبت‌شده روی مسیر تراکنشی A2A باید با RFC 9421 امضا کند (جلوگیری از جعل و شارژ جعلی)
            raise OrderError(
                "signature_required",
                "ایجنت ثبت‌شده باید هر درخواست خود را با RFC 9421 (signature, x-timestamp, x-nonce) امضا کند.",
            )
        fee_toman = int(client.fee_per_call_toman)
    elif require_registered_sig:
        raise OrderError("unregistered_agent", "ایجنت باید ابتدا در سامانه ثبت‌نام کند.")

    session.add(
        AgentUsageLedger(
            agent_id=agent_id,
            page_id=page_id,
            protocol=protocol,
            action=action,
            nonce=nonce or None,
            fee_toman=fee_toman,
            aico_converted=False,
        )
    )
    await session.flush()
    tier = (
        "verified_crypto"
        if verified_crypto
        else ("verified_agent" if (sig and sig_input) else "public")
    )
    return {
        "agent_id": agent_id,
        "signed": verified_crypto or bool(sig and sig_input),
        "verified_crypto": verified_crypto,
        "tier": tier,
        "fee_toman": fee_toman,
    }


def build_a2a_agent_card(base_url: str = "") -> dict[str, Any]:
    """کارت استاندارد A2A (`/.well-known/agent.json`) برای کشف و مذاکره‌ی ایجنت‌های خریدار و فروشنده."""
    b = base_url.rstrip("/")
    return {
        "schema": "a2a-v1",
        "name": "Peyja Seller & Marketplace Coordinator Agent",
        "description": "ایجنت تجاری دوطرفه لوازم آرایشی پیجا: کشف مدرک‌محور کاتالوگ، مذاکره‌ی قیمت/تخفیف درون کریدور فروشنده، رزرو موجودی و تسویه‌ی امانی.",
        "url": f"{b}/a2a" if b else "/a2a",
        "provider": {"organization": "Peyja", "niche": "cosmetics"},
        "capabilities": {
            "streaming": False,
            "stateTransitionHistory": True,
            "negotiation": True,
            "escrowCheckout": True,
            "protocols": ["a2a/v1", "mcp/2025-11-25", "ucp/0.4"],
        },
        "authentication": {"schemes": ["rfc9421-hmac", "x-agent-id"]},
        "skills": [
            {
                "id": "negotiate_quote",
                "name": "مذاکره‌ی قیمت و موجودی (Buyer-Agent ↔ Seller-Agent)",
                "description": "پیشنهاد قیمت/تخفیف تعداد توسط ایجنت خریدار و پاسخ قطعی/ضدپیشنهاد توسط ایجنت فروشنده",
            },
            {
                "id": "accept_quote",
                "name": "تبدیل توافق مذاکره به سفارش رسمی",
                "description": "ایجاد سفارش Idempotent بر اساس توافقِ بسته‌شده در مذاکره",
            },
            {
                "id": "discover_catalog",
                "name": "جستجوی مدرک‌محور بین فروشگاه‌های تاییدشده",
            },
        ],
    }


async def negotiate_a2a_quote(
    session: AsyncSession,
    *,
    product_id: int,
    buyer_agent_id: str,
    requested_qty: int = 1,
    requested_discount_pct: float = 0.0,
) -> dict[str, Any]:
    """هسته‌ی مذاکره‌ی ایجنت خریدار با ایجنت فروشنده روی قوانین قطعی کریدور و موجودی."""
    if requested_qty < 1 or requested_qty > 1_000:
        raise OrderError("invalid_quantity", "تعداد درخواستی باید بین ۱ تا ۱۰۰۰ عدد باشد.")
    items = await query_catalog(session, product_id=product_id, include_rejected=False, limit=1)
    if not items:
        raise OrderError("product_not_found", "محصول پیدا نشد.")
    item = items[0]
    if not item.get("verified") or not item.get("price_toman") or item.get("stale"):
        raise OrderError("product_not_sellable", "محصول تأییدشده یا دارای قیمت تازه نیست.")
    page_id = int(item["page_id"])
    var_id = int(item["variant_id"] or 0)
    on_hand = item.get("on_hand")
    reserved = int(item.get("reserved_qty") or 0)
    if on_hand is not None and requested_qty > max(0, int(on_hand) - reserved):
        raise OrderError("insufficient_stock", "موجودی کافی برای این تعداد مذاکره وجود ندارد.")

    policy = await get_or_create_seller_policy(session, page_id)
    if policy.kill_switch or policy.autonomy_level == "A0":
        raise OrderError(
            "seller_agent_paused", "ایجنت فروشنده در حال حاضر مذاکره‌ی خودکار را متوقف کرده است."
        )

    base_price = int(item["price_toman"])
    req_disc = max(0.0, float(requested_discount_pct))
    max_corr = max(0.0, min(95.0, float(policy.max_discount_pct or 0.0)))

    if req_disc <= max_corr + 1e-6:
        applied_disc = req_disc
        status = "accepted"
        seller_note = f"تخفیف {applied_disc}٪ درون کریدور مجاز فروشنده تأیید شد."
    elif max_corr > 0:
        applied_disc = max_corr
        status = "counter"
        seller_note = f"حداکثر تخفیف مجاز این فروشگاه {max_corr}٪ است؛ ضدپیشنهاد ثبت شد."
    else:
        applied_disc = 0.0
        status = "counter"
        seller_note = "تخفیف روی این محصول فعال نیست؛ قیمت مصوب پیشنهاد می‌شود."

    raw_unit = base_price * (1.0 - applied_disc / 100.0)
    unit_after = (
        max(1_000, round(raw_unit / 1000.0) * 1000)
        if base_price >= 1_000
        else max(1, round(raw_unit))
    )
    skey = f"A2A-{uuid.uuid4().hex[:10].upper()}"
    transcript = [
        {
            "role": "buyer_agent",
            "agent_id": buyer_agent_id,
            "qty": requested_qty,
            "requested_discount_pct": req_disc,
        },
        {
            "role": "seller_agent",
            "agent_id": f"peyja-seller-{page_id}",
            "status": status,
            "applied_discount_pct": applied_disc,
            "unit_price_toman": unit_after,
            "note": seller_note,
        },
    ]
    ns = NegotiationSession(
        session_key=skey,
        page_id=page_id,
        product_id=product_id,
        variant_id=var_id,
        buyer_agent_id=buyer_agent_id[:96],
        seller_agent_id=f"peyja-seller-{page_id}",
        requested_qty=requested_qty,
        requested_discount_pct=applied_disc,
        offered_price_toman=unit_after,
        status=status,
        transcript=transcript,
        expires_at=utcnow() + dt.timedelta(minutes=30),
    )
    session.add(ns)
    await session.flush()
    await record_agent_audit(
        session,
        page_id=page_id,
        agent_name="a2a_seller",
        tool_name="negotiate_quote",
        permission_tier="P1",
        effect="write",
        verifier_verdict="pass",
        verifier_reason=seller_note,
        payload={"session_key": skey, "buyer_agent": buyer_agent_id, "applied_disc": applied_disc},
    )
    return {
        "session_key": skey,
        "page_id": page_id,
        "product_id": product_id,
        "variant_id": var_id,
        "status": status,
        "requested_qty": requested_qty,
        "base_unit_price_toman": base_price,
        "applied_discount_pct": applied_disc,
        "agreed_unit_price_toman": unit_after,
        "total_goods_toman": unit_after * requested_qty,
        "seller_note": seller_note,
        "expires_at": ns.expires_at.isoformat(),
    }


async def accept_a2a_quote(
    session: AsyncSession,
    *,
    session_key: str,
    buyer_id: str,
    buyer_city: str = "تهران",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """تبدیل توافق مذاکره‌ی A2A به سفارش قطعی + ثبت سهم کارمزد سیستم ایجنتی."""
    ns = (
        await session.execute(
            select(NegotiationSession).where(NegotiationSession.session_key == session_key)
        )
    ).scalar_one_or_none()
    if ns is None:
        raise OrderError("negotiation_not_found", "جلسه مذاکره پیدا نشد.")
    exp = (
        ns.expires_at if ns.expires_at.tzinfo is not None else ns.expires_at.replace(tzinfo=dt.UTC)
    )
    if utcnow() > exp:
        raise OrderError("negotiation_expired", "مهلت پیشنهاد مذاکره تمام شده است.")
    if ns.status not in ("accepted", "counter"):
        raise OrderError("invalid_negotiation_state", f"امکان تبدیل در وضعیت «{ns.status}» نیست.")

    order = await create_order(
        session,
        variant_id=ns.variant_id,
        quantity=ns.requested_qty,
        buyer_id=buyer_id,
        buyer_city=buyer_city,
        channel="mcp",
        agent_id=ns.buyer_agent_id,
        agent_initiated=True,
        discount_pct=ns.requested_discount_pct,
        idempotency_key=idempotency_key or f"a2a_{ns.session_key}",
    )
    ns.status = "converted"

    # ثبت صورتحساب AICO برای ایجنت ثبت‌شده (سمت ۴ درآمدی)
    client = (
        await session.execute(select(AgentClient).where(AgentClient.agent_id == ns.buyer_agent_id))
    ).scalar_one_or_none()
    aico_fee = int(client.fee_per_aico_toman) if client is not None else 0
    session.add(
        AgentUsageLedger(
            agent_id=ns.buyer_agent_id,
            page_id=ns.page_id,
            protocol="a2a",
            action="aico_converted",
            nonce=None,
            fee_toman=aico_fee,
            aico_converted=True,
        )
    )
    await session.flush()
    await record_agent_audit(
        session,
        page_id=ns.page_id,
        agent_name="a2a_seller",
        tool_name="accept_quote",
        permission_tier="P1",
        effect="write",
        verifier_verdict="pass",
        verifier_reason="تبدیل توافق مذاکره A2A به سفارش رسمی",
        payload={"session_key": ns.session_key, "order_no": order.order_no, "aico_fee": aico_fee},
    )
    return {
        "session_key": ns.session_key,
        "agent_aico_fee_toman": aico_fee,
        "order": serialize_order(order),
    }


async def dispatch_a2a_message(
    session: AsyncSession,
    body: dict[str, Any],
    *,
    headers: dict[str, str],
    raw_body: bytes,
) -> dict[str, Any]:
    """دروازه‌ی واحد A2A برای تعامل ایجنت‌های خریدار و فروشنده."""
    if not isinstance(body, dict):
        raise OrderError("invalid_payload", "بدنه پیام A2A باید یک آبجکت JSON باشد.")
    action = str(body.get("action") or body.get("method") or "")
    raw_params = body.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        raise OrderError("invalid_params", "فیلد params باید یک آبجکت JSON باشد.")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else body
    auth = await verify_and_meter_agent_request(
        session,
        headers=headers,
        method="POST",
        path="/a2a",
        body_bytes=raw_body,
        protocol="a2a",
        action=action or "unknown",
    )
    if action == "discover_catalog":
        try:
            lim = int(params.get("limit") or 10)
        except (TypeError, ValueError) as err:
            raise OrderError("invalid_params", "مقدار limit نامعتبر است.") from err
        items = await query_catalog(
            session,
            q=str(params.get("query") or ""),
            category=params.get("category"),
            confirmed_only=True,
            limit=max(1, min(50, lim)),
        )
        return {"ok": True, "agent": auth, "count": len(items), "items": items}
    if action == "negotiate_quote":
        import math

        try:
            pid = int(params["product_id"])
            raw_qty = params.get("quantity")
            qty = 1 if raw_qty is None else int(raw_qty)
            disc = float(params.get("requested_discount_pct") or 0.0)
        except (KeyError, TypeError, ValueError) as err:
            raise OrderError(
                "invalid_params",
                "پارامترهای product_id، quantity یا requested_discount_pct نامعتبر یا ناقص است.",
            ) from err
        if not math.isfinite(disc) or disc < 0.0 or disc > 100.0:
            raise OrderError("invalid_params", "درصد تخفیف درخواستی باید بین ۰ تا ۱۰۰ باشد.")
        quote = await negotiate_a2a_quote(
            session,
            product_id=pid,
            buyer_agent_id=auth["agent_id"],
            requested_qty=qty,
            requested_discount_pct=disc,
        )
        return {"ok": True, "agent": auth, "quote": quote}
    if action == "accept_quote":
        skey = str(params.get("session_key") or "").strip()
        if not skey:
            raise OrderError("invalid_params", "فیلد session_key الزامی است.")
        res = await accept_a2a_quote(
            session,
            session_key=skey,
            buyer_id=str(params.get("buyer_id") or auth["agent_id"]),
            buyer_city=str(params.get("buyer_city") or "تهران"),
            idempotency_key=params.get("idempotency_key"),
        )
        return {"ok": True, "agent": auth, **res}
    raise OrderError("unknown_a2a_action", f"اکشن A2A ناشناخته: {action}")


async def get_agent_billing_summary(session: AsyncSession) -> dict[str, Any]:
    """گزارش درآمد سمت ۴: مصرف، نرخ تبدیل AICO و درآمد از سیستم‌های ایجنتی."""
    rows = (await session.execute(select(AgentUsageLedger))).scalars().all()
    by_agent: dict[str, dict[str, int]] = {}
    for r in rows:
        b = by_agent.setdefault(r.agent_id, {"calls": 0, "aico_count": 0, "revenue_toman": 0})
        b["calls"] += 1
        if r.aico_converted:
            b["aico_count"] += 1
        b["revenue_toman"] += int(r.fee_toman or 0)
    return {
        "total_calls": len(rows),
        "total_aico_conversions": sum(1 for r in rows if r.aico_converted),
        "total_agent_revenue_toman": sum(int(r.fee_toman or 0) for r in rows),
        "by_agent": by_agent,
    }
