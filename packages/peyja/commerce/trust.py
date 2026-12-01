"""پاسپورت اعتماد قابل‌حمل (L6→L2) و امتیاز آمادگی ایجنتی (Agent-Readiness Score ۱۰۰ امتیازی)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import is_offer_stale
from peyja.models import AgentActionAudit, Offer, Order, Page, Product, SellerPolicy, Variant


async def compute_trust_passport(session: AsyncSession, page_id: int) -> dict[str, Any]:
    """امتیاز اعتبار قابل‌حمل فروشنده بر اساس داده‌ی واقعی نتیجه (وعده در برابر واقعیت)."""
    page = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()
    orders = (await session.execute(select(Order).where(Order.page_id == page_id))).scalars().all()

    completed_statuses = {"paid", "packed", "shipped", "delivered"}
    aico_orders = [o for o in orders if o.agent_initiated and o.status in completed_statuses]
    delivered = sum(1 for o in orders if o.status == "delivered")
    returned = sum(1 for o in orders if o.status == "returned")
    disputed = sum(1 for o in orders if o.status == "disputed")
    fulfilled_base = delivered + returned + disputed

    on_time_rate = round(delivered / fulfilled_base, 4) if fulfilled_base else 1.0
    dispute_rate = round(disputed / max(len(orders), 1), 4) if orders else 0.0
    return_rate = round(returned / max(fulfilled_base, 1), 4) if fulfilled_base else 0.0

    # نرخ حقیقت کاتالوگ
    prods = (
        (await session.execute(select(Product).where(Product.page_id == page_id))).scalars().all()
    )
    active_prods = [p for p in prods if p.status != "rejected"]
    confirmed_cnt = sum(1 for p in active_prods if p.status == "confirmed")
    catalog_truth_rate = round(confirmed_cnt / len(active_prods), 4) if active_prods else 0.0

    # نرخ قول غلط از ممیزی Agent
    audits = (
        (await session.execute(select(AgentActionAudit).where(AgentActionAudit.page_id == page_id)))
        .scalars()
        .all()
    )
    false_cnt = sum(1 for a in audits if a.verifier_verdict == "fail")
    false_promise_rate = round(false_cnt / len(audits), 4) if audits else 0.0

    # ترکیب امتیاز ۰ تا ۱۰۰ (پاداش تحویل و حقیقت کاتالوگ؛ جریمه‌ی اختلاف، مرجوعی و قول غلط)
    score = 50.0
    score += 25.0 * catalog_truth_rate
    score += 15.0 * on_time_rate
    if pol and pol.escrow_enabled:
        score += 10.0
    score -= min(30.0, dispute_rate * 200.0)
    score -= min(15.0, return_rate * 50.0)
    score -= min(25.0, false_promise_rate * 500.0)
    seller_score = max(0, min(100, round(score)))

    badge = "gold" if seller_score >= 85 else ("silver" if seller_score >= 65 else "starter")
    return {
        "page_id": page_id,
        "username": page.username if page else None,
        "seller_score": seller_score,
        "badge": badge,
        "aico_count": len(aico_orders),
        "total_orders": len(orders),
        "delivered_count": delivered,
        "returned_count": returned,
        "disputed_count": disputed,
        "on_time_rate": on_time_rate,
        "dispute_rate": dispute_rate,
        "return_rate": return_rate,
        "catalog_truth_rate": catalog_truth_rate,
        "false_promise_rate": false_promise_rate,
        "escrow_available": bool(pol.escrow_enabled) if pol else False,
    }


async def compute_agent_readiness(session: AsyncSession, page_id: int) -> dict[str, Any]:
    """امتیاز آمادگی برای تجارت ایجنتی (Agent-Readiness Score ۱۰۰ امتیازی — بخش ۹.۴ سند نهایی):

    - پوشش کاتالوگ ساختاریافته (۲۵)
    - صراحت قیمت (۲۰ — جریمه‌ی «قیمت دایرکت»)
    - اعتبار موجودی و غیرمبهم بودن (۱۵)
    - سیاست‌های ماشین‌خوان (۱۵)
    - توانایی اقدام تا پرداخت (۱۵)
    - تازگی TTL (۱۰)
    """
    prods = (
        (
            await session.execute(
                select(Product).where(Product.page_id == page_id, Product.status != "rejected")
            )
        )
        .scalars()
        .all()
    )
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()

    total_p = len(prods)
    confirmed_p = sum(1 for p in prods if p.status == "confirmed")

    priced_cnt = 0
    on_req_cnt = 0
    known_stock_cnt = 0
    fresh_cnt = 0
    offers_cnt = 0

    for prod in prods:
        vars_ = (
            (await session.execute(select(Variant).where(Variant.product_id == prod.id)))
            .scalars()
            .all()
        )
        prod_offers: list[Offer] = []
        for v in vars_:
            offs = (
                (
                    await session.execute(
                        select(Offer).where(Offer.variant_id == v.id).order_by(Offer.id.desc())
                    )
                )
                .scalars()
                .all()
            )
            if offs:
                prod_offers.append(offs[0])
        if not prod_offers:
            continue
        offers_cnt += 1
        top_off = prod_offers[0]
        if top_off.price_minor and top_off.price_minor > 0:
            priced_cnt += 1
        elif top_off.stock_state == "on_request":
            on_req_cnt += 1
        if top_off.stock_state in ("in_stock", "out_of_stock"):
            known_stock_cnt += 1
        if not is_offer_stale(top_off):
            fresh_cnt += 1

    cov_pts = round(25.0 * (confirmed_p / total_p), 1) if total_p else 0.0
    price_pts = round(20.0 * (priced_cnt / total_p), 1) if total_p else 0.0
    inv_pts = round(15.0 * (known_stock_cnt / max(offers_cnt, 1)), 1) if offers_cnt else 0.0
    policy_pts = 15.0 if (pol is not None and pol.return_window_days is not None) else 5.0
    action_pts = (
        15.0
        if (
            pol is not None
            and not pol.kill_switch
            and pol.autonomy_level in ("A2", "A3", "A4")
            and priced_cnt > 0
            and confirmed_p > 0
        )
        else (8.0 if priced_cnt > 0 and confirmed_p > 0 else 0.0)
    )
    fresh_pts = round(10.0 * (fresh_cnt / max(offers_cnt, 1)), 1) if offers_cnt else 0.0
    total_score = round(cov_pts + price_pts + inv_pts + policy_pts + action_pts + fresh_pts)

    tips: list[str] = []
    if on_req_cnt > 0:
        tips.append(
            f"{on_req_cnt} محصول هنوز «قیمت دایرکت» است؛ با ثبت قیمت، امتیازت تا ۲۰ نمره بالا می‌رود."
        )
    if total_p > confirmed_p:
        tips.append(f"{total_p - confirmed_p} محصول در صف تأیید است؛ با تأیید سریع دیده می‌شوند.")
    if offers_cnt > fresh_cnt:
        tips.append(f"{offers_cnt - fresh_cnt} قیمت نیاز به تازه‌سازی TTL دارد.")
    if pol is None:
        tips.append("سیاست ارسال و مرجوعی را در پنل ثبت کن تا ۱۵ امتیاز کامل سیاست را بگیری.")

    return {
        "page_id": page_id,
        "score": total_score,
        "grade": "A" if total_score >= 85 else ("B" if total_score >= 65 else "C"),
        "breakdown": {
            "catalog_coverage_25": cov_pts,
            "price_explicitness_20": price_pts,
            "inventory_validity_15": inv_pts,
            "machine_policies_15": policy_pts,
            "actionability_15": action_pts,
            "freshness_10": fresh_pts,
        },
        "stats": {
            "total_products": total_p,
            "confirmed_products": confirmed_p,
            "priced_products": priced_cnt,
            "on_request_products": on_req_cnt,
            "fresh_offers": fresh_cnt,
            "stale_offers": max(0, offers_cnt - fresh_cnt),
        },
        "recommendations": tips,
    }


async def compute_readiness_plan(session: AsyncSession, page_id: int) -> dict[str, Any]:
    """شبیه‌ساز ارتقای Agent-Readiness Score (محاسبه دقیقِ افزایش امتیاز برای هر اقدام فروشنده)."""
    cur = await compute_agent_readiness(session, page_id)
    pol = (
        await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
    ).scalar_one_or_none()
    stats = cur["stats"]
    real_total = int(stats["total_products"])
    confirmed_p = int(stats["confirmed_products"])
    priced_cnt = int(stats["priced_products"])
    on_req_cnt = int(stats["on_request_products"])
    stale_cnt = int(stats.get("stale_offers", 0))

    actions: list[dict[str, Any]] = []
    if real_total == 0:
        actions.append(
            {
                "id": "ingest_first_catalog",
                "title": "افزودن یا همگام‌سازی اولین محصولات کاتالوگ (۰ محصول ثبت‌شده)",
                "gain_points": 45.0,
                "effort": "۱ کلیک در تب کاتالوگ یا ورود اعلامی",
                "endpoint": "/api/seller/catalog/sync-pending",
            }
        )
    else:
        if real_total > confirmed_p:
            pending_n = real_total - confirmed_p
            gain = round(25.0 - cur["breakdown"]["catalog_coverage_25"], 1)
            actions.append(
                {
                    "id": "confirm_pending_catalog",
                    "title": f"تأیید سریع {pending_n} محصولِ استخراج‌شده در صف ۱۰ثانیه‌ای",
                    "gain_points": gain,
                    "effort": "۱ تا ۲ دقیقه",
                    "endpoint": "/api/seller/catalog/bulk-verify",
                }
            )
        if real_total > priced_cnt:
            missing_p = real_total - priced_cnt
            gain = round(20.0 - cur["breakdown"]["price_explicitness_20"], 1)
            actions.append(
                {
                    "id": "price_on_request_items",
                    "title": (
                        f"تبدیل {on_req_cnt} محصول «قیمت دایرکت» و {max(0, missing_p - on_req_cnt)} کالای بی‌قیمت به قیمت قطعی"
                    ),
                    "gain_points": gain,
                    "effort": "افزایش مستقیم فروش ایجنتی",
                    "endpoint": "/api/seller/price-benchmark",
                }
            )
        if stale_cnt > 0:
            gain = round(10.0 - cur["breakdown"]["freshness_10"], 1)
            actions.append(
                {
                    "id": "refresh_stale_ttl",
                    "title": f"تازه‌سازی TTL برای {stale_cnt} پیشنهاد منقضی‌شده",
                    "gain_points": gain,
                    "effort": "۱ کلیک در تب کاتالوگ",
                    "endpoint": "/api/seller/catalog/bulk-verify",
                }
            )
    if pol is None or pol.autonomy_level in ("A0", "A1") or pol.kill_switch:
        gain = round(15.0 - cur["breakdown"]["actionability_15"], 1)
        actions.append(
            {
                "id": "enable_a2_autonomy",
                "title": "تنظیم سیاست ارسال/مرجوعی و فعال‌سازی سطح A2 (پاسخ و رزرو خودکار منطقه سبز)",
                "gain_points": max(gain, round(15.0 - cur["breakdown"]["machine_policies_15"], 1)),
                "effort": "۳۰ ثانیه در تب سیاست‌ها",
                "endpoint": "/api/seller/policy",
            }
        )

    actions.sort(key=lambda a: float(a["gain_points"]), reverse=True)
    projected = min(100, round(cur["score"] + sum(float(a["gain_points"]) for a in actions)))
    return {
        "page_id": page_id,
        "current_score": cur["score"],
        "current_grade": cur["grade"],
        "projected_score": projected,
        "projected_grade": "A" if projected >= 85 else ("B" if projected >= 65 else "C"),
        "breakdown": cur["breakdown"],
        "stats": stats,
        "upgrade_actions": actions,
    }
