"""کنسول فروشنده (Seller OS Cockpit)، هوش تجاری (BI)، صف دانش یک‌بار-بپرس و مدیریت نردبان A0-A4."""

from __future__ import annotations

import html
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from peyja.analytics.intelligence import (
    build_owner_briefing,
    detect_sales_recovery,
    mine_voc_insights,
)
from peyja.catalog_query import get_learning_stats
from peyja.commerce.orders import list_orders
from peyja.db import ensure_schema, get_session_factory
from peyja.models import Page
from peyja.runtime.governor import evaluate_cost_governor, evaluate_quota_budget
from peyja.runtime.knowledge import (
    answer_knowledge_request,
    get_or_create_seller_policy,
    list_knowledge_queue,
    update_seller_policy,
)
from peyja.runtime.verifier import check_and_enforce_false_promise_guard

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


class KillSwitchReq(BaseModel):
    page_id: int = 1
    enabled: bool


class KnowledgeAnswerReq(BaseModel):
    answer_text: str = Field(..., min_length=1, max_length=1000)
    price_toman: int | None = Field(default=None, ge=1000, le=5_000_000_000)
    reviewer: str = "seller"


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


def _render_dashboard_html(
    *,
    briefing: dict[str, Any],
    recovery: dict[str, Any],
    orders: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    lstats: dict[str, Any],
) -> str:
    k = briefing["kpis"]
    decs = (
        "".join(
            f'<div class="dec"><div><b>{html.escape(d["title"])}</b></div>'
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
    ord_rows = (
        "".join(
            f"<tr><td>{html.escape(o['order_no'])}</td><td>{html.escape(o['channel'])}</td>"
            f'<td>{int(o["total_toman"]):,} ت</td><td><span class="pill">{html.escape(o["status"])}</span></td></tr>'
            for o in orders[:8]
        )
        or '<tr><td colspan="4" class="muted">هنوز سفارشی ثبت نشده است.</td></tr>'
    )
    pid = int(briefing["page_id"])
    ks = bool(briefing["kill_switch"])
    aut = html.escape(str(briefing["autonomy_level"]))
    return f"""<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>کنسول سیستم‌عامل فروش پیجا</title>
<style>
body{{font-family:Tahoma,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:1.4rem}}
.wrap{{max-width:1180px;margin:0 auto;display:grid;gap:1rem}}
.top{{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:1rem;background:#111827;border:1px solid #1f2937;padding:1rem 1.2rem;border-radius:1rem}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.8rem}}
.kpi{{background:#111827;border:1px solid #1f2937;border-radius:.9rem;padding:.9rem}}
.kpi .val{{font-size:1.35rem;font-weight:bold;color:#38bdf8;margin-top:.3rem}}
.cols{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:1rem}}
.card{{background:#111827;border:1px solid #1f2937;border-radius:.9rem;padding:1rem}}
.dec,.row{{display:flex;justify-content:space-between;align-items:center;gap:.6rem;padding:.55rem 0;border-bottom:1px solid #1f2937;flex-wrap:wrap}}
.pill{{background:#1e293b;border:1px solid #334155;padding:.15rem .5rem;border-radius:999px;font-size:.75rem}}
.btn,button,select{{background:#0284c7;color:#fff;border:none;border-radius:.45rem;padding:.4rem .75rem;cursor:pointer;text-decoration:none;font-size:.82rem;font-family:inherit}}
.danger{{background:#dc2626}} .ok{{background:#059669}}
input{{background:#0f172a;color:#f8fafc;border:1px solid #334155;border-radius:.4rem;padding:.35rem .55rem;flex:1;font-family:inherit}}
table{{width:100%;border-collapse:collapse;font-size:.85rem}} th,td{{text-align:right;padding:.45rem;border-bottom:1px solid #1f2937}}
.muted{{color:#94a3b8;font-size:.85rem}}
</style></head><body><div class="wrap">
<div class="top">
  <div><h2 style="margin:0">⚡ کنسول سیستم‌عامل فروش پیجا (Seller OS)</h2>
  <div class="muted">AICO + نردبان خودمختاری A0–A4 + UCP/MCP + بازیابی فروش</div></div>
  <div style="display:flex;gap:.6rem;align-items:center;flex-wrap:wrap">
    <span>خودمختاری:</span>
    <select id="aut" onchange="setAut(this.value)">
      {"".join(f'<option value="{lvl}" {"selected" if lvl == aut else ""}>{lvl}</option>' for lvl in ("A0", "A1", "A2", "A3", "A4"))}
    </select>
    <button id="ksbtn" class="{"danger" if not ks else "ok"}" onclick="toggleKS({str(not ks).lower()})">
      {"⛔ فعال‌سازی Kill-Switch" if not ks else "✅ رفع توقف اضطراری"}
    </button>
    <a class="btn" href="/catalog">ویترین کاتالوگ</a>
  </div>
</div>
<div class="kpis">
  <div class="kpi"><div>سفارش‌های ایجنتی (AICO)</div><div class="val">{k["aico_count"]}</div></div>
  <div class="kpi"><div>امتیاز آمادگی ایجنتی</div><div class="val">{k["agent_readiness_score"]} / 100</div></div>
  <div class="kpi"><div>پاسپورت اعتماد</div><div class="val">{k["trust_score"]} / 100</div></div>
  <div class="kpi"><div>درآمد قابل‌بازیابی (۲۴س)</div><div class="val">{k["revenue_recovered_toman"]:,} ت</div></div>
  <div class="kpi"><div>نرخ قول غلط</div><div class="val">{round(k["false_promise_rate"] * 100, 2)}٪</div></div>
  <div class="kpi"><div>حافظه‌ی خودیادگیری (dev)</div><div class="val">{lstats["experience_total"]}</div></div>
</div>
<div class="cols">
  <div class="card"><h3>🎯 ۳ تصمیم امروز مدیر</h3>{decs}</div>
  <div class="card"><h3>🧠 یک‌بار بپرس، همیشه بدان</h3>{gap_rows}</div>
</div>
<div class="cols">
  <div class="card"><h3>📦 آخرین سفارش‌ها (ماشین حالت)</h3>
    <table><thead><tr><th>شماره</th><th>کانال</th><th>جمع</th><th>وضعیت</th></tr></thead><tbody>{ord_rows}</tbody></table>
  </div>
  <div class="card"><h3>💬 بازیابی فروش ازدست‌رفته</h3>
    <p>مشتریان قیمت‌گرفته در پنجره‌ی ۲۴ ساعته: <b>{recovery["within_24h_count"]}</b> · منقضی‌شده: <b>{recovery["expired_window_count"]}</b></p>
    <div class="muted">اندپوینت‌های زنده ماشین: <code>/mcp</code> · <code>/.well-known/ucp</code> · <code>/llms.txt</code> · <code>/feeds/products.xml</code></div>
  </div>
</div></div>
<script>
async function setAut(v){{await fetch('/api/seller/policy',{{method:'PUT',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:{pid},autonomy_level:v}})}});location.reload();}}
async function toggleKS(en){{await fetch('/api/seller/kill-switch',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{page_id:{pid},enabled:en}})}});location.reload();}}
async function ansGap(id){{const txt=document.getElementById('ka-'+id).value.trim();if(!txt)return;
await fetch('/api/seller/knowledge/'+id+'/answer',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{answer_text:txt}})}});location.reload();}}
</script></body></html>"""


@router.get("/dashboard", response_class=HTMLResponse)
async def seller_dashboard(page_id: int | None = Query(default=None)) -> HTMLResponse:
    """داشبورد یکپارچه‌ی فروشنده (PWA-ready RTL بدون وابستگی بیرونی)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        pid = await _default_page_id(session, page_id)
        briefing = await build_owner_briefing(session, pid)
        recovery = await detect_sales_recovery(session, page_id=pid)
        orders = await list_orders(session, page_id=pid, limit=15)
        gaps = await list_knowledge_queue(session, page_id=pid, status="open", limit=10)
        lstats = await get_learning_stats(session)
        await session.commit()
    return HTMLResponse(
        _render_dashboard_html(
            briefing=briefing, recovery=recovery, orders=orders, gaps=gaps, lstats=lstats
        )
    )
