"""مسیرهای تراکنش، تسویه‌ی قطعی، ماشین حالت سفارش، MCP و پاسپورت اعتماد (L5/L6 — UCP v0.4)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from peyja.agentic.mcp_server import dispatch_mcp_jsonrpc
from peyja.commerce.orders import (
    OrderError,
    create_order,
    create_reservation,
    get_order_detail,
    list_orders,
    release_expired_reservations,
    request_order_return,
    serialize_order,
    transition_order_status,
    verify_and_mark_paid,
)
from peyja.commerce.payments import create_order_payment_intent, verify_payment_callback
from peyja.commerce.trust import compute_agent_readiness, compute_trust_passport
from peyja.db import ensure_schema, get_session_factory

router = APIRouter(tags=["commerce"])


class ReservationReq(BaseModel):
    variant_id: int
    quantity: int = Field(default=1, ge=1, le=50)
    buyer_ref: str = Field(..., min_length=1, max_length=96)
    channel: str = "storefront"
    ttl_minutes: int = Field(default=15, ge=1, le=120)
    idempotency_key: str | None = None


class CheckoutReq(BaseModel):
    variant_id: int | None = None
    reservation_id: int | None = None
    quantity: int = Field(default=1, ge=1, le=100)
    buyer_id: str = Field(..., min_length=1, max_length=96)
    buyer_name: str | None = None
    buyer_phone: str | None = None
    buyer_city: str = "تهران"
    channel: str = "storefront"
    agent_id: str | None = None
    agent_initiated: bool = True
    discount_pct: float = Field(default=0.0, ge=0.0, le=50.0)
    buyer_fee_pct: float = Field(default=0.0, ge=0.0, le=10.0)
    idempotency_key: str | None = None


class PayReq(BaseModel):
    payment_ref: str = Field(..., min_length=1, max_length=96)
    paid_amount_toman: int = Field(..., ge=1000)
    actor: str = "payment_gateway"


class TransitionReq(BaseModel):
    to_status: str
    actor: str = "seller"
    tracking_code: str | None = None
    note: str | None = None


class PaymentIntentReq(BaseModel):
    callback_url: str = ""
    zarinpal_merchant_id: str | None = None
    sandbox: bool = True


class PaymentCallbackReq(BaseModel):
    order_no: str
    authority: str
    status: str = "OK"
    signature: str
    paid_amount_toman: int | None = None


class ReturnReq(BaseModel):
    reason: str = Field(..., min_length=2, max_length=500)
    evidence: list[str] = Field(default_factory=list)
    actor: str = "buyer"


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(request: Request) -> dict[str, Any]:
    """سرور استاندارد MCP JSON-RPC 2.0 برای کشف، رزرو و ثبت سفارش توسط ایجنت‌های خریدار."""
    import json

    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except ValueError:
        raise HTTPException(status_code=400, detail="بدنه باید JSON معتبر باشد") from None
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        resp = await dispatch_mcp_jsonrpc(
            session, body, headers=dict(request.headers), raw_body=raw_body
        )
        await session.commit()
    return resp


@router.post("/api/v1/reservations")
async def post_reservation(req: ReservationReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            rsv = await create_reservation(
                session,
                variant_id=req.variant_id,
                quantity=req.quantity,
                buyer_ref=req.buyer_ref,
                channel=req.channel,
                ttl_minutes=req.ttl_minutes,
                idempotency_key=req.idempotency_key,
            )
            await session.commit()
        except OrderError as err:
            raise HTTPException(
                status_code=400, detail={"code": err.code, "message": err.message}
            ) from None
    return {
        "ok": True,
        "reservation": {
            "id": rsv.id,
            "variant_id": rsv.variant_id,
            "quantity": rsv.quantity,
            "status": rsv.status,
            "idempotency_key": rsv.idempotency_key,
            "expires_at": rsv.expires_at.isoformat() if rsv.expires_at else None,
        },
    }


@router.post("/api/v1/checkout")
async def post_checkout(req: CheckoutReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            order = await create_order(
                session,
                variant_id=req.variant_id,
                reservation_id=req.reservation_id,
                quantity=req.quantity,
                buyer_id=req.buyer_id,
                buyer_name=req.buyer_name,
                buyer_phone=req.buyer_phone,
                buyer_city=req.buyer_city,
                channel=req.channel,
                agent_id=req.agent_id,
                agent_initiated=req.agent_initiated,
                discount_pct=req.discount_pct,
                buyer_fee_pct=req.buyer_fee_pct,
                idempotency_key=req.idempotency_key,
            )
            await session.commit()
        except OrderError as err:
            raise HTTPException(
                status_code=400, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "order": serialize_order(order)}


@router.get("/api/v1/orders")
async def get_orders(
    page_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rows = await list_orders(session, page_id=page_id, status=status, limit=limit)
    return {"count": len(rows), "orders": rows}


@router.get("/api/v1/orders/{order_no}")
async def get_order_by_no(order_no: str) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        detail = await get_order_detail(session, order_no)
    if detail is None:
        raise HTTPException(status_code=404, detail="سفارش پیدا نشد")
    return detail


@router.post("/api/v1/orders/{order_no}/pay")
async def pay_order(order_no: str, req: PayReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            order = await verify_and_mark_paid(
                session,
                order_no,
                payment_ref=req.payment_ref,
                paid_amount_toman=req.paid_amount_toman,
                actor=req.actor,
            )
            await session.commit()
        except OrderError as err:
            code = 404 if err.code == "order_not_found" else 400
            raise HTTPException(
                status_code=code, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "order": serialize_order(order)}


@router.post("/api/v1/orders/{order_no}/transition")
async def transition_order(order_no: str, req: TransitionReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            order = await transition_order_status(
                session,
                order_no,
                req.to_status,
                actor=req.actor,
                tracking_code=req.tracking_code,
                note=req.note,
            )
            await session.commit()
        except OrderError as err:
            code = 404 if err.code == "order_not_found" else 400
            raise HTTPException(
                status_code=code, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "order": serialize_order(order)}


@router.get("/api/v1/trust/{page_id:int}")
async def get_trust_passport(page_id: int) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await compute_trust_passport(session, page_id)


@router.get("/api/v1/readiness/{page_id:int}")
async def get_agent_readiness(page_id: int) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await compute_agent_readiness(session, page_id)


@router.post("/api/v1/reservations/sweep")
async def sweep_reservations() -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        released = await release_expired_reservations(session)
        await session.commit()
    return {"ok": True, "released": released}


@router.post("/api/v1/orders/{order_no}/payment-intent")
async def post_payment_intent(order_no: str, req: PaymentIntentReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            intent = await create_order_payment_intent(
                session,
                order_no,
                callback_url=req.callback_url,
                zarinpal_merchant_id=req.zarinpal_merchant_id,
                sandbox=req.sandbox,
            )
            await session.commit()
        except OrderError as err:
            code = 404 if err.code == "order_not_found" else 400
            raise HTTPException(
                status_code=code, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "intent": intent}


@router.post("/api/v1/payments/callback")
async def post_payment_callback(req: PaymentCallbackReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            order = await verify_payment_callback(
                session,
                order_no=req.order_no,
                authority=req.authority,
                status=req.status,
                signature=req.signature,
                paid_amount_toman=req.paid_amount_toman,
            )
            await session.commit()
        except OrderError as err:
            code = 404 if err.code == "order_not_found" else 400
            raise HTTPException(
                status_code=code, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "order": serialize_order(order)}


@router.post("/api/v1/orders/{order_no}/return")
async def post_order_return(order_no: str, req: ReturnReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            order = await request_order_return(
                session,
                order_no,
                reason=req.reason,
                evidence=req.evidence,
                actor=req.actor,
            )
            await session.commit()
        except OrderError as err:
            code = 404 if err.code == "order_not_found" else 400
            raise HTTPException(
                status_code=code, detail={"code": err.code, "message": err.message}
            ) from None
    return {"ok": True, "order": serialize_order(order)}
