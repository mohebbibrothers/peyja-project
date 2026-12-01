"""مسیرهای تعامل دوجانبه ایجنت-با-ایجنت (A2A)، ثبت‌نام/صورتحساب ایجنت‌ها (سمت ۴)،
غرفه‌سازی بازارگاهی M5 (سمت ۲)، بازارچه‌ی خریداران پیجا (سمت ۳) و صف آفلاین/حافظه.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from apps.worker.tasks import run_scheduled_cycle
from peyja.agentic.a2a import (
    build_a2a_agent_card,
    dispatch_a2a_message,
    get_agent_billing_summary,
    register_agent_client,
)
from peyja.commerce.orders import OrderError
from peyja.commerce.syndication import (
    compute_partner_revenue_report,
    provision_marketplace_booth,
    render_marketplace_html,
    search_buyer_marketplace,
    sync_booth_catalog,
)
from peyja.db import ensure_schema, get_session_factory
from peyja.models import OutboxMessage
from peyja.runtime.bridge import (
    fetch_pending_bridge_jobs,
    submit_bridge_extraction,
    verify_bridge_token,
)
from peyja.runtime.memory import load_agent_memory

router = APIRouter(tags=["agentic-4sided"])


class RegisterAgentReq(BaseModel):
    agent_id: str = Field(..., min_length=2, max_length=96)
    name: str = Field(..., min_length=2, max_length=120)
    tier: str = "verified"
    rate_limit_rpm: int = Field(default=120, ge=1, le=10_000)
    fee_per_call_toman: int = Field(default=100, ge=0)
    fee_per_aico_toman: int = Field(default=5_000, ge=0)


class BoothProvisionReq(BaseModel):
    page_id: int = 1
    platform: str = Field(..., min_length=2, max_length=32)
    booth_handle: str = Field(..., min_length=2, max_length=120)
    booth_url: str | None = None
    partner_commission_toman: int | None = Field(default=None, ge=0)


class BridgeSubmitReq(BaseModel):
    raw_item_id: int = Field(..., ge=1)
    vlm_payload: dict[str, Any]
    video_transcript: str | None = None


@router.get("/.well-known/agent.json")
async def well_known_agent_card(request: Request) -> dict[str, Any]:
    """کارت استاندارد کشف A2A برای تعامل خودکار ایجنت‌های خریدار و فروشنده."""
    return build_a2a_agent_card(str(request.base_url).rstrip("/"))


@router.post("/a2a")
async def a2a_protocol_endpoint(request: Request) -> dict[str, Any]:
    """دروازه‌ی مذاکره و معامله دوجانبه‌ی Buyer-Agent ↔ Seller-Agent (با RFC 9421 + Metering)."""
    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except ValueError:
        raise HTTPException(status_code=400, detail="بدنه باید JSON معتبر باشد") from None
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            res = await dispatch_a2a_message(
                session, body, headers=dict(request.headers), raw_body=raw_body
            )
            await session.commit()
            return res
        except OrderError as err:
            status = (
                403
                if err.code
                in (
                    "invalid_signature",
                    "replay_detected",
                    "stale_signature",
                    "signature_required",
                    "unregistered_agent",
                    "agent_disabled",
                )
                else 400
            )
            if err.code == "rate_limit_exceeded":
                status = 429
            raise HTTPException(
                status_code=status, detail={"code": err.code, "message": err.message}
            ) from None


@router.post("/api/v1/agents/register")
async def post_register_agent(req: RegisterAgentReq) -> dict[str, Any]:
    """ثبت سیستم ایجنتی خریدار و صدور کلید رمزنگاری‌شده در TokenVault (سمت ۴ درآمدی)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        creds = await register_agent_client(
            session,
            agent_id=req.agent_id,
            name=req.name,
            tier=req.tier,
            rate_limit_rpm=req.rate_limit_rpm,
            fee_per_call_toman=req.fee_per_call_toman,
            fee_per_aico_toman=req.fee_per_aico_toman,
        )
        await session.commit()
    return {"ok": True, "credentials": creds}


@router.get("/api/v1/agents/usage")
async def get_agents_usage() -> dict[str, Any]:
    """گزارش درآمد و مصرف سیستم‌های ایجنتی بیرونی (سمت ۴)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await get_agent_billing_summary(session)


@router.post("/api/syndication/booths")
async def post_provision_booth(req: BoothProvisionReq) -> dict[str, Any]:
    """ساخت و اتصال غرفه در باسلام/ترب/ایمالز/تلگرام برای فروشنده (سمت ۲ درآمدی)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        booth = await provision_marketplace_booth(
            session,
            page_id=req.page_id,
            platform=req.platform,
            booth_handle=req.booth_handle,
            booth_url=req.booth_url,
            partner_commission_toman=req.partner_commission_toman,
        )
        await session.commit()
        return {
            "ok": True,
            "booth": {
                "id": booth.id,
                "page_id": booth.page_id,
                "platform": booth.platform,
                "booth_handle": booth.booth_handle,
                "booth_url": booth.booth_url,
                "status": booth.status,
                "partner_commission_toman": booth.partner_commission_toman,
            },
        }


@router.post("/api/syndication/booths/{booth_id:int}/sync")
async def post_sync_booth(booth_id: int) -> dict[str, Any]:
    """همگام‌سازی کاتالوگ یکتا به غرفه‌ی بازارگاهی با قیمت کانال‌آگاه و موجودی زنده."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await sync_booth_catalog(session, booth_id)
            await session.commit()
            return {"ok": True, **out}
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err)) from None


@router.get("/api/syndication/partner-report")
async def get_syndication_partner_report() -> dict[str, Any]:
    """گزارش افزایش غرفه، SKUهای همگام و درآمد پیجا از پلتفرم‌های مقصد (سمت ۲)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await compute_partner_revenue_report(session)


@router.get("/api/marketplace/search")
async def get_marketplace_search(
    q: str = Query(default=""),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """API بازارچه‌ی چندفروشگاهی خریداران پیجا (سمت ۳)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await search_buyer_marketplace(session, q=q, category=category, limit=limit)


@router.get("/marketplace", response_class=HTMLResponse)
async def buyer_marketplace_html(
    q: str = Query(default=""),
    category: str | None = Query(default=None),
) -> HTMLResponse:
    """ویترین عمومی چندفروشگاهی پیجا برای خریداران با خرید امانی و پشتیبانی A2A/MCP."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        data = await search_buyer_marketplace(session, q=q, category=category, limit=100)
    return HTMLResponse(render_marketplace_html(data))


@router.get("/api/seller/outbox")
async def get_outbox_status() -> dict[str, Any]:
    """مشاهده‌ی صف پیام‌های مقاوم در قطعی اینترنت (Offline-First Outbox)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(OutboxMessage).order_by(OutboxMessage.id.desc()).limit(100)
                )
            )
            .scalars()
            .all()
        )
    return {
        "count": len(rows),
        "items": [
            {
                "id": r.id,
                "page_id": r.page_id,
                "channel": r.channel,
                "status": r.status,
                "attempts": r.attempts,
            }
            for r in rows
        ],
    }


@router.post("/api/seller/worker/cycle")
async def post_worker_cycle() -> dict[str, Any]:
    """اجرای دستی یک چرخه‌ی کامل worker: جاروگر TTL + برنامه‌ریز سهمیه + تخلیه Outbox."""
    return await run_scheduled_cycle()


@router.get("/api/seller/memory")
async def get_seller_memory(
    page_id: int = Query(default=1),
    ig_user_id: str = Query(...),
) -> dict[str, Any]:
    """مشاهده‌ی حافظه‌ی ۴-لایه‌ی ایجنت برای یک مشتری/گفتگو."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await load_agent_memory(session, page_id=page_id, ig_user_id=ig_user_id)


@router.get("/api/worker/bridge/pending")
async def get_bridge_pending_jobs(
    page_id: int | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
    x_bridge_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """دریافت کارهای استخراج معطل از cPanel برای اجرا روی سیستم متصل به WireGuard/Qwen."""
    if not verify_bridge_token(x_bridge_token or authorization):
        raise HTTPException(status_code=401, detail="توکن پل کارگر نامعتبر یا تنظیم‌نشده است")
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        jobs = await fetch_pending_bridge_jobs(session, page_id=page_id, limit=limit)
    return {"count": len(jobs), "jobs": jobs}


@router.post("/api/worker/bridge/submit")
async def post_bridge_submit_job(
    req: BridgeSubmitReq,
    x_bridge_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """ثبت نتیجهٔ استخراج‌شده توسط Qwen (روی WireGuard) درون کاتالوگ اصلی هاست cPanel."""
    if not verify_bridge_token(x_bridge_token or authorization):
        raise HTTPException(status_code=401, detail="توکن پل کارگر نامعتبر یا تنظیم‌نشده است")
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await submit_bridge_extraction(
                session,
                raw_item_id=req.raw_item_id,
                vlm_payload=req.vlm_payload,
                video_transcript=req.video_transcript,
            )
            await session.commit()
            return out
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err)) from None
        except Exception as err:
            raise HTTPException(status_code=422, detail=str(err)) from None
