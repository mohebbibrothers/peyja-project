"""کنسول فروشنده (Seller OS Cockpit)، هوش تجاری (BI)، صف دانش یک‌بار-بپرس و مدیریت نردبان A0-A4."""

from __future__ import annotations

import base64
import binascii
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
from peyja.ingest.declared import ingest_seller_declared, repair_dirty_catalog_items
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
from peyja.ui.dashboard import render_dashboard_html
from peyja.ui.trust import render_trust_passport_html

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
    use_llm: bool = True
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
    use_llm: bool = True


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


@router.post("/api/seller/catalog/repair")
async def post_repair_catalog(req: PageActionReq) -> dict[str, Any]:
    """پاکسازی و اصلاح خودکار عناوین دارای قیمت/کارتن و حذف قیمت‌های توهمی (مثل حجم به جای میلیون)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rep = await repair_dirty_catalog_items(session, req.page_id)
        await session.commit()
    return {"ok": True, **rep}


@router.post("/api/seller/catalog/sync-pending")
async def post_sync_pending_catalog(req: PageActionReq) -> dict[str, Any]:
    """اجرای فوری استخراج کاتالوگ (وب‌هوک‌های فوروارد دایرکت + بایگانی مدیا + Qwen-VL + قوانین)."""
    from sqlalchemy import or_

    from peyja.ingest.media import MediaArchiver, media_urls_from_raw, video_urls_from_raw
    from peyja.loop.dispatcher import (
        dispatch_conversation_message_fetches,
        extract_conversation_ids_from_payload,
        ingest_forwarded_dm_events,
        ingest_official_posts_event,
    )
    from peyja.models import MediaFile, RawItem, WebhookEvent

    await ensure_schema()
    ai_prov: Any = None
    cand = get_ai_provider()
    if isinstance(cand, OpenAICompatProvider):
        if cand._base_url:
            h = await cand.health()
            if h.get("ok"):
                ai_prov = cand
            else:
                await cand.aclose()
        else:
            await cand.aclose()
    else:
        ai_prov = cand

    factory = get_session_factory()
    archived_files = 0
    replayed_forwards = 0
    fetched_threads = 0
    try:
        async with factory() as session:
            pg = (
                await session.execute(select(Page).where(Page.id == req.page_id))
            ).scalar_one_or_none()
            # بازپخش وب‌هوک‌های فوروارد دایرکت و پست‌های ذخیره‌شده‌ی همین صفحه (حتی اگر media_count=0 باشد)
            wh_stmt = select(WebhookEvent).where(
                or_(
                    WebhookEvent.event_type == "action.list_posts",
                    WebhookEvent.event_type.like("action.conversation%"),
                    WebhookEvent.event_type.in_(
                        ("messaging", "message", "message_echoes", "echo", "messages")
                    ),
                )
            )
            if pg is not None and pg.account_id:
                wh_stmt = wh_stmt.where(
                    or_(
                        WebhookEvent.account_id == pg.account_id,
                        WebhookEvent.account_id.is_(None),
                    )
                )
            for wh in (
                (await session.execute(wh_stmt.order_by(WebhookEvent.id.asc()))).scalars().all()
            ):
                if not isinstance(wh.payload, dict):
                    continue
                if (
                    wh.event_type == "action.list_posts"
                    or str(wh.payload.get("action", "")) == "list_posts"
                ):
                    await ingest_official_posts_event(session, wh.payload)
                else:
                    if wh.event_type == "action.conversation_conversations":
                        cids = extract_conversation_ids_from_payload(wh.payload)
                        eff_acc = str(wh.account_id or (pg.account_id if pg else "") or "")
                        if cids and eff_acc:
                            fetched = await dispatch_conversation_message_fetches(
                                eff_acc, cids, max_threads=8
                            )
                            fetched_threads += int(fetched.get("requested_threads") or 0)
                    fwd_res = await ingest_forwarded_dm_events(
                        session, wh.payload, page_id=req.page_id
                    )
                    if fwd_res is not None:
                        replayed_forwards += int(fwd_res.get("forwarded") or 0)

            raws = (
                (
                    await session.execute(
                        select(RawItem)
                        .where(
                            RawItem.page_id == req.page_id,
                            RawItem.kind.in_(("media", "dm_forward")),
                        )
                        .order_by(RawItem.id.desc())
                        .limit(35)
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
            "replayed_forwards": replayed_forwards,
            "fetched_threads": fetched_threads,
            "archived_files": archived_files,
            **stats,
        }
    finally:
        if ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()


@router.post("/api/seller/sync-official-forwards")
async def post_sync_official_forwards(req: PageActionReq) -> dict[str, Any]:
    """همگام‌سازی واقعی مکالمات، پیام‌ها، لاگ‌ها و فورواردهای دایرکت از BoxAPI Official."""
    from peyja.loop.dispatcher import sync_official_logs_and_conversations
    from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError

    await ensure_schema()
    settings = get_settings()
    official_triggered: dict[str, Any] = {
        "conversations_requested": False,
        "posts_requested": False,
        "logs_synced": {},
    }
    factory = get_session_factory()
    async with factory() as session:
        pg = (
            await session.execute(select(Page).where(Page.id == req.page_id))
        ).scalar_one_or_none()
        acc_id = pg.account_id if pg else None
        if acc_id and settings.boxapi_api_key:
            official_triggered["logs_synced"] = await sync_official_logs_and_conversations(
                session, page_id=req.page_id, account_id=acc_id
            )
            await session.commit()
    if acc_id and settings.boxapi_api_key:
        prov = BoxApiOfficialProvider()
        try:
            try:
                official_triggered["conversations"] = await prov.get_conversations(acc_id)
                official_triggered["conversations_requested"] = True
            except OfficialApiError as exc:
                official_triggered["conversations_error"] = str(exc)
            try:
                official_triggered["posts"] = await prov.list_posts(acc_id)
                official_triggered["posts_requested"] = True
            except OfficialApiError as exc:
                official_triggered["posts_error"] = str(exc)
        finally:
            await prov.aclose()
    sync_res = await post_sync_pending_catalog(req)
    return {**sync_res, "official_triggered": official_triggered}


@router.get("/trust/{page_id:int}", response_class=HTMLResponse)
async def public_trust_passport_html(page_id: int) -> HTMLResponse:
    """کارت عمومی پاسپورت اعتماد فروشگاه (قابل اشتراک‌گذاری با خریداران و ایجنت‌ها)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
        tp = await compute_trust_passport(session, page_id)
        await session.commit()
    handle = str(pg.username if pg else f"page-{page_id}")
    return HTMLResponse(render_trust_passport_html(page_id=page_id, handle=handle, passport=tp))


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
    return render_dashboard_html(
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


async def _optional_healthy_ai(use_llm: bool) -> Any:
    if not use_llm:
        return None
    cand = get_ai_provider()
    if isinstance(cand, OpenAICompatProvider):
        if not cand._base_url:
            await cand.aclose()
            return None
        h = await cand.health()
        if h.get("ok"):
            return cand
        await cand.aclose()
        return None
    return cand


@router.post("/api/seller/ingest-declared")
async def post_ingest_declared(req: DeclaredIngestReq) -> dict[str, Any]:
    """مسیر B (اعلام‌محور + ادمین صوتی): ثبت مستقیم کاتالوگ از متن/ویس فروشنده بدون وابستگی متا."""
    await ensure_schema()
    ai_prov = await _optional_healthy_ai(req.use_llm)
    factory = get_session_factory()
    try:
        async with factory() as session:
            res = await ingest_seller_declared(
                session,
                req.page_id,
                items_text=req.items_text,
                audio_path=Path(req.audio_path) if req.audio_path else None,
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

    ai_prov = await _optional_healthy_ai(req.use_llm)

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
