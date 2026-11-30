"""دستیار مکالمه‌ای مدیرفروشگاه (M4 Conversational BI + M6 Business Autopilot).

قانون طلایی (بخش ۴.۲ و ۹.۳ سند نهایی FINAL-PROPOSAL):
  «اعداد از کد، زبان از مدل»
  - تمامی اعداد (قیمت، تعداد سفارش، AICO، نشت درآمد، سود خالص، امتیاز آمادگی)
    مستقیماً از پایگاه‌داده و محاسبات قطعی پایتون استخراج می‌شوند.
  - پیام کاربر از فیلتر ضدتزریق (`sanitize_untrusted_text`) و حفاظت PII (`redact_pii`)
    عبور می‌کند و اقدامات تغییردهنده (P2/P3) فقط به صورت پیشنهاد امن یا با تأیید صریح
    اجرا می‌شوند.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from peyja.analytics.intelligence import (
    benchmark_seller_catalog,
    build_owner_briefing,
    detect_sales_recovery,
    mine_voc_insights,
)
from peyja.commerce.payments import compute_seller_finance_pnl
from peyja.commerce.trust import compute_readiness_plan
from peyja.extract.pipeline import ExtractionPipeline
from peyja.ingest.declared import ingest_seller_declared
from peyja.runtime.knowledge import get_or_create_seller_policy
from peyja.runtime.verifier import (
    record_agent_audit,
    redact_pii,
    sanitize_untrusted_text,
)

_NUM_TOKEN_RE = re.compile(r"[0-9۰-۹][0-9۰-۹,،_٬]{3,}")
_FA_TO_EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _detect_copilot_topic(text: str) -> str:
    t = (text or "").strip()
    if any(w in t for w in ("ثبت کن", "اضافه کن", "محصول جدید", "افزودن کالا", "وارد کن")):
        return "add_product"
    if any(w in t for w in ("رقیب", "بازار", "گرون", "ارزون", "مقایسه قیمت", "قیمت دایرکت")):
        return "pricing"
    if any(w in t for w in ("از دست رفته", "پیگیری", "دایرکت", "ریزش", "بازیابی", "منتظر")):
        return "recovery"
    if any(w in t for w in ("سود", "مالی", "درآمد", "کارمزد", "تسویه", "امانی", "فروش")):
        return "finance"
    if any(w in t for w in ("آمادگی", "امتیاز", "پاسپورت", "اعتماد", "بهبود", "ارتقا")):
        return "readiness"
    if any(w in t for w in ("مشتری", "سوال", "شکایت", "ناموجود", "صدای مشتری", "voc")):
        return "voc"
    return "briefing"


def _extract_large_ints(text: str) -> set[int]:
    norm = (text or "").translate(_FA_TO_EN)
    out: set[int] = set()
    for m in _NUM_TOKEN_RE.finditer(norm):
        digits = re.sub(r"[^\d]", "", m.group(0))
        if digits and int(digits) >= 1_000:
            out.add(int(digits))
    return out


def _facts_numbers_pool(facts: Any) -> set[int]:
    pool: set[int] = set()
    if isinstance(facts, bool):
        return pool
    if isinstance(facts, (int, float)):
        if int(facts) >= 1_000:
            pool.add(int(facts))
    elif isinstance(facts, dict):
        for v in facts.values():
            pool.update(_facts_numbers_pool(v))
    elif isinstance(facts, (list, tuple)):
        for v in facts:
            pool.update(_facts_numbers_pool(v))
    return pool


def _verify_copilot_grounding(reply_text: str, facts: dict[str, Any]) -> bool:
    """تضمین صفر بودن توهم عددی: هر عدد ≥۱٬۰۰۰ در خروجی مدل باید دقیقاً در داده‌های واقعی باشد."""
    claimed = _extract_large_ints(reply_text)
    if not claimed:
        return True
    allowed = _facts_numbers_pool(facts)
    return claimed.issubset(allowed)


async def run_seller_copilot(
    session: AsyncSession,
    page_id: int,
    *,
    message: str,
    execute_safe: bool = False,
    ai: Any | None = None,
) -> dict[str, Any]:
    """اجرای دستیار هوشمند مدیرفروشگاه روی داده‌های واقعی و زندهٔ کسب‌وکار."""
    clean_msg, inj_detected = sanitize_untrusted_text(message)
    topic = _detect_copilot_topic(clean_msg)
    pol = await get_or_create_seller_policy(session, page_id)

    facts: dict[str, Any] = {
        "page_id": page_id,
        "topic": topic,
        "autonomy_level": pol.autonomy_level,
    }
    actions: list[dict[str, Any]] = []
    answer_lines: list[str] = []

    if topic == "add_product":
        parsed = ExtractionPipeline.extract_multi_fa(clean_msg)
        facts["parsed_items"] = parsed
        if execute_safe and parsed:
            ing = await ingest_seller_declared(
                session,
                page_id,
                items_text=clean_msg,
                auto_confirm=False,
                reviewer="copilot_declared",
            )
            facts["ingest_result"] = ing
            answer_lines.append(
                f"{ing['created']} محصول جدید و {ing['merged']} به‌روزرسانی در کاتالوگ (صف تأیید ۱۰ثانیه‌ای) ثبت شد."
            )
            actions.append(
                {
                    "label": "مشاهده و تأیید نهایی در کاتالوگ",
                    "endpoint": "/catalog",
                    "method": "GET",
                }
            )
        else:
            preview_names = [
                f"«{p.get('product_name') or p.get('span')}»"
                + (f" ({int(p['price_toman']):,} تومان)" if p.get("price_toman") else "")
                for p in parsed[:3]
            ]
            answer_lines.append(
                "پیش‌نویس استخراج‌شده برای افزودن به کاتالوگ: "
                + ("، ".join(preview_names) if preview_names else "کالای مشخصی تشخیص داده نشد")
                + "."
            )
            if parsed:
                actions.append(
                    {
                        "label": "ثبت قطعی در کاتالوگ (Path B)",
                        "endpoint": "/api/seller/ingest-declared",
                        "method": "POST",
                        "payload": {"page_id": page_id, "items_text": clean_msg},
                    }
                )
    elif topic == "pricing":
        bench = await benchmark_seller_catalog(session, page_id)
        sm = bench["summary"]
        facts["pricing_benchmark"] = sm
        facts["top_alerts"] = bench["items"][:5]
        answer_lines.append(
            f"تحلیل رادار قیمت روی {bench['total_products']} محصول: "
            f"{sm['competitive']} کالا هم‌راستای بازار، "
            f"{sm['overpriced']} کالا گران‌تر از میانه، "
            f"{sm['underpriced']} کالا ارزان‌تر از بازار، و "
            f"{sm['on_request'] + sm['no_price']} کالا بدون قیمت صریح است "
            f"(نشت ماهانهٔ برآوردی: {sm['estimated_monthly_leakage_toman']:,} تومان)."
        )
        for row in bench["items"][:3]:
            answer_lines.append(f"• {row['title_fa']}: {row['advice']}")
        actions.append(
            {
                "label": "اصلاح قیمت‌های «قیمت دایرکت» و گران",
                "endpoint": "/api/seller/price-benchmark",
                "method": "GET",
            }
        )
    elif topic == "recovery":
        rec = await detect_sales_recovery(session, page_id=page_id)
        facts["recovery"] = {k: v for k, v in rec.items() if k != "leads"}
        facts["top_leads"] = rec["leads"][:5]
        answer_lines.append(
            f"در کل {rec['total_unconverted_inquiries']} مشتری قیمت گرفته‌اند ولی سفارش نداده‌اند؛ "
            f"از این تعداد {rec['within_24h_count']} نفر هنوز در پنجرهٔ ۲۴ساعته متا هستند "
            f"(ارزش قابل بازیابی همین الان: {rec['actionable_now_toman']:,} تومان)."
        )
        if rec["within_24h_count"] > 0:
            actions.append(
                {
                    "label": "پیش‌نمایش پیام پیگیری ۲۴ساعته",
                    "endpoint": "/api/seller/recovery/dispatch",
                    "method": "POST",
                    "payload": {"page_id": page_id, "dry_run": True},
                }
            )
    elif topic == "finance":
        pnl = await compute_seller_finance_pnl(session, page_id)
        facts["finance"] = pnl
        answer_lines.append(
            f"گزارش مالی M7 ({pnl['orders_settled_count']} سفارش تسویه‌شده): "
            f"فروش ناخالص {pnl['gross_gmv_toman']:,} تومان | "
            f"فروش ایجنتی (AICO GMV) {pnl['aico_gmv_toman']:,} تومان | "
            f"در امانت {pnl['escrow_held_toman']:,} تومان | "
            f"مانده قابل تسویه خالص {pnl['net_available_payout_toman']:,} تومان."
        )
        actions.append(
            {
                "label": "مشاهده جزئیات دفترکل مالی",
                "endpoint": "/api/seller/finance",
                "method": "GET",
            }
        )
    elif topic == "readiness":
        plan = await compute_readiness_plan(session, page_id)
        facts["readiness_plan"] = plan
        answer_lines.append(
            f"امتیاز آمادگی ایجنتی فعلی شما {plan['current_score']} از ۱۰۰ (درجه {plan['current_grade']}) است؛ "
            f"با انجام گام‌های زیر تا {plan['projected_score']} از ۱۰۰ (درجه {plan['projected_grade']}) بالا می‌رود:"
        )
        for act in plan["upgrade_actions"][:3]:
            answer_lines.append(f"• +{act['gain_points']} امتیاز — {act['title']}")
    elif topic == "voc":
        voc = await mine_voc_insights(session, page_id=page_id)
        facts["voc"] = voc
        themes_txt = (
            ", ".join(f"{k}: {v}" for k, v in voc["themes"].items()) or "هنوز پیامی ثبت نشده"
        )
        answer_lines.append(
            f"تحلیل {voc['messages_analyzed']} پیام ورودی (صدای مشتری): {themes_txt}. "
            f"تعداد شکاف دانش باز: {voc['open_knowledge_gaps_count']}."
        )
    else:
        br = await build_owner_briefing(session, page_id)
        k = br["kpis"]
        facts["briefing"] = br
        answer_lines.append(
            f"وضعیت لحظه‌ای فروشگاه (سطح {br['autonomy_level']}): "
            f"سفارش ایجنتی (AICO)={k['aico_count']} · "
            f"آمادگی ایجنتی={k['agent_readiness_score']}/100 · "
            f"پاسپورت اعتماد={k['trust_score']}/100 · "
            f"قابل بازیابی ۲۴ساعته={k['revenue_recovered_toman']:,} تومان · "
            f"نرخ قول غلط={round(k['false_promise_rate'] * 100, 2)}٪."
        )
        for dec in br.get("decisions", [])[:3]:
            answer_lines.append(f"• تصمیم پیشنهادی: {dec['title']}")
            actions.append(
                {
                    "label": dec["action_label"],
                    "endpoint": dec["action_endpoint"],
                    "method": dec.get("method", "GET"),
                    "payload": dec.get("action_payload"),
                }
            )

    deterministic_reply = "\n".join(answer_lines)
    final_reply = deterministic_reply
    used_llm = False

    if ai is not None and not inj_detected:
        safe_q, _ = redact_pii(clean_msg)
        prompt = (
            "تو دستیار تخصصی مدیرفروشگاه در پلتفرم پیجا هستی.\n"
            "قانون مطلق: فقط و فقط از اعداد داخل JSON حقایق زیر استفاده کن و هیچ عدد یا قیمت جدیدی از خودت نساز.\n"
            "پاسخ کوتاه، اجرایی و فارسی بنویس (حداکثر ۵ خط).\n\n"
            f"حقایق قطعی:\n{json.dumps(facts, ensure_ascii=False)}\n\n"
            f"پرسش مدیر:\n{safe_q}"
        )
        try:
            llm_out = await ai.chat([{"role": "user", "content": prompt}], temperature=0)
            llm_clean = (llm_out or "").strip()
            if llm_clean and _verify_copilot_grounding(llm_clean, facts):
                final_reply = llm_clean
                used_llm = True
        except Exception:
            used_llm = False

    audit = await record_agent_audit(
        session,
        page_id=page_id,
        agent_name="SellerBusinessCopilot",
        tool_name=f"copilot_{topic}",
        permission_tier="P1" if topic == "add_product" else "P0",
        effect="write" if topic == "add_product" else "read",
        verifier_verdict="blocked" if inj_detected else "pass",
        verifier_reason="prompt_injection_filtered" if inj_detected else "facts_grounded",
        payload={
            "message": clean_msg[:300],
            "execute_safe": execute_safe,
            "reply_preview": final_reply[:300],
            "used_llm": used_llm,
        },
    )
    return {
        "page_id": page_id,
        "topic": topic,
        "reply_fa": final_reply,
        "used_llm": used_llm,
        "injection_filtered": inj_detected,
        "facts": facts,
        "actions": actions,
        "replay_ref": audit.replay_ref,
    }
