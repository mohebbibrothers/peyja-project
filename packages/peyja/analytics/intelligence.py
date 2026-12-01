"""هوش تجاری، کشف صدای مشتری (VoC)، بازیابی فروش ازدست‌رفته و بریف صبحگاهی فروشنده (M3/M4)."""

from __future__ import annotations

import datetime as dt
import re
import statistics
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import collect_catalog_price_alerts, query_catalog
from peyja.commerce.trust import compute_agent_readiness, compute_trust_passport
from peyja.extract.catalog import canonical_brand, find_brand, find_product_name, fold
from peyja.loop.windows import WindowState, can_send, window_state
from peyja.models import (
    ActionLog,
    Conversation,
    KnowledgeRequest,
    Message,
    Order,
    Page,
    utcnow,
)
from peyja.runtime.governor import evaluate_cost_governor
from peyja.runtime.knowledge import get_or_create_seller_policy, list_knowledge_queue
from peyja.runtime.verifier import record_agent_audit, verify_outgoing_reply

_INTENT_RE = re.compile(r"(?:قیمت|چند|چنده|موجود|سفارش|خرید|شماره|سایز|رنگ)")
_SHIPPING_RE = re.compile(r"(?:ارسال|پست|پیک|هزینه|تهران|شهرستان|کی\s*میرسه)")
_TRUST_RE = re.compile(r"(?:اصل|اورجینال|فیک|گارانتی|ضمانت|تضمین|مرجوع)")
_OOS_RE = re.compile(r"(?:تموم|ناموجود|شارژ|دوباره\s*میاد)")


async def detect_sales_recovery(
    session: AsyncSession,
    *,
    page_id: int | None = None,
    avg_ticket_toman: int = 450_000,
) -> dict[str, Any]:
    """شناسایی «افرادی که قیمت گرفتند و رفتند» (Sales Recovery — فقط درون پنجره ۲۴ساعته متا قابل‌پیگیری است)."""
    account_filter: set[str] | None = None
    if page_id is not None:
        pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
        if pg and pg.account_id:
            account_filter = {pg.account_id}

    convs = (await session.execute(select(Conversation))).scalars().all()
    orders = (await session.execute(select(Order))).scalars().all()
    ordered_buyers = {o.buyer_id for o in orders if o.status not in ("cancelled",)}

    now = utcnow()
    recoverable_leads: list[dict[str, Any]] = []
    within_24h = 0
    expired = 0

    for conv in convs:
        if account_filter is not None and conv.account_id not in account_filter:
            continue
        if conv.ig_user_id in ordered_buyers:
            continue
        msgs = (
            (
                await session.execute(
                    select(Message)
                    .where(Message.conversation_id == conv.id)
                    .order_by(Message.id.asc())
                )
            )
            .scalars()
            .all()
        )
        inbound = [m for m in msgs if m.direction == "in" and m.text]
        if not inbound:
            continue
        last_in = inbound[-1]
        combined_in = " ".join(m.text or "" for m in inbound)
        if not _INTENT_RE.search(combined_in):
            continue

        exp = conv.window_expires_at
        if exp is not None and exp.tzinfo is None:
            exp = exp.replace(tzinfo=dt.UTC)
        if exp is not None:
            last_inbound_at: dt.datetime | None = exp - dt.timedelta(hours=24)
        elif last_in.sent_at is not None:
            last_inbound_at = (
                last_in.sent_at
                if last_in.sent_at.tzinfo is not None
                else last_in.sent_at.replace(tzinfo=dt.UTC)
            )
        else:
            last_inbound_at = None
        w_state = window_state(last_inbound_at, now=now)
        can_dm_now = w_state == WindowState.OPEN_24H
        if can_dm_now:
            within_24h += 1
        else:
            expired += 1

        matched = await query_catalog(session, q=last_in.text or "", limit=1)
        est_value = (
            int(matched[0]["price_toman"])
            if (matched and matched[0].get("price_toman"))
            else avg_ticket_toman
        )
        product_hint = (
            matched[0]["title_fa"]
            if matched
            else (find_product_name(combined_in) or "محصول استعلام‌شده")
        )
        recoverable_leads.append(
            {
                "conversation_id": conv.id,
                "account_id": conv.account_id,
                "buyer_id": conv.ig_user_id,
                "last_message": (last_in.text or "")[:160],
                "product_hint": product_hint,
                "estimated_value_toman": est_value,
                "window_state": w_state.value,
                "can_follow_up_now": can_dm_now,
                "suggested_follow_up": (
                    f"سلام 🌸 درباره‌ی «{product_hint}» هنوز مایل به ثبت سفارش هستید؟ "
                    "همین الان می‌تونیم با ارسال فوری رزرو کنیم."
                ),
            }
        )

    total_value = sum(int(lead["estimated_value_toman"]) for lead in recoverable_leads)
    actionable_value = sum(
        int(lead["estimated_value_toman"])
        for lead in recoverable_leads
        if lead["can_follow_up_now"]
    )
    return {
        "total_unconverted_inquiries": len(recoverable_leads),
        "within_24h_count": within_24h,
        "expired_window_count": expired,
        "total_potential_toman": total_value,
        "actionable_now_toman": actionable_value,
        "leads": recoverable_leads[:30],
    }


async def mine_voc_insights(
    session: AsyncSession,
    *,
    page_id: int | None = None,
) -> dict[str, Any]:
    """استخراج صدای مشتری (VoC): دسته‌بندی سؤالات متداول، دغدغه‌ی اصالت، ارسال و تقاضای ناموجود."""
    account_filter: set[str] | None = None
    if page_id is not None:
        pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
        if pg and pg.account_id:
            account_filter = {pg.account_id}

    msgs = (await session.execute(select(Message).where(Message.direction == "in"))).scalars().all()
    if account_filter is not None:
        conv_ids = {
            c.id
            for c in (
                await session.execute(
                    select(Conversation).where(Conversation.account_id.in_(account_filter))
                )
            )
            .scalars()
            .all()
        }
        msgs = [m for m in msgs if m.conversation_id in conv_ids]

    themes: Counter[str] = Counter()
    brands_asked: Counter[str] = Counter()
    products_asked: Counter[str] = Counter()

    for m in msgs:
        txt = m.text or ""
        if _INTENT_RE.search(txt):
            themes["price_and_stock"] += 1
        if _SHIPPING_RE.search(txt):
            themes["shipping_and_delivery"] += 1
        if _TRUST_RE.search(txt):
            themes["authenticity_and_warranty"] += 1
        if _OOS_RE.search(txt):
            themes["out_of_stock_demand"] += 1
        b = find_brand(txt)
        if b:
            brands_asked[b] += 1
        p = find_product_name(txt)
        if p:
            products_asked[p] += 1

    open_gaps = await list_knowledge_queue(session, page_id=page_id, status="open", limit=10)
    return {
        "messages_analyzed": len(msgs),
        "themes": dict(themes),
        "top_brands_demanded": [{"brand": k, "count": v} for k, v in brands_asked.most_common(5)],
        "top_products_demanded": [
            {"product": k, "count": v} for k, v in products_asked.most_common(5)
        ],
        "open_knowledge_gaps_count": len(open_gaps),
        "top_blocking_gap": open_gaps[0] if open_gaps else None,
    }


async def build_owner_briefing(session: AsyncSession, page_id: int) -> dict[str, Any]:
    """بریف صبحگاهی مدیرفروشگاه (بخش ۶.۱ سند نهایی): حداکثر ۳ تصمیم دکمه‌دار + ۱ سؤال + متریک‌های کلان."""
    pol = await get_or_create_seller_policy(session, page_id)
    trust = await compute_trust_passport(session, page_id)
    readiness = await compute_agent_readiness(session, page_id)
    recovery = await detect_sales_recovery(session, page_id=page_id)
    voc = await mine_voc_insights(session, page_id=page_id)
    cost = await evaluate_cost_governor(session, page_id=page_id)
    alerts = await collect_catalog_price_alerts(session, page_id=page_id, limit=5)
    gaps = await list_knowledge_queue(session, page_id=page_id, status="open", limit=3)

    pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
    act_stmt = select(ActionLog.id).where(ActionLog.status == "sent")
    if pg and pg.account_id:
        act_stmt = act_stmt.where(ActionLog.account_id == pg.account_id)
    auto_replies_sent = len((await session.execute(act_stmt)).all())
    owner_time_saved_hours = round((auto_replies_sent * 2.5) / 60.0, 2)

    decisions: list[dict[str, Any]] = []
    if recovery["within_24h_count"] > 0:
        decisions.append(
            {
                "id": "dec_sales_recovery",
                "title": f"پیگیری {recovery['within_24h_count']} مشتری قیمت‌گرفته در پنجره‌ی ۲۴ ساعته",
                "impact_toman": recovery["actionable_now_toman"],
                "action_label": "مشاهده و ارسال پیگیری",
                "action_endpoint": "/api/seller/recovery",
                "method": "GET",
            }
        )
    if readiness["stats"]["on_request_products"] > 0:
        n_onreq = readiness["stats"]["on_request_products"]
        decisions.append(
            {
                "id": "dec_fix_on_request",
                "title": f"تبدیل {n_onreq} محصول «قیمت دایرکت» به قیمت صریح در کاتالوگ",
                "impact": "ارتقای مستقیم Agent-Readiness و بستن فروش در UCP/MCP",
                "action_label": "تأیید در کاتالوگ",
                "action_endpoint": "/catalog",
                "method": "GET",
            }
        )
    if alerts and len(decisions) < 3:
        top_a = alerts[0]
        decisions.append(
            {
                "id": "dec_price_alert",
                "title": f"رصد تغییر قیمت روی پست {top_a['ig_id']}: {top_a['old_price_toman']:,} → {top_a['new_price_toman']:,} تومان",
                "impact": "همگام‌سازی فوری قیمت در ویترین و فید ترب",
                "action_label": "بررسی هشدار قیمت",
                "action_endpoint": "/api/catalog/price-alerts",
                "method": "GET",
            }
        )
    if len(decisions) < 3 and pol.autonomy_level in ("A0", "A1"):
        decisions.append(
            {
                "id": "dec_upgrade_autonomy",
                "title": "ارتقای نردبان خودمختاری از Shadow Mode به پاسخ خودکار منطقه سبز (A2)",
                "impact": "صرفه‌جویی فوری در زمان ادمین با نرخ قول غلط تضمین‌شده",
                "action_label": "ارتقا به A2",
                "action_endpoint": "/api/seller/policy",
                "method": "PUT",
                "action_payload": {"page_id": page_id, "autonomy_level": "A2"},
            }
        )

    top_question: dict[str, Any] | None = None
    if gaps:
        g = gaps[0]
        top_question = {
            "knowledge_request_id": g["id"],
            "question": f"{g['question_fa']} ({g['blocking_conversations']} مکالمه منتظر این جواب است)",
            "answer_endpoint": f"/api/seller/knowledge/{g['id']}/answer",
        }
    elif readiness["stats"]["total_products"] > readiness["stats"]["confirmed_products"]:
        pending_n = readiness["stats"]["total_products"] - readiness["stats"]["confirmed_products"]
        top_question = {
            "knowledge_request_id": None,
            "question": f"{pending_n} محصول استخراج‌شده هنوز تأیید نهایی ندارند؛ مایلید قیمت آن‌ها را تأیید کنید؟",
            "answer_endpoint": "/api/catalog?confirmed_only=false",
        }

    open_gaps_total = len(
        (
            await session.execute(
                select(KnowledgeRequest.id).where(
                    KnowledgeRequest.page_id == page_id, KnowledgeRequest.status == "open"
                )
            )
        ).all()
    )

    return {
        "page_id": page_id,
        "autonomy_level": pol.autonomy_level,
        "kill_switch": pol.kill_switch,
        "kpis": {
            "aico_count": trust["aico_count"],
            "revenue_recovered_toman": recovery["actionable_now_toman"],
            "owner_time_saved_hours": owner_time_saved_hours,
            "false_promise_rate": trust["false_promise_rate"],
            "agent_readiness_score": readiness["score"],
            "trust_score": trust["seller_score"],
            "cost_per_aico_toman": cost["cost_per_aico_toman"],
            "open_knowledge_gaps": open_gaps_total,
        },
        "decisions": decisions[:3],
        "question": top_question,
        "voc_summary": voc["themes"],
    }


def _norm_key(val: Any) -> str:
    return fold(str(val or "")).strip()


async def benchmark_seller_catalog(session: AsyncSession, page_id: int) -> dict[str, Any]:
    """رادار قیمت بازار و نشت درآمد فروشنده (M4 Pricing & Competitor Intelligence).

    بدون افشای هویت/دادهٔ خام رقیب: مقایسهٔ تجمیعیِ قیمتِ کاتالوگِ فروشنده در برابر
    حداقل، میانه و حداکثرِ بازار روی محصولاتِ هم‌برند/هم‌دسته در گراف حقیقت.
    """
    seller_items = await query_catalog(session, page_id=page_id, include_rejected=False, limit=500)
    all_market = await query_catalog(session, include_rejected=False, limit=2000)

    # ایندکس تجمیعی هم‌رده بازار از سایر فروشندگان (فقط مقایسهٔ هم‌محصول یا هم‌برند/دسته؛ هرگز مقایسهٔ نامرتبط مثل ماسک‌ورقه‌ای با سرم!)
    by_exact: dict[tuple[str, str, str], list[int]] = {}
    by_prod_cat: dict[tuple[str, str], list[int]] = {}
    by_brand_cat: dict[tuple[str, str], list[int]] = {}
    for m in all_market:
        if int(m["page_id"]) == page_id:
            continue
        pr = m.get("price_toman")
        if not pr or int(pr) <= 0:
            continue
        p_int = int(pr)
        br = _norm_key(canonical_brand(m.get("brand")) or m.get("brand"))
        cat = _norm_key(m.get("category"))
        pn = _norm_key(m.get("product_name"))
        if br and cat and pn:
            by_exact.setdefault((br, cat, pn), []).append(p_int)
        if cat and pn:
            by_prod_cat.setdefault((cat, pn), []).append(p_int)
        if br and cat:
            by_brand_cat.setdefault((br, cat), []).append(p_int)

    rows: list[dict[str, Any]] = []
    overpriced_n = 0
    underpriced_n = 0
    competitive_n = 0
    on_request_n = 0
    unpriced_n = 0
    stale_n = 0

    for it in seller_items:
        pr = int(it["price_toman"]) if it.get("price_toman") else None
        br = _norm_key(canonical_brand(it.get("brand")) or it.get("brand"))
        cat = _norm_key(it.get("category"))
        pn = _norm_key(it.get("product_name"))
        if it.get("stale"):
            stale_n += 1

        peers: list[int] = []
        scope = "none"
        if br and cat and pn and by_exact.get((br, cat, pn)):
            peers = by_exact[(br, cat, pn)]
            scope = "exact_product"
        elif cat and pn and by_prod_cat.get((cat, pn)):
            peers = by_prod_cat[(cat, pn)]
            scope = "product_category"
        elif br and cat and by_brand_cat.get((br, cat)):
            peers = by_brand_cat[(br, cat)]
            scope = "brand_category"

        med = round(statistics.median(peers)) if peers else None
        m_min = min(peers) if peers else None
        m_max = max(peers) if peers else None
        delta_pct: float | None = None
        if pr is None:
            if it.get("stock_state") == "on_request":
                position = "on_request"
                on_request_n += 1
                advice = (
                    f"«قیمت دایرکت» باعث ریزش مشتریان و ایجنت‌های خریدار می‌شود؛ "
                    f"میانهٔ بازار برای این رده {med:,} تومان است."
                    if med
                    else "ثبت قیمت صریح به‌جای «قیمت دایرکت» نرخ تبدیل و امتیاز ایجنتی را بالا می‌برد."
                )
            else:
                position = "no_price"
                unpriced_n += 1
                advice = (
                    f"این کالا قیمت ندارد؛ میانهٔ بازار {med:,} تومان است."
                    if med
                    else "برای انتشار در ویترین و فید ترب قیمت محصول را مشخص کنید."
                )
        elif med is None:
            position = "no_market_data"
            advice = "هنوز نمونهٔ مشابهی از سایر فروشگاه‌ها برای مقایسه ثبت نشده است."
        else:
            delta_pct = round(((pr - med) / med) * 100.0, 1)
            if delta_pct > 15.0:
                position = "overpriced"
                overpriced_n += 1
                advice = f"{delta_pct}٪ بالاتر از میانهٔ بازار ({med:,} تومان) — ریسک از دست رفتن خرید به نفع رقیب."
            elif delta_pct < -15.0:
                position = "underpriced"
                underpriced_n += 1
                advice = f"{abs(delta_pct)}٪ ارزان‌تر از میانهٔ بازار ({med:,} تومان) — فرصت افزایش حاشیه سود یا تخفیف محدود."
            else:
                position = "competitive"
                competitive_n += 1
                advice = f"قیمت رقابتی و هم‌راستا با میانهٔ بازار ({med:,} تومان)."

        rows.append(
            {
                "product_id": it["id"],
                "title_fa": it["title_fa"],
                "brand": it.get("brand"),
                "category": it.get("category"),
                "verified": it["verified"],
                "stale": it.get("stale", False),
                "seller_price_toman": pr,
                "market_min_toman": m_min,
                "market_median_toman": med,
                "market_max_toman": m_max,
                "peer_count": len(peers),
                "match_scope": scope,
                "delta_pct": delta_pct,
                "position": position,
                "advice": advice,
            }
        )

    missing_total = on_request_n + unpriced_n
    # برآورد محافظه‌کارانه از نشت ماهانه روی کالاهای بی‌قیمت/قیمت-دایرکت (~۰.۴ سفارش از دست‌رفته در روز × ۴۵۰هزار)
    est_monthly_leakage_toman = missing_total * 180_000
    rows.sort(
        key=lambda r: (
            0
            if r["position"] in ("overpriced", "on_request")
            else (1 if r["position"] == "no_price" else 2),
            -(abs(float(r["delta_pct"])) if r["delta_pct"] is not None else 0.0),
        )
    )
    return {
        "page_id": page_id,
        "total_products": len(seller_items),
        "summary": {
            "overpriced": overpriced_n,
            "underpriced": underpriced_n,
            "competitive": competitive_n,
            "on_request": on_request_n,
            "no_price": unpriced_n,
            "stale_offers": stale_n,
            "estimated_monthly_leakage_toman": est_monthly_leakage_toman,
        },
        "items": rows,
    }


async def dispatch_sales_recovery(
    session: AsyncSession,
    page_id: int,
    *,
    dry_run: bool = True,
    limit: int = 10,
) -> dict[str, Any]:
    """اجرای امن پیگیری مشتریان قیمت‌گرفته در پنجره ۲۴ ساعته با Verifier، نردبان A0-A4 و Audit."""
    pol = await get_or_create_seller_policy(session, page_id)
    pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
    rec = await detect_sales_recovery(session, page_id=page_id)
    leads = [lead for lead in rec["leads"] if lead["can_follow_up_now"]][: max(1, min(limit, 50))]

    allowed_window, win_reason = can_send(WindowState.OPEN_24H)
    results: list[dict[str, Any]] = []
    sent_n = 0
    drafted_n = 0
    blocked_n = 0

    provider = None
    if not dry_run and not pol.kill_switch and pol.autonomy_level in ("A2", "A3", "A4"):
        from peyja.provider.boxapi_official import BoxApiOfficialProvider

        provider = BoxApiOfficialProvider()

    try:
        for lead in leads:
            msg = str(lead["suggested_follow_up"])
            matched = await query_catalog(
                session, page_id=page_id, q=str(lead["product_hint"]), limit=3
            )
            dec = verify_outgoing_reply(
                msg,
                matched_items=matched,
                autonomy_level=pol.autonomy_level,
                kill_switch=pol.kill_switch,
            )
            audit = await record_agent_audit(
                session,
                page_id=page_id,
                agent_name="SalesRecoveryAgent",
                tool_name="sales_recovery_follow_up",
                permission_tier="P2",
                effect="external_dm",
                verifier_verdict=dec.verdict,
                verifier_reason=dec.reason,
                payload={
                    "conversation_id": lead["conversation_id"],
                    "buyer_id": lead["buyer_id"],
                    "dry_run": dry_run,
                    "message": msg,
                },
            )
            acc_id = str(lead.get("account_id") or (pg.account_id if pg else "") or "")
            buyer_id = str(lead["buyer_id"])

            if not allowed_window or not dec.allow_send:
                status = "drafted" if pol.autonomy_level == "A1" else "blocked"
                if status == "drafted":
                    drafted_n += 1
                else:
                    blocked_n += 1
                results.append(
                    {
                        "conversation_id": lead["conversation_id"],
                        "buyer_id": buyer_id,
                        "status": status,
                        "reason": dec.reason if not dec.allow_send else win_reason,
                        "message": msg,
                        "replay_ref": audit.replay_ref,
                    }
                )
                continue

            if dry_run:
                drafted_n += 1
                results.append(
                    {
                        "conversation_id": lead["conversation_id"],
                        "buyer_id": buyer_id,
                        "status": "preview",
                        "reason": "پیش‌نمایش تأییدشده توسط Verifier (برای ارسال واقعی dry_run=false بزنید)",
                        "message": msg,
                        "replay_ref": audit.replay_ref,
                    }
                )
                continue

            send_status = "sent"
            send_err: str | None = None
            if provider is not None and acc_id:
                try:
                    await provider.send_message(acc_id, buyer_id, msg)
                    sent_n += 1
                except Exception as exc:
                    send_status = "failed"
                    send_err = str(exc)[:300]
                    blocked_n += 1
            else:
                send_status = "failed"
                send_err = "account_id متصل به BoxAPI یافت نشد"
                blocked_n += 1

            session.add(
                ActionLog(
                    event_id=audit.replay_ref,
                    rule_id="sales_recovery_24h",
                    channel="dm",
                    account_id=acc_id or None,
                    target_user_id=buyer_id,
                    message_preview=msg[:240],
                    status=send_status,
                    error=send_err,
                )
            )
            results.append(
                {
                    "conversation_id": lead["conversation_id"],
                    "buyer_id": buyer_id,
                    "status": send_status,
                    "error": send_err,
                    "message": msg,
                    "replay_ref": audit.replay_ref,
                }
            )
    finally:
        if provider is not None:
            await provider.aclose()

    return {
        "page_id": page_id,
        "dry_run": dry_run,
        "autonomy_level": pol.autonomy_level,
        "kill_switch": pol.kill_switch,
        "eligible_within_24h": len(leads),
        "sent_count": sent_n,
        "drafted_count": drafted_n,
        "blocked_count": blocked_n,
        "actionable_now_toman": rec["actionable_now_toman"],
        "items": results,
    }


async def suggest_smart_campaigns(
    session: AsyncSession,
    page_id: int,
) -> dict[str, Any]:
    """طراحی هوشمند کمپین تخفیف، حراج کالاهای بالاتر از بازار و پکیج (Bundle) با سقف سیاست فروشنده."""
    pol = await get_or_create_seller_policy(session, page_id)
    max_disc = min(50, max(5, int(pol.max_discount_pct or 15)))
    bench = await benchmark_seller_catalog(session, page_id)
    rows = await query_catalog(session, page_id=page_id, limit=40)
    by_id = {int(r["id"]): r for r in rows}

    campaigns: list[dict[str, Any]] = []
    # ۱) کمپین تنظیم قیمت برای کالاهای بالاتر از میانهٔ بازار یا منقضی‌شده (محدود به max_discount_pct)
    for b in bench["items"]:
        pid = int(b["product_id"])
        row = by_id.get(pid)
        if not row:
            continue
        sp = b.get("seller_price_toman")
        med = b.get("market_median_toman")
        pos = b.get("position")
        if sp and (pos == "overpriced" or row.get("stale")):
            raw_pct = (
                round(((sp - med) / sp) * 100) if (med and med < sp) else max(5, max_disc // 2)
            )
            disc_pct = max(5, min(max_disc, raw_pct))
            promo_price = round((sp * (100 - disc_pct)) / 100 / 1000) * 1000
            campaigns.append(
                {
                    "type": "price_alignment_flash",
                    "product_ids": [pid],
                    "title": f"آفر هوشمند ۴۸ساعته «{row['title_fa']}» ({disc_pct}٪ تخفیف)",
                    "original_price_toman": int(sp),
                    "campaign_price_toman": promo_price,
                    "discount_pct": disc_pct,
                    "market_median_toman": int(med) if med else None,
                    "reason": (
                        f"قیمت فعلی بالاتر از میانه بازار ({int(med):,} تومان)"
                        if pos == "overpriced" and med
                        else "تازه‌سازی پیشنهاد قدیمی و افزایش نرخ تبدیل دایرکت"
                    ),
                    "story_copy_fa": (
                        f"🔥 فقط تا ۴۸ ساعت | {row['title_fa']} با {disc_pct}٪ تخفیف ویژه: "
                        f"{promo_price:,} تومان (به‌جای {int(sp):,} تومان) · ارسال فوری با ضمانت اصالت ✨"
                    ),
                }
            )

    # ۲) کمپین باندل جفتی (مثلاً روتین پوستی یا میکاپ مکمل) برای افزایش سبد خرید (AOV)
    priced_rows = [
        r for r in rows if r.get("verified") and r.get("price_toman") and not r.get("stale")
    ]
    any_priced = priced_rows or [r for r in rows if r.get("price_toman")]
    if len(any_priced) >= 2:
        a, b_sku = any_priced[0], any_priced[1]
        sum_p = int(a["price_toman"]) + int(b_sku["price_toman"])
        bundle_pct = min(max_disc, 10)
        bundle_p = round((sum_p * (100 - bundle_pct)) / 100 / 1000) * 1000
        campaigns.append(
            {
                "type": "smart_bundle",
                "product_ids": [int(a["id"]), int(b_sku["id"])],
                "title": f"پکیج دوتایی «{a['title_fa']} + {b_sku['title_fa']}» ({bundle_pct}٪ تخفیف باندل)",
                "original_price_toman": sum_p,
                "campaign_price_toman": bundle_p,
                "discount_pct": bundle_pct,
                "market_median_toman": None,
                "reason": "افزایش میانگین ارزش سبد خرید (AOV) بدون عبور از سقف تخفیف مجاز فروشگاه",
                "story_copy_fa": (
                    f"💎 پکیج پیشنهادی فروشگاه: {a['title_fa']} + {b_sku['title_fa']} "
                    f"با {bundle_pct}٪ تخفیف فقط {bundle_p:,} تومان! دایرکت عدد «۱» رو بفرست 🌸"
                ),
            }
        )
    if not campaigns and any_priced:
        top = any_priced[0]
        sp = int(top["price_toman"])
        promo_p = round((sp * (100 - max_disc)) / 100 / 1000) * 1000
        campaigns.append(
            {
                "type": "first_order_flash",
                "product_ids": [int(top["id"])],
                "title": f"کمپین استوری و اولین خرید «{top['title_fa']}» ({max_disc}٪ تخفیف)",
                "original_price_toman": sp,
                "campaign_price_toman": promo_p,
                "discount_pct": max_disc,
                "market_median_toman": None,
                "reason": "جذب خرید اول و افزایش تبدیل از استوری اینستاگرام در سقف مجاز تخفیف",
                "story_copy_fa": (
                    f"✨ پیشنهاد ویژه استوری | {top['title_fa']} فقط {promo_p:,} تومان "
                    f"(تخفیف {max_disc}٪ برای سفارش امروز در دایرکت) 🌸"
                ),
            }
        )

    return {
        "page_id": page_id,
        "max_discount_pct": max_disc,
        "campaigns_count": len(campaigns),
        "campaigns": campaigns[:6],
    }


async def optimize_seller_captions(
    session: AsyncSession,
    page_id: int,
    *,
    ai: Any | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """تولید کپشن استاندارد Agent-Native برای محصولات «قیمت دایرکت» یا نیاز به بهینه‌سازی."""
    bench = await benchmark_seller_catalog(session, page_id)
    bench_map = {int(x["product_id"]): x for x in bench["items"]}
    rows = await query_catalog(session, page_id=page_id, limit=50)
    targets = [
        r
        for r in rows
        if r.get("stock_state") == "on_request" or not r.get("price_toman") or not r.get("verified")
    ][:limit]
    if not targets and rows:
        targets = rows[:limit]

    rewrites: list[dict[str, Any]] = []
    for r in targets:
        pid = int(r["id"])
        b_info = bench_map.get(pid, {})
        suggested_price = r.get("price_toman") or b_info.get("market_median_toman")
        price_line = (
            f"💰 قیمت قطعی: {int(suggested_price):,} تومان"
            + (
                " (پیشنهاد بر اساس میانه بازار هم‌رده)"
                if not r.get("price_toman") and suggested_price
                else ""
            )
            if suggested_price
            else "💰 قیمت: [لطفاً مبلغ دقیق به تومان را جایگزین کنید]"
        )
        brand_part = f"برند: {r['brand']} | " if r.get("brand") else ""
        cat_part = str(r.get("category") or "beauty")
        oh_val = r.get("on_hand")
        stock_txt = (
            "موجود و آماده ارسال فوری" if (oh_val is None or int(oh_val) > 0) else "تأمین سفارشی"
        )
        caption_fa = (
            f"✨ {r['title_fa']}\n"
            f"{brand_part}دسته: {cat_part} | وضعیت: {stock_txt}\n"
            f"{price_line}\n"
            "✅ ضمانت اصالت و پاسخ آنی در دایرکت برای ثبت سفارش!\n"
            f"#اصل #ارسال_فوری #{cat_part}"
        )
        used_ai = False
        if ai is not None and suggested_price:
            allowed_p = int(suggested_price)
            prompt = (
                "این متن را به یک کپشن کوتاه، جذاب و شفاف اینستاگرام فارسی (حداکثر ۴ خط) بازنویسی کن.\n"
                f"قانون مطلق: اگر عدد قیمت می‌نویسی فقط عدد {allowed_p:,} تومان مجاز است.\n"
                f"داده محصول:\n{caption_fa}"
            )
            try:
                cand = (
                    await ai.chat([{"role": "user", "content": prompt}], temperature=0.3)
                ).strip()
                dec = verify_outgoing_reply(
                    cand,
                    matched_items=[],
                    rule_id="caption_optimize",
                    autonomy_level="A4",
                    kill_switch=False,
                    allowed_extra_prices={allowed_p},
                )
                if cand and dec.allow_send:
                    caption_fa = cand
                    used_ai = True
            except Exception:
                used_ai = False

        rewrites.append(
            {
                "product_id": pid,
                "title_fa": r["title_fa"],
                "current_price_toman": r.get("price_toman"),
                "suggested_price_toman": int(suggested_price) if suggested_price else None,
                "optimized_caption_fa": caption_fa,
                "used_ai": used_ai,
            }
        )

    return {
        "page_id": page_id,
        "targets_found": len(rewrites),
        "items": rewrites,
    }
