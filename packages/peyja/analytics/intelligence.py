"""هوش تجاری، کشف صدای مشتری (VoC)، بازیابی فروش ازدست‌رفته و بریف صبحگاهی فروشنده (M3/M4)."""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import collect_catalog_price_alerts, query_catalog
from peyja.commerce.trust import compute_agent_readiness, compute_trust_passport
from peyja.extract.catalog import find_brand, find_product_name
from peyja.loop.windows import WindowState, window_state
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
