"""کنسول فروشنده (Seller OS Cockpit)، هوش تجاری (BI)، صف دانش یک‌بار-بپرس و مدیریت نردبان A0-A4."""

from __future__ import annotations

import base64
import binascii
import html
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from peyja.analytics.copilot import run_seller_copilot
from peyja.analytics.intelligence import (
    benchmark_seller_catalog,
    build_owner_briefing,
    detect_sales_recovery,
    dispatch_sales_recovery,
    mine_voc_insights,
    optimize_seller_captions,
    suggest_smart_campaigns,
)
from peyja.catalog_query import bulk_verify_catalog, get_learning_stats, query_catalog
from peyja.commerce.orders import list_orders
from peyja.commerce.payments import compute_seller_finance_pnl
from peyja.commerce.trust import compute_readiness_plan, compute_trust_passport
from peyja.config import get_settings
from peyja.db import ensure_schema, get_session_factory
from peyja.extract.pipeline import ExtractionPipeline
from peyja.ingest.declared import ingest_seller_declared
from peyja.models import (
    AgentActionAudit,
    Evidence,
    KnowledgeRequest,
    MarketplaceBooth,
    Offer,
    Order,
    Page,
    Product,
    Variant,
)
from peyja.provider.llm import OpenAICompatProvider, diagnose_llm_connectivity, get_ai_provider
from peyja.runtime.governor import evaluate_cost_governor, evaluate_quota_budget
from peyja.runtime.knowledge import (
    answer_knowledge_request,
    get_or_create_seller_policy,
    list_knowledge_queue,
    update_seller_policy,
)
from peyja.runtime.verifier import (
    check_and_enforce_false_promise_guard,
    replay_audit_action,
)

router = APIRouter(tags=["seller"])


class PolicyUpdateReq(BaseModel):
    page_id: int = 1
    autonomy_level: Literal["A0", "A1", "A2", "A3", "A4"] | None = None
    kill_switch: bool | None = None
    shipping_tehran_toman: int | None = Field(default=None, ge=0)
    shipping_other_toman: int | None = Field(default=None, ge=0)
    free_shipping_threshold_toman: int | None = None
    return_window_days: int | None = Field(default=None, ge=0, le=90)
    max_discount_pct: float | None = Field(default=None, ge=0.0, le=50.0)
    escrow_enabled: bool | None = None
    extra_policies: dict[str, Any] | None = None


class KillSwitchReq(BaseModel):
    page_id: int = 1
    enabled: bool


class KnowledgeAnswerReq(BaseModel):
    answer_text: str = Field(..., min_length=1, max_length=1000)
    price_toman: int | None = Field(default=None, ge=1000, le=5_000_000_000)
    reviewer: str = "seller"


class DeclaredIngestReq(BaseModel):
    page_id: int = 1
    items_text: str | None = None
    audio_path: str | None = None
    default_on_hand: int | None = Field(default=None, ge=0, le=100_000)
    auto_confirm: bool = False
    reviewer: str = "seller_declared"


class VoiceOrPhotoIngestReq(BaseModel):
    page_id: int = 1
    items_text: str | None = Field(default=None, max_length=4000)
    transcript_text: str | None = Field(default=None, max_length=4000)
    audio_base64: str | None = Field(default=None, max_length=12_000_000)
    audio_ext: str = Field(default="ogg", max_length=10)
    image_base64: str | None = Field(default=None, max_length=8_000_000)
    image_ext: str = Field(default="jpg", max_length=10)
    default_on_hand: int | None = Field(default=None, ge=0, le=100_000)
    auto_confirm: bool = False
    use_llm: bool = True
    reviewer: str = "seller_voice_photo"


class BulkVerifyDecision(BaseModel):
    product_id: int = Field(..., ge=1)
    action: Literal["confirm", "reject"] = "confirm"
    price_toman: int | None = Field(default=None, ge=1000, le=5_000_000_000)
    on_hand: int | None = Field(default=None, ge=0, le=100_000)
    category: str | None = None


class BulkVerifyReq(BaseModel):
    page_id: int = 1
    decisions: list[BulkVerifyDecision] = Field(..., min_length=1, max_length=100)
    reviewer: str = "seller_cockpit"


class RecoveryDispatchReq(BaseModel):
    page_id: int = 1
    dry_run: bool = True
    limit: int = Field(default=10, ge=1, le=50)


class CopilotReq(BaseModel):
    page_id: int = 1
    message: str = Field(..., min_length=1, max_length=2000)
    execute_safe: bool = False
    use_llm: bool = False


class LlmTestReq(BaseModel):
    caption: str = Field(
        default="تینت لب کاتینکا قیمت ۳۲۰ هزار تومان", min_length=1, max_length=2000
    )
    reload_env: bool = False


class PageActionReq(BaseModel):
    page_id: int = 1
    use_llm: bool = False
    limit: int = Field(default=5, ge=1, le=20)


async def _default_page_id(session: Any, page_id: int | None) -> int:
    if page_id is not None:
        return page_id
    pg = (await session.execute(select(Page).order_by(Page.id.asc()).limit(1))).scalars().first()
    return int(pg.id) if pg is not None else 1


@router.get("/api/seller/briefing")
async def get_seller_briefing(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        out = await build_owner_briefing(session, pid)
        await session.commit()
    return out


@router.get("/api/seller/recovery")
async def get_sales_recovery(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await detect_sales_recovery(session, page_id=page_id)


@router.get("/api/seller/voc")
async def get_voc(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await mine_voc_insights(session, page_id=page_id)


@router.get("/api/seller/policy")
async def get_seller_policy_endpoint(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        pol = await get_or_create_seller_policy(session, pid)
        await session.commit()
    return {
        "page_id": pol.page_id,
        "autonomy_level": pol.autonomy_level,
        "kill_switch": pol.kill_switch,
        "shipping_tehran_toman": pol.shipping_tehran_toman,
        "shipping_other_toman": pol.shipping_other_toman,
        "free_shipping_threshold_toman": pol.free_shipping_threshold_toman,
        "return_window_days": pol.return_window_days,
        "max_discount_pct": pol.max_discount_pct,
        "escrow_enabled": pol.escrow_enabled,
        "policies_json": pol.policies_json,
    }


@router.put("/api/seller/policy")
async def put_seller_policy_endpoint(req: PolicyUpdateReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pol = await update_seller_policy(
            session,
            req.page_id,
            autonomy_level=req.autonomy_level,
            kill_switch=req.kill_switch,
            shipping_tehran_toman=req.shipping_tehran_toman,
            shipping_other_toman=req.shipping_other_toman,
            free_shipping_threshold_toman=req.free_shipping_threshold_toman,
            return_window_days=req.return_window_days,
            max_discount_pct=req.max_discount_pct,
            escrow_enabled=req.escrow_enabled,
            extra_policies=req.extra_policies,
        )
        await session.commit()
    return {
        "ok": True,
        "page_id": pol.page_id,
        "autonomy_level": pol.autonomy_level,
        "kill_switch": pol.kill_switch,
    }


@router.post("/api/seller/kill-switch")
async def toggle_kill_switch(req: KillSwitchReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pol = await update_seller_policy(session, req.page_id, kill_switch=req.enabled)
        await session.commit()
    return {"ok": True, "page_id": pol.page_id, "kill_switch": pol.kill_switch}


@router.get("/api/seller/knowledge")
async def get_knowledge_queue(
    page_id: int | None = Query(default=None),
    status: str = Query(default="open"),
) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rows = await list_knowledge_queue(session, page_id=page_id, status=status)
    return {"count": len(rows), "items": rows}


@router.post("/api/seller/knowledge/{req_id:int}/answer")
async def post_knowledge_answer(req_id: int, req: KnowledgeAnswerReq) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        res = await answer_knowledge_request(
            session,
            req_id,
            answer_text=req.answer_text,
            price_toman=req.price_toman,
            reviewer=req.reviewer,
        )
        if res is None:
            raise HTTPException(status_code=404, detail="درخواست دانش پیدا نشد")
        await session.commit()
    return {"ok": True, "item": res}


@router.get("/api/seller/governor")
async def get_governor_status(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        quota = await evaluate_quota_budget(session, pid)
        cost = await evaluate_cost_governor(session, pid)
        fp = await check_and_enforce_false_promise_guard(session, pid)
        await session.commit()
    return {"quota": quota, "cost": cost, "false_promise_guard": fp}


@router.get("/api/seller/price-benchmark")
async def get_seller_price_benchmark(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    """رادار قیمت رقابتی و کشف نشت درآمد «قیمت دایرکت» روی گراف حقیقت بازار (M4)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        out = await benchmark_seller_catalog(session, pid)
        await session.commit()
    return out


@router.get("/api/seller/readiness-plan")
async def get_seller_readiness_plan(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    """شبیه‌ساز گام‌به‌گام ارتقای Agent-Readiness Score از سطح فعلی تا A+ (M8)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        out = await compute_readiness_plan(session, pid)
        await session.commit()
    return out


@router.post("/api/seller/recovery/dispatch")
async def post_dispatch_sales_recovery(req: RecoveryDispatchReq) -> dict[str, Any]:
    """اجرای امن پیگیری مشتریان قیمت‌گرفته در پنجره ۲۴ ساعته (با پیش‌نمایش و ممیزی Verifier)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        out = await dispatch_sales_recovery(
            session, req.page_id, dry_run=req.dry_run, limit=req.limit
        )
        await session.commit()
    return {"ok": True, **out}


@router.post("/api/seller/catalog/bulk-verify")
async def post_bulk_verify_catalog(req: BulkVerifyReq) -> dict[str, Any]:
    """تأیید، رد و اصلاح دسته‌جمعی قیمت و موجودی on_hand محصولات در ۱۰ ثانیه (M1)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        out = await bulk_verify_catalog(
            session,
            req.page_id,
            [d.model_dump() for d in req.decisions],
            reviewer=req.reviewer,
        )
        await session.commit()
    return {"ok": True, **out}


@router.post("/api/seller/copilot")
async def post_seller_copilot(req: CopilotReq) -> dict[str, Any]:
    """دستیار مکالمه‌ای مدیرفروشگاه (M4 Business OS Copilot — اعداد قطعی از کد، روایت هوشمند از مدل)."""
    await ensure_schema()
    ai_prov: Any = None
    if req.use_llm:
        cand = get_ai_provider()
        if isinstance(cand, OpenAICompatProvider):
            h = await cand.health()
            if h.get("ok"):
                ai_prov = cand
            else:
                await cand.aclose()
        else:
            ai_prov = cand

    factory = get_session_factory()
    try:
        async with factory() as session:
            out = await run_seller_copilot(
                session,
                req.page_id,
                message=req.message,
                execute_safe=req.execute_safe,
                ai=ai_prov,
            )
            await session.commit()
        return {"ok": True, **out}
    finally:
        if ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()


@router.get("/api/system/llm-probe")
async def get_system_llm_probe(
    reload_env: bool = Query(default=False),
    chat_test: bool = Query(default=False),
    vision_test: bool = Query(default=False),
    think: bool | None = Query(default=None),
    enable_thinking: bool | None = Query(default=None),
) -> dict[str, Any]:
    """آزمون زنده اتصال این سرور (مثل هاست cPanel) به Qwen محلی/پروکسی و عیب‌یابی خودکار."""
    eff_think = enable_thinking if enable_thinking is not None else think
    return await diagnose_llm_connectivity(
        enable_thinking=eff_think,
        run_chat_test=chat_test,
        run_vision_test=vision_test,
        reload_settings=reload_env,
    )


@router.post("/api/system/llm-test")
async def post_system_llm_test(req: LlmTestReq) -> dict[str, Any]:
    """ارسال یک درخواست استخراج آزمایشی از همین هاست به Qwen و گزارش کامل تأخیر و JSON."""
    diag = await diagnose_llm_connectivity(
        run_chat_test=True,
        test_prompt=req.caption,
        reload_settings=req.reload_env,
    )
    return {
        "ok": bool(diag.get("reachable") and diag.get("chat_test_ok")),
        "caption_tested": req.caption,
        **diag,
    }


@router.post("/api/seller/campaigns/suggest")
async def post_suggest_campaigns(req: PageActionReq) -> dict[str, Any]:
    """طراحی هوشمند کمپین تخفیف و پکیج جفتی با سقف تخفیف مجاز فروشگاه."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        out = await suggest_smart_campaigns(session, req.page_id)
        await session.commit()
    return {"ok": True, **out}


@router.post("/api/seller/captions/optimize")
async def post_optimize_captions(req: PageActionReq) -> dict[str, Any]:
    """تولید کپشن استاندارد Agent-Native برای کالاهای قیمت دایرکت یا بدون قیمت صریح."""
    await ensure_schema()
    ai_prov: Any = None
    if req.use_llm:
        cand = get_ai_provider()
        if isinstance(cand, OpenAICompatProvider):
            h = await cand.health()
            if h.get("ok"):
                ai_prov = cand
            else:
                await cand.aclose()
        else:
            ai_prov = cand

    factory = get_session_factory()
    try:
        async with factory() as session:
            out = await optimize_seller_captions(session, req.page_id, ai=ai_prov, limit=req.limit)
            await session.commit()
        return {"ok": True, **out}
    finally:
        if ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()


@router.post("/api/seller/catalog/sync-pending")
async def post_sync_pending_catalog(req: PageActionReq) -> dict[str, Any]:
    """اجرای فوری استخراج کاتالوگ (بایگانی مدیا + Qwen-VL + قوانین) روی پست‌های خام فروشگاه."""
    from peyja.ingest.media import MediaArchiver, media_urls_from_raw, video_urls_from_raw
    from peyja.models import MediaFile, RawItem

    await ensure_schema()
    ai_prov: Any = get_ai_provider()
    if isinstance(ai_prov, OpenAICompatProvider):
        h = await ai_prov.health()
        if not h.get("ok"):
            await ai_prov.aclose()
            ai_prov = None
    factory = get_session_factory()
    archived_files = 0
    try:
        async with factory() as session:
            raws = (
                (
                    await session.execute(
                        select(RawItem)
                        .where(RawItem.page_id == req.page_id, RawItem.kind == "media")
                        .order_by(RawItem.id.desc())
                        .limit(25)
                    )
                )
                .scalars()
                .all()
            )
            if raws:
                archiver = MediaArchiver(session)
                try:
                    for it in raws:
                        has_mf = (
                            await session.execute(
                                select(MediaFile.id).where(MediaFile.raw_item_id == it.id).limit(1)
                            )
                        ).scalar_one_or_none()
                        if has_mf is None and isinstance(it.raw, dict):
                            urls = media_urls_from_raw(it.raw) + video_urls_from_raw(it.raw)
                            if urls:
                                archived_files += len(
                                    await archiver.archive_urls(it, urls, max_per_item=4)
                                )
                finally:
                    await archiver.aclose()
            stats = await ExtractionPipeline(session, ai=ai_prov).run_for_page(req.page_id)
            await session.commit()
        return {
            "ok": True,
            "page_id": req.page_id,
            "used_vlm": ai_prov is not None,
            "archived_files": archived_files,
            **stats,
        }
    finally:
        if ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()


@router.get("/trust/{page_id:int}", response_class=HTMLResponse)
async def public_trust_passport_html(page_id: int) -> HTMLResponse:
    """کارت عمومی پاسپورت اعتماد فروشگاه (قابل اشتراک‌گذاری با خریداران و ایجنت‌ها)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
        tp = await compute_trust_passport(session, page_id)
        await session.commit()
    handle = html.escape(str(pg.username if pg else f"page-{page_id}"))
    badge_txt = html.escape(str(tp.get("badge", "تأییدشده")))
    score = int(tp.get("seller_score", 0))
    truth = round(float(tp.get("catalog_truth_rate", 0.0)) * 100, 1)
    on_time = round(float(tp.get("on_time_rate", 1.0)) * 100, 1)
    fp_rate = round(float(tp.get("false_promise_rate", 0.0)) * 100, 2)
    escrow = "فعال ✓" if tp.get("escrow_enabled") else "عادی"
    return HTMLResponse(
        f"""<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>پاسپورت اعتماد @{handle}</title>
<style>body{{font-family:Tahoma,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:2rem;display:grid;place-items:center;min-height:100vh}}
.card{{max-width:520px;width:100%;background:#111827;border:1px solid #38bdf8;border-radius:1rem;padding:1.5rem}}
.score{{font-size:2.4rem;font-weight:bold;color:#38bdf8}} .row{{display:flex;justify-content:space-between;padding:.55rem 0;border-bottom:1px solid #1f2937}}
.pill{{background:#059669;color:#fff;padding:.2rem .65rem;border-radius:999px;font-size:.82rem}}</style>
</head><body><div class="card">
<div style="display:flex;justify-content:space-between;align-items:center"><h2 style="margin:0">🛡️ پاسپورت اعتماد @{handle}</h2><span class="pill">{badge_txt}</span></div>
<p class="score">{score} <span style="font-size:1rem;color:#94a3b8">/ 100</span></p>
<div class="row"><span>صحت کاتالوگ (قانون صفر)</span><b>{truth}٪</b></div>
<div class="row"><span>نرخ ارسال به‌موقع</span><b>{on_time}٪</b></div>
<div class="row"><span>نرخ قول غلط قیمت/موجودی</span><b>{fp_rate}٪</b></div>
<div class="row"><span>پرداخت امن (Escrow)</span><b>{escrow}</b></div>
<div style="margin-top:1rem;display:flex;gap:.5rem"><a style="color:#38bdf8" href="/catalog">مشاهده کاتالوگ زنده</a> · <a style="color:#94a3b8" href="/api/v1/trust/{page_id}">نسخه JSON</a></div>
</div></body></html>"""
    )


def _fmt_toman(val: Any, fallback: str = "—") -> str:
    return f"{int(val):,} ت" if val else fallback


def _render_dashboard_html(
    *,
    briefing: dict[str, Any],
    recovery: dict[str, Any],
    orders: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    lstats: dict[str, Any],
    pages_list: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    catalog_items: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    benchmark: dict[str, Any] | None = None,
    readiness_plan: dict[str, Any] | None = None,
    finance_pnl: dict[str, Any] | None = None,
    booths: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    policy_data: dict[str, Any] | None = None,
) -> str:
    k = briefing["kpis"]
    pid = int(briefing["page_id"])
    ks = bool(briefing["kill_switch"])
    aut = html.escape(str(briefing["autonomy_level"]))
    bench = benchmark or {
        "summary": {
            "overpriced": 0,
            "underpriced": 0,
            "competitive": 0,
            "on_request": 0,
            "no_price": 0,
            "stale_offers": 0,
            "estimated_monthly_leakage_toman": 0,
        },
        "items": [],
    }
    plan = readiness_plan or {
        "current_score": k["agent_readiness_score"],
        "projected_score": k["agent_readiness_score"],
        "upgrade_actions": [],
    }
    pnl = finance_pnl or {
        "orders_settled_count": 0,
        "gross_gmv_toman": 0,
        "aico_gmv_toman": 0,
        "channel_fees_toman": 0,
        "gateway_fees_toman": 0,
        "peyja_fees_toman": 0,
        "escrow_held_toman": 0,
        "net_available_payout_toman": 0,
    }
    pol_d = policy_data or {
        "shipping_tehran_toman": 65000,
        "shipping_other_toman": 85000,
        "free_shipping_threshold_toman": 1500000,
        "return_window_days": 7,
        "max_discount_pct": 5.0,
        "escrow_enabled": True,
    }

    page_opts = (
        "".join(
            f'<option value="{int(pg["id"])}" {"selected" if int(pg["id"]) == pid else ""}>'
            f"@{html.escape(str(pg.get('username') or ('page-' + str(pg['id']))))}</option>"
            for pg in pages_list
        )
        or f'<option value="{pid}">فروشگاه #{pid}</option>'
    )

    decs = (
        "".join(
            f'<div class="dec"><div><b>{html.escape(d["title"])}</b>'
            f'<div class="muted">{html.escape(str(d.get("impact") or ""))}</div></div>'
            f'<a class="btn" href="{html.escape(d["action_endpoint"])}">{html.escape(d["action_label"])}</a></div>'
            for d in briefing.get("decisions", [])
        )
        or '<p class="muted">همه تصمیم‌های کلیدی امروز رسیدگی شده‌اند.</p>'
    )
    gap_rows = (
        "".join(
            f'<div class="row"><span>{html.escape(g["question_fa"])} '
            f'<small class="pill">{g["blocking_conversations"]} مکالمه منتظر</small></span>'
            f'<input id="ka-{g["id"]}" placeholder="پاسخ قطعی فروشنده...">'
            f'<button onclick="ansGap({g["id"]})">ذخیره و آموزش دائمی</button></div>'
            for g in gaps[:5]
        )
        or '<p class="muted">صف «یک‌بار بپرس، همیشه بدان» خالی است.</p>'
    )
    plan_rows = (
        "".join(
            f'<div class="row"><span><b>+{a["gain_points"]} امتیاز</b> · {html.escape(a["title"])}</span>'
            f'<small class="pill">{html.escape(a["effort"])}</small></div>'
            for a in plan.get("upgrade_actions", [])[:4]
        )
        or '<p class="muted">فروشگاه در سقف آمادگی ایجنتی است.</p>'
    )
    cat_rows = (
        "".join(
            f'<div class="row" id="crow-{int(it["id"])}">'
            f'<div style="min-width:190px;flex:1"><b>{html.escape(str(it["title_fa"]))}</b> '
            f'<span class="pill">{"تأیید ✓" if it["verified"] else "در صف بررسی"}</span>'
            f'<div class="muted">{html.escape(str(it.get("brand") or "—"))} · {html.escape(str(it.get("category") or "—"))}</div></div>'
            f'<input type="number" id="cp-{int(it["id"])}" style="max-width:120px" placeholder="قیمت تومان" value="{int(it["price_toman"]) if it.get("price_toman") else ""}">'
            f'<input type="number" id="cs-{int(it["id"])}" style="max-width:80px" placeholder="موجودی" value="{int(it["on_hand"]) if it.get("on_hand") is not None else ""}">'
            f'<button class="ok" onclick="saveSku({int(it["id"])},\'confirm\')">✓ تأیید</button>'
            f'<button class="danger" onclick="saveSku({int(it["id"])},\'reject\')">✗</button>'
            f"</div>"
            for it in catalog_items[:12]
        )
        or '<p class="muted">محصولی برای بررسی در این فروشگاه ثبت نشده است.</p>'
    )
    bench_rows = (
        "".join(
            f"<tr><td>{html.escape(str(b['title_fa'])[:42])}</td>"
            f"<td>{_fmt_toman(b.get('seller_price_toman'), 'قیمت دایرکت/نامشخص')}</td>"
            f"<td>{_fmt_toman(b.get('market_median_toman'), '—')}</td>"
            f'<td><span class="pill">{html.escape(str(b["position"]))}</span></td>'
            f'<td class="muted">{html.escape(str(b["advice"]))}</td></tr>'
            for b in bench.get("items", [])[:12]
        )
        or '<tr><td colspan="5" class="muted">هنوز داده‌ای برای رادار قیمت ثبت نشده است.</td></tr>'
    )
    lead_rows = (
        "".join(
            f'<div class="row"><div><b>{html.escape(str(ld["product_hint"]))}</b> · '
            f'<small class="pill">{html.escape(str(ld["window_state"]))}</small>'
            f'<div class="muted">{html.escape(str(ld["last_message"]))}</div></div>'
            f'<span class="pill">{int(ld["estimated_value_toman"]):,} ت</span></div>'
            for ld in recovery.get("leads", [])[:6]
        )
        or '<p class="muted">مشتری قیمت‌گرفتهِ بی‌پاسخ در ۲۴ ساعت اخیر ثبت نشده است.</p>'
    )
    ord_rows = (
        "".join(
            f"<tr><td>{html.escape(o['order_no'])}</td><td>{html.escape(o['channel'])}</td>"
            f'<td>{int(o["total_toman"]):,} ت</td><td><span class="pill">{html.escape(o["status"])}</span></td></tr>'
            for o in orders[:8]
        )
        or '<tr><td colspan="4" class="muted">هنوز سفارشی ثبت نشده است.</td></tr>'
    )
    booth_rows = (
        "".join(
            f'<div class="row"><span><b>{html.escape(str(b["platform"]))}</b> · @{html.escape(str(b["booth_handle"]))}</span>'
            f'<span class="pill">{html.escape(str(b["status"]))} ({int(b["synced_skus"])} SKU)</span></div>'
            for b in booths
        )
        or '<p class="muted">هنوز غرفه‌ای در باسلام/ترب ساخته نشده است.</p>'
    )

    sm = bench["summary"]
    return f"""<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>کنسول سیستم‌عامل فروش پیجا</title>
<style>
body{{font-family:Tahoma,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:1.2rem}}
.wrap{{max-width:1240px;margin:0 auto;display:grid;gap:1rem}}
.top{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:.8rem;background:#111827;border:1px solid #1f2937;padding:1rem 1.2rem;border-radius:1rem}}
.tabs{{display:flex;flex-wrap:wrap;gap:.5rem}}
.tab{{background:#1e293b;color:#cbd5e1;border:1px solid #334155;border-radius:.55rem;padding:.45rem .85rem;cursor:pointer;font-size:.82rem}}
.tab.active{{background:#0284c7;color:#fff;border-color:#0284c7}}
.panel{{display:none;gap:1rem}} .panel.active{{display:grid}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.8rem}}
.kpi{{background:#111827;border:1px solid #1f2937;border-radius:.9rem;padding:.9rem}}
.kpi .val{{font-size:1.3rem;font-weight:bold;color:#38bdf8;margin-top:.3rem}}
.cols{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:1rem}}
.card{{background:#111827;border:1px solid #1f2937;border-radius:.9rem;padding:1rem}}
.dec,.row{{display:flex;justify-content:space-between;align-items:center;gap:.6rem;padding:.55rem 0;border-bottom:1px solid #1f2937;flex-wrap:wrap}}
.pill{{background:#1e293b;border:1px solid #334155;padding:.15rem .5rem;border-radius:999px;font-size:.75rem}}
.btn,button,select{{background:#0284c7;color:#fff;border:none;border-radius:.45rem;padding:.42rem .78rem;cursor:pointer;text-decoration:none;font-size:.82rem;font-family:inherit}}
.danger{{background:#dc2626}} .ok{{background:#059669}} .sec{{background:#334155}}
input,textarea{{background:#0f172a;color:#f8fafc;border:1px solid #334155;border-radius:.4rem;padding:.38rem .58rem;flex:1;font-family:inherit}}
textarea{{width:100%;min-height:80px;box-sizing:border-box}}
table{{width:100%;border-collapse:collapse;font-size:.84rem}} th,td{{text-align:right;padding:.45rem;border-bottom:1px solid #1f2937}}
.muted{{color:#94a3b8;font-size:.84rem}}
.outbox{{background:#0f172a;border:1px solid #334155;border-radius:.6rem;padding:.75rem;white-space:pre-wrap;font-size:.84rem;min-height:48px}}
</style></head><body><div class="wrap">
<div class="top">
  <div><h2 style="margin:0">⚡ کنسول سیستم‌عامل فروش پیجا (Seller OS)</h2>
  <div class="muted">AICO + نردبان A0–A4 + رادار قیمت بازار + دستیار مدیر + UCP/MCP/A2A</div></div>
  <div style="display:flex;gap:.55rem;align-items:center;flex-wrap:wrap">
    <select id="pgSel" onchange="switchPage(this.value)">{page_opts}</select>
    <span>خودمختاری:</span>
    <select id="aut" onchange="setAut(this.value)">
      {"".join(f'<option value="{lvl}" {"selected" if lvl == aut else ""}>{lvl}</option>' for lvl in ("A0", "A1", "A2", "A3", "A4"))}
    </select>
    <button id="ksbtn" class="{"danger" if not ks else "ok"}" onclick="toggleKS({str(not ks).lower()})">
      {"⛔ فعال‌سازی Kill-Switch" if not ks else "✅ رفع توقف اضطراری"}
    </button>
    <a class="btn" href="/catalog">ویترین کاتالوگ</a>
    <a class="btn sec" href="/trust/{pid}">🛡️ پاسپورت اعتماد</a>
    <a class="btn sec" href="/marketplace">بازارچه</a>
  </div>
</div>

<div class="kpis">
  <div class="kpi"><div>سفارش‌های ایجنتی (AICO)</div><div class="val">{k["aico_count"]}</div></div>
  <div class="kpi"><div>امتیاز آمادگی ایجنتی</div><div class="val">{k["agent_readiness_score"]} / 100 (هدف {plan["projected_score"]})</div></div>
  <div class="kpi"><div>پاسپورت اعتماد</div><div class="val">{k["trust_score"]} / 100</div></div>
  <div class="kpi"><div>درآمد قابل‌بازیابی (۲۴س)</div><div class="val">{k["revenue_recovered_toman"]:,} ت</div></div>
  <div class="kpi"><div>نشت ماهانهٔ بی‌قیمتی</div><div class="val">{sm["estimated_monthly_leakage_toman"]:,} ت</div></div>
  <div class="kpi"><div>نرخ قول غلط / خودیادگیری</div><div class="val">{round(k["false_promise_rate"] * 100, 2)}٪ · {lstats["experience_total"]}</div></div>
</div>

<div class="tabs">
  <button class="tab active" onclick="showTab('t-home',this)">🎯 بریف و آمادگی</button>
  <button class="tab" onclick="showTab('t-copilot',this)">🤖 دستیار هوشمند مدیر</button>
  <button class="tab" onclick="showTab('t-catalog',this)">📦 کاتالوگ ۱۰ثانیه‌ای + ورود اعلامی</button>
  <button class="tab" onclick="showTab('t-market',this)">📊 رادار قیمت و بازیابی فروش</button>
  <button class="tab" onclick="showTab('t-ops',this)">⚙️ سیاست‌ها، کانال، مالی و Qwen</button>
</div>

<div id="t-home" class="panel active">
  <div class="cols">
    <div class="card"><h3>🎯 ۳ تصمیم امروز مدیر</h3>{decs}</div>
    <div class="card"><h3>🧠 یک‌بار بپرس، همیشه بدان</h3>{gap_rows}</div>
  </div>
  <div class="cols">
    <div class="card"><h3>🚀 نقشه ارتقای امتیاز آمادگی ({plan["current_score"]} ← {plan["projected_score"]})</h3>{plan_rows}</div>
    <div class="card"><h3>📦 آخرین سفارش‌ها (ماشین حالت)</h3>
      <table><thead><tr><th>شماره</th><th>کانال</th><th>جمع</th><th>وضعیت</th></tr></thead><tbody>{ord_rows}</tbody></table>
    </div>
  </div>
</div>

<div id="t-copilot" class="panel">
  <div class="card">
    <h3>🤖 دستیار مکالمه‌ای مدیرفروشگاه (Business OS Copilot)</h3>
    <p class="muted">تمام اعداد مستقیماً از دیتابیس خوانده می‌شوند؛ از مدل فقط برای تحلیل فارسی استفاده می‌شود.</p>
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.6rem">
      <button class="sec" onclick="askCop('وضعیت امروز فروشگاهم چطوره؟')">وضعیت امروز؟</button>
      <button class="sec" onclick="askCop('کدوم کالاهام گرون‌تر از بازاره؟')">رادار قیمت رقبا</button>
      <button class="sec" onclick="askCop('فروش از دست رفته و پیگیری ۲۴ ساعته چقدره؟')">فروش از دست رفته</button>
      <button class="sec" onclick="askCop('طراحی کمپین تخفیف و پکیج هوشمند')">کمپین و تخفیف</button>
      <button class="sec" onclick="askCop('بهینه‌سازی کپشن کالاهای قیمت دایرکت')">بهینه‌سازی کپشن</button>
      <button class="sec" onclick="askCop('گزارش سود و تسویه مالی رو بده')">گزارش مالی M7</button>
      <button class="sec" onclick="askCop('چطور امتیاز آمادگی ایجنتی رو بالا ببرم؟')">ارتقای امتیاز</button>
    </div>
    <div style="display:flex;gap:.5rem;margin-bottom:.7rem">
      <input id="cop-q" placeholder="مثلاً: وضعیت امروز یا «سرم نیاسینامید اوردینری ۵۸۰ هزار تومان ثبت کن»...">
      <label style="display:flex;align-items:center;gap:.3rem;font-size:.8rem"><input type="checkbox" id="cop-llm"> Qwen</label>
      <button onclick="askCop()">ارسال به دستیار</button>
    </div>
    <div id="cop-out" class="outbox">پاسخ دستیار اینجا نمایش داده می‌شود...</div>
  </div>
</div>

<div id="t-catalog" class="panel">
  <div class="cols">
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:.5rem;flex-wrap:wrap">
        <h3 style="margin:0">⚡ صف تأیید ۱۰ثانیه‌ای کاتالوگ (M1)</h3>
        <button class="ok" onclick="syncPending()">🤖 استخراج خودکار از پست‌ها (Qwen-VL)</button>
      </div>
      <div id="sync-out" class="muted" style="margin:.4rem 0"></div>
      {cat_rows}
    </div>
    <div class="card"><h3>🎙️ ورود سریع صوتی و تصویری (Path B — ۲ دقیقه بدون نیاز به اینستاگرام)</h3>
      <p class="muted">متن یا لیست کالا را بنویسید، یا فایل صوتی (ویس) و عکس قفسه/محصول را انتخاب کنید تا با ASR و Qwen-VL ثبت شود:</p>
      <textarea id="dec-txt" placeholder="تینت لب کاتینکا قیمت ۳۲۰ هزار تومان&#10;ضدآفتاب سنتلا قیمت ۷۸۰ هزار تومان"></textarea>
      <div style="display:flex;gap:.5rem;margin-top:.5rem;flex-wrap:wrap;align-items:center">
        <input id="dec-stock" type="number" placeholder="موجودی اولیه (مثلاً ۵)" style="max-width:140px">
        <label style="font-size:.78rem">🖼️ عکس: <input id="dec-img" type="file" accept="image/*" style="max-width:180px;font-size:.75rem"></label>
        <label style="font-size:.78rem">🎙️ ویس: <input id="dec-audio" type="file" accept="audio/*" style="max-width:180px;font-size:.75rem"></label>
        <label style="display:flex;align-items:center;gap:.3rem;font-size:.78rem"><input id="dec-confirm" type="checkbox" checked> انتشار فوری در /catalog</label>
        <button class="ok" onclick="submitDeclared()">ثبت فوری در کاتالوگ</button>
      </div>
      <div id="dec-out" class="muted" style="margin-top:.5rem"></div>
    </div>
  </div>
</div>

<div id="t-market" class="panel">
  <div class="card">
    <h3>📊 رادار قیمت بازار (رقابتی: {sm["competitive"]} · گران: {sm["overpriced"]} · ارزان: {sm["underpriced"]} · قیمت دایرکت: {sm["on_request"]})</h3>
    <table><thead><tr><th>محصول</th><th>قیمت شما</th><th>میانه بازار</th><th>وضعیت</th><th>پیشنهاد</th></tr></thead><tbody>{bench_rows}</tbody></table>
  </div>
  <div class="card">
    <h3>💬 بازیابی فروش ازدست‌رفته (۲۴ساعته: {recovery["within_24h_count"]} · منقضی: {recovery["expired_window_count"]})</h3>
    {lead_rows}
    <div style="display:flex;gap:.5rem;margin-top:.7rem">
      <button onclick="runRecovery(true)">پیش‌نمایش امن پیگیری‌ها (dry-run)</button>
      <button class="ok" onclick="runRecovery(false)">ارسال واقعی درون پنجره ۲۴ساعته</button>
    </div>
    <div id="rec-out" class="outbox" style="margin-top:.6rem"></div>
  </div>
  <div class="card">
    <h3>🚀 استودیو رشد: کمپین‌ساز هوشمند + بهینه‌ساز کپشن «قیمت دایرکت»</h3>
    <p class="muted">کمپین‌ها دقیقاً درون سقف تخفیف فروشگاه طراحی می‌شوند و کپشن‌ها با قیمت قطعی هم‌رده بازار بازنویسی می‌شوند.</p>
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.6rem">
      <button onclick="suggestCampaigns()">🎯 طراحی کمپین و باندل هوشمند</button>
      <button class="ok" onclick="optimizeCaptions()">✍️ بازنویسی کپشن «قیمت دایرکت»</button>
    </div>
    <div id="growth-out" class="outbox">برای دریافت پیشنهاد کمپین یا کپشن جدید کلیک کنید...</div>
  </div>
</div>

<div id="t-ops" class="panel">
  <div class="cols">
    <div class="card"><h3>🛡️ سیاست‌گذاری کد-محور (Policy-as-Code)</h3>
      <div class="row"><span>ارسال تهران (تومان)</span><input id="pol-teh" type="number" value="{int(pol_d["shipping_tehran_toman"])}"></div>
      <div class="row"><span>ارسال شهرستان (تومان)</span><input id="pol-oth" type="number" value="{int(pol_d["shipping_other_toman"])}"></div>
      <div class="row"><span>ارسال رایگان بالای (تومان)</span><input id="pol-free" type="number" value="{int(pol_d.get("free_shipping_threshold_toman") or 0)}"></div>
      <div class="row"><span>مهلت مرجوعی (روز)</span><input id="pol-ret" type="number" value="{int(pol_d["return_window_days"])}"></div>
      <div class="row"><span>سقف تخفیف ایجنت (٪)</span><input id="pol-disc" type="number" step="0.5" value="{float(pol_d["max_discount_pct"])}"></div>
      <button style="margin-top:.6rem" onclick="savePolicy()">ذخیره سیاست‌ها</button>
    </div>
    <div class="card"><h3>🏪 غرفه‌های چندکاناله (M5) + مالی (M7)</h3>
      <p>فروش کل: <b>{pnl["gross_gmv_toman"]:,} ت</b> · کارمزد کانال/درگاه: <b>{pnl["channel_fees_toman"] + pnl["gateway_fees_toman"]:,} ت</b> · خالص قابل تسویه: <b>{pnl["net_available_payout_toman"]:,} ت</b></p>
      {booth_rows}
      <div style="display:flex;gap:.5rem;margin-top:.6rem">
        <select id="b-plat"><option value="basalam">باسلام</option><option value="torob">ترب</option><option value="emalls">ایمالز</option></select>
        <input id="b-handle" placeholder="شناسه غرفه...">
        <button onclick="addBooth()">ساخت غرفه</button>
      </div>
      <div style="margin-top:.6rem"><a class="btn sec" href="/api/seller/export?page_id={pid}">⬇️ خروجی کامل JSON (بدون قفل‌شدگی)</a></div>
    </div>
  </div>
  <div class="card">
    <h3>🧠 پروب زنده Qwen از همین هاست cPanel</h3>
    <p class="muted">بررسی می‌کند آیا همین سرور وب به مدل Qwen (`QWEN_BASE_URL`) دسترسی دارد یا خیر.</p>
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.6rem">
      <button onclick="probeLlm(false,false)">بررسی /models (سریع)</button>
      <button onclick="probeLlm(true,false)">تست متنی JSON</button>
      <button class="ok" onclick="probeLlm(true,true)">🖼️ تست کامل متن + تصویر (Qwen-VL-30B)</button>
    </div>
    <div id="llm-out" class="outbox">برای تست دکمه بالا را بزنید. اندپوینت‌های ماشین: /mcp · /.well-known/ucp · /a2a · /llms.txt · /feeds/products.xml</div>
  </div>
</div>
</div>
<script>
const PID={pid};
function switchPage(v){{location.href='/dashboard?page_id='+encodeURIComponent(v);}}
function showTab(id,btn){{document.querySelectorAll('.panel').forEach(p=>p.classList.remove('active'));document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));document.getElementById(id).classList.add('active');if(btn)btn.classList.add('active');}}
async function setAut(v){{await fetch('/api/seller/policy',{{method:'PUT',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,autonomy_level:v}})}});location.reload();}}
async function toggleKS(en){{await fetch('/api/seller/kill-switch',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,enabled:en}})}});location.reload();}}
async function ansGap(id){{const txt=document.getElementById('ka-'+id).value.trim();if(!txt)return;await fetch('/api/seller/knowledge/'+id+'/answer',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{answer_text:txt}})}});location.reload();}}
async function askCop(preset){{const el=document.getElementById('cop-q');if(preset)el.value=preset;const msg=el.value.trim();if(!msg)return;const useLlm=document.getElementById('cop-llm').checked;document.getElementById('cop-out').textContent='در حال تحلیل...';const r=await fetch('/api/seller/copilot',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,message:msg,use_llm:useLlm}})}});const d=await r.json();document.getElementById('cop-out').textContent=d.reply_fa||JSON.stringify(d);}}
async function saveSku(id,act){{const pv=document.getElementById('cp-'+id).value;const sv=document.getElementById('cs-'+id).value;await fetch('/api/seller/catalog/bulk-verify',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,decisions:[{{product_id:id,action:act,price_toman:pv?parseInt(pv,10):null,on_hand:sv!==''?parseInt(sv,10):null}}]}})}});location.reload();}}
async function syncPending(){{document.getElementById('sync-out').textContent='در حال استخراج از پست‌های خام با Qwen-VL...';const r=await fetch('/api/seller/catalog/sync-pending',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID}})}});const d=await r.json();document.getElementById('sync-out').textContent='پردازش شد: '+(d.processed||0)+' پست | محصول جدید: '+(d.products||0)+' (VLM='+d.used_vlm+')';if((d.products||0)>0)location.reload();}}
async function submitDeclared(){{const txt=document.getElementById('dec-txt').value.trim();const f=document.getElementById('dec-img').files[0];const af=document.getElementById('dec-audio').files[0];if(!txt&&!f&&!af)return;const st=document.getElementById('dec-stock').value;const stock=st!==''?parseInt(st,10):null;const autoConfirm=document.getElementById('dec-confirm').checked;const readB64=file=>new Promise((res,rej)=>{{const rd=new FileReader();rd.onload=()=>res(String(rd.result||''));rd.onerror=rej;rd.readAsDataURL(file);}});if(f||af){{document.getElementById('dec-out').textContent='در حال استخراج صوتی/تصویری (ASR + Qwen-VL)...';const payload={{page_id:PID,transcript_text:txt||null,default_on_hand:stock,auto_confirm:autoConfirm,use_llm:true}};if(f){{payload.image_base64=await readB64(f);payload.image_ext=(f.name.split('.').pop()||'jpg').toLowerCase();}}if(af){{payload.audio_base64=await readB64(af);payload.audio_ext=(af.name.split('.').pop()||'ogg').toLowerCase();}}const r=await fetch('/api/seller/ingest-voice',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(payload)}});const d=await r.json();document.getElementById('dec-out').innerHTML='ثبت شد: '+d.created+' جدید، '+d.merged+' به‌روزرسانی — <a style="color:#38bdf8" href="/catalog?page_id='+PID+'">مشاهده در /catalog ↗</a>';return;}}const r=await fetch('/api/seller/ingest-declared',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,items_text:txt,default_on_hand:stock,auto_confirm:autoConfirm}})}});const d=await r.json();document.getElementById('dec-out').innerHTML='ثبت شد: '+d.created+' جدید، '+d.merged+' به‌روزرسانی — <a style="color:#38bdf8" href="/catalog?page_id='+PID+'">مشاهده در /catalog ↗</a>';}}
async function runRecovery(dry){{const r=await fetch('/api/seller/recovery/dispatch',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,dry_run:dry}})}});const d=await r.json();document.getElementById('rec-out').textContent=JSON.stringify(d,null,2);}}
async function suggestCampaigns(){{document.getElementById('growth-out').textContent='در حال طراحی کمپین...';const r=await fetch('/api/seller/campaigns/suggest',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID}})}});const d=await r.json();document.getElementById('growth-out').textContent=(d.campaigns||[]).map(c=>c.title+'\\n'+c.story_copy_fa).join('\\n\\n')||'کالای قیمت‌دار کافی برای کمپین ثبت نشده است.';}}
async function optimizeCaptions(){{document.getElementById('growth-out').textContent='در حال بازنویسی کپشن‌ها...';const r=await fetch('/api/seller/captions/optimize',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,use_llm:true}})}});const d=await r.json();document.getElementById('growth-out').textContent=(d.items||[]).map(it=>it.title_fa+'\\n'+it.optimized_caption_fa).join('\\n\\n')||'همه محصولات قیمت صریح دارند.';}}
async function savePolicy(){{await fetch('/api/seller/policy',{{method:'PUT',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,shipping_tehran_toman:parseInt(document.getElementById('pol-teh').value||'0',10),shipping_other_toman:parseInt(document.getElementById('pol-oth').value||'0',10),free_shipping_threshold_toman:parseInt(document.getElementById('pol-free').value||'0',10),return_window_days:parseInt(document.getElementById('pol-ret').value||'7',10),max_discount_pct:parseFloat(document.getElementById('pol-disc').value||'0')}})}});location.reload();}}
async function addBooth(){{const h=document.getElementById('b-handle').value.trim();if(!h)return;await fetch('/api/syndication/booths',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:PID,platform:document.getElementById('b-plat').value,booth_handle:h}})}});location.reload();}}
async function probeLlm(chat,vis){{document.getElementById('llm-out').textContent='در حال بررسی از هاست...';const r=await fetch('/api/system/llm-probe?reload_env=1&chat_test='+(chat?'1':'0')+'&vision_test='+(vis?'1':'0'));const d=await r.json();document.getElementById('llm-out').textContent=JSON.stringify(d,null,2);}}
</script></body></html>"""


_VOICE_AUDIO_EXTS = {"wav", "mp3", "ogg", "m4a", "webm"}
_VOICE_IMAGE_EXTS = {"jpg", "jpeg", "png", "webp"}


def _decode_b64_upload(
    raw_b64: str, ext: str, allowed_exts: set[str], max_bytes: int
) -> tuple[bytes, str]:
    clean_ext = ext.strip().lstrip(".").lower()
    if clean_ext not in allowed_exts:
        raise HTTPException(status_code=422, detail=f"پسوند مجاز نیست: .{clean_ext}")
    payload = raw_b64.split(",", 1)[-1].strip()
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail="داده base64 نامعتبر است") from exc
    if not data or len(data) > max_bytes:
        raise HTTPException(status_code=422, detail="حجم فایل نامعتبر یا بیشتر از حد مجاز است")
    return data, clean_ext


@router.post("/api/seller/ingest-declared")
async def post_ingest_declared(req: DeclaredIngestReq) -> dict[str, Any]:
    """مسیر B (اعلام‌محور + ادمین صوتی): ثبت مستقیم کاتالوگ از متن/ویس فروشنده بدون وابستگی متا."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        res = await ingest_seller_declared(
            session,
            req.page_id,
            items_text=req.items_text,
            audio_path=Path(req.audio_path) if req.audio_path else None,
            default_on_hand=req.default_on_hand,
            auto_confirm=req.auto_confirm,
            reviewer=req.reviewer,
        )
        await session.commit()
    return {"ok": True, **res}


@router.post("/api/seller/ingest-voice")
async def post_ingest_voice(req: VoiceOrPhotoIngestReq) -> dict[str, Any]:
    """ورود کاتالوگ صوتی و تصویری در ۲ دقیقه (مسیر B پیشرفته با ASR + Qwen-VL-30B)."""
    combined_text = req.items_text or req.transcript_text
    if not (combined_text or req.audio_base64 or req.image_base64):
        raise HTTPException(
            status_code=422, detail="حداقل یکی از متن/رونوشت، فایل صوتی یا تصویر محصول الزامی است"
        )
    settings = get_settings()
    upload_dir = Path(settings.media_dir) / "declared"
    upload_dir.mkdir(parents=True, exist_ok=True)

    audio_path: Path | None = None
    image_paths: list[Path] = []
    if req.audio_base64:
        adata, aext = _decode_b64_upload(
            req.audio_base64, req.audio_ext, _VOICE_AUDIO_EXTS, 8 * 1024 * 1024
        )
        audio_path = upload_dir / f"voice_{uuid.uuid4().hex[:12]}.{aext}"
        audio_path.write_bytes(adata)
    if req.image_base64:
        idata, iext = _decode_b64_upload(
            req.image_base64, req.image_ext, _VOICE_IMAGE_EXTS, 5 * 1024 * 1024
        )
        img_path = upload_dir / f"photo_{uuid.uuid4().hex[:12]}.{iext}"
        img_path.write_bytes(idata)
        image_paths.append(img_path)

    ai_prov: Any = None
    if image_paths and req.use_llm:
        cand = get_ai_provider()
        if isinstance(cand, OpenAICompatProvider):
            h = await cand.health()
            if h.get("ok"):
                ai_prov = cand
            else:
                await cand.aclose()
        else:
            ai_prov = cand

    await ensure_schema()
    factory = get_session_factory()
    try:
        async with factory() as session:
            res = await ingest_seller_declared(
                session,
                req.page_id,
                items_text=combined_text,
                audio_path=audio_path,
                image_paths=image_paths or None,
                default_on_hand=req.default_on_hand,
                auto_confirm=req.auto_confirm,
                reviewer=req.reviewer,
                ai=ai_prov,
            )
            await session.commit()
        return {"ok": True, "used_vlm": ai_prov is not None, **res}
    finally:
        if ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()


@router.get("/api/seller/finance")
async def get_seller_finance(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    """دفترکل مالی فروشنده (M7 Finance — GMV، کارمزد کانال/درگاه و تسویه‌ی خالص)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        return await compute_seller_finance_pnl(session, pid)


@router.get("/api/seller/export")
async def export_seller_data(page_id: int | None = Query(default=None)) -> dict[str, Any]:
    """خروجی کامل داده‌های فروشنده بدون قفل‌شدگی (No Data Lock-in — بخش ۱۲.۳ سند نهایی)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        page = (await session.execute(select(Page).where(Page.id == pid))).scalar_one_or_none()
        prods = (
            (await session.execute(select(Product).where(Product.page_id == pid))).scalars().all()
        )
        prod_ids = [p.id for p in prods]
        variants = (
            (await session.execute(select(Variant).where(Variant.product_id.in_(prod_ids))))
            .scalars()
            .all()
            if prod_ids
            else []
        )
        var_ids = [v.id for v in variants]
        offers = (
            (await session.execute(select(Offer).where(Offer.variant_id.in_(var_ids))))
            .scalars()
            .all()
            if var_ids
            else []
        )
        evs = (
            (await session.execute(select(Evidence).where(Evidence.product_id.in_(prod_ids))))
            .scalars()
            .all()
            if prod_ids
            else []
        )
        pol = await get_or_create_seller_policy(session, pid)
        gaps = (
            (await session.execute(select(KnowledgeRequest).where(KnowledgeRequest.page_id == pid)))
            .scalars()
            .all()
        )
        orders = (await session.execute(select(Order).where(Order.page_id == pid))).scalars().all()
        audits = (
            (
                await session.execute(
                    select(AgentActionAudit).where(AgentActionAudit.page_id == pid).limit(500)
                )
            )
            .scalars()
            .all()
        )
        await session.commit()
    return {
        "schema_version": "peyja-export-v1",
        "page": {
            "id": page.id,
            "username": page.username,
            "account_id": page.account_id,
            "plan_tier": page.plan_tier,
            "niche": page.niche,
        }
        if page
        else {"id": pid},
        "policy": {
            "autonomy_level": pol.autonomy_level,
            "kill_switch": pol.kill_switch,
            "shipping_tehran_toman": pol.shipping_tehran_toman,
            "shipping_other_toman": pol.shipping_other_toman,
            "return_window_days": pol.return_window_days,
            "max_discount_pct": pol.max_discount_pct,
            "policies_json": pol.policies_json,
        },
        "products": [
            {
                "id": p.id,
                "title_fa": p.title_fa,
                "canonical_key": p.canonical_key,
                "category": p.category,
                "status": p.status,
                "attributes": p.attributes,
            }
            for p in prods
        ],
        "variants": [
            {
                "id": v.id,
                "product_id": v.product_id,
                "on_hand": v.on_hand,
                "version": v.version,
            }
            for v in variants
        ],
        "offers": [
            {
                "id": o.id,
                "variant_id": o.variant_id,
                "price_minor": o.price_minor,
                "stock_state": o.stock_state,
                "stale": o.stale,
            }
            for o in offers
        ],
        "evidence": [
            {
                "id": e.id,
                "product_id": e.product_id,
                "source_type": e.source_type,
                "source_id": e.source_id,
                "method": e.method,
                "confidence": e.confidence,
                "verified_by": e.verified_by,
            }
            for e in evs
        ],
        "knowledge_requests": [
            {"id": g.id, "topic": g.topic, "question_fa": g.question_fa, "status": g.status}
            for g in gaps
        ],
        "orders": [
            {"order_no": o.order_no, "status": o.status, "total_toman": o.total_toman}
            for o in orders
        ],
        "audits": [
            {
                "replay_ref": a.replay_ref,
                "tool_name": a.tool_name,
                "verdict": a.verifier_verdict,
            }
            for a in audits
        ],
    }


@router.get("/api/seller/audit/{replay_ref}")
async def get_audit_replay(replay_ref: str) -> dict[str, Any]:
    """بازپخش کامل یک تصمیم/اکشن ایجنتی با شناسه `replay_ref` (بخش ۵.۴)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rec = await replay_audit_action(session, replay_ref)
    if rec is None:
        raise HTTPException(status_code=404, detail="رکورد ممیزی پیدا نشد")
    return rec


@router.get("/api/agency/overview")
async def get_agency_overview(admin_owner: str | None = Query(default=None)) -> dict[str, Any]:
    """نمای یکپارچه ادمین/آژانس برای مدیریت چند پیج هم‌زمان (M8 Admin Copilot — ۱ ادمین = ۲۰ پیج)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        stmt = select(Page).order_by(Page.id.asc())
        if admin_owner:
            stmt = stmt.where(Page.admin_owner == admin_owner)
        pages = (await session.execute(stmt)).scalars().all()
        summaries: list[dict[str, Any]] = []
        for pg in pages:
            br = await build_owner_briefing(session, pg.id)
            summaries.append(
                {
                    "page_id": pg.id,
                    "username": pg.username,
                    "plan_tier": pg.plan_tier,
                    "autonomy_level": br["autonomy_level"],
                    "kill_switch": br["kill_switch"],
                    "kpis": br["kpis"],
                }
            )
        await session.commit()
    return {
        "admin_owner": admin_owner or "all",
        "managed_pages": len(summaries),
        "total_aico_count": sum(s["kpis"]["aico_count"] for s in summaries),
        "total_recoverable_toman": sum(s["kpis"]["revenue_recovered_toman"] for s in summaries),
        "pages": summaries,
    }


@router.get("/dashboard", response_class=HTMLResponse)
async def seller_dashboard(page_id: int | None = Query(default=None)) -> HTMLResponse:
    """داشبورد یکپارچه‌ی فروشنده (PWA-ready RTL بدون وابستگی بیرونی)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        pages_rows = (await session.execute(select(Page).order_by(Page.id.asc()))).scalars().all()
        pages_list = [{"id": pg.id, "username": pg.username} for pg in pages_rows]
        pol = await get_or_create_seller_policy(session, pid)
        briefing = await build_owner_briefing(session, pid)
        recovery = await detect_sales_recovery(session, page_id=pid)
        orders = await list_orders(session, page_id=pid, limit=15)
        gaps = await list_knowledge_queue(session, page_id=pid, status="open", limit=10)
        lstats = await get_learning_stats(session)
        catalog_items = await query_catalog(session, page_id=pid, include_rejected=False, limit=30)
        benchmark = await benchmark_seller_catalog(session, pid)
        readiness_plan = await compute_readiness_plan(session, pid)
        finance_pnl = await compute_seller_finance_pnl(session, pid)
        booth_rows = (
            (
                await session.execute(
                    select(MarketplaceBooth)
                    .where(MarketplaceBooth.page_id == pid)
                    .order_by(MarketplaceBooth.id.desc())
                )
            )
            .scalars()
            .all()
        )
        booths = [
            {
                "id": b.id,
                "platform": b.platform,
                "booth_handle": b.booth_handle,
                "status": b.status,
                "synced_skus": b.synced_skus_count,
            }
            for b in booth_rows
        ]
        policy_data = {
            "shipping_tehran_toman": pol.shipping_tehran_toman,
            "shipping_other_toman": pol.shipping_other_toman,
            "free_shipping_threshold_toman": pol.free_shipping_threshold_toman,
            "return_window_days": pol.return_window_days,
            "max_discount_pct": pol.max_discount_pct,
            "escrow_enabled": pol.escrow_enabled,
        }
        await session.commit()
    return HTMLResponse(
        _render_dashboard_html(
            briefing=briefing,
            recovery=recovery,
            orders=orders,
            gaps=gaps,
            lstats=lstats,
            pages_list=pages_list,
            catalog_items=catalog_items,
            benchmark=benchmark,
            readiness_plan=readiness_plan,
            finance_pnl=finance_pnl,
            booths=booths,
            policy_data=policy_data,
        )
    )
