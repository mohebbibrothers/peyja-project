"""ناظر و نگهبان خروجی Agent (L4/L7): ضد prompt-injection، نردبان A0-A4، Kill-Switch و ممیزی P0-P3."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.extract.price_parser import normalize
from peyja.models import AgentActionAudit, SellerPolicy

AUTONOMY_LEVELS = ("A0", "A1", "A2", "A3", "A4")
PERMISSION_TIERS = ("P0", "P1", "P2", "P3")

# الگوهای تزریق دستور (Prompt Injection) در پیام کاربر یا کپشن
_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions",
        r"disregard\s+(?:the\s+)?system\s+prompt",
        r"<\|(?:im_start|system|assistant)\|>",
        r"\b(?:execute_sql|drop\s+table|union\s+select|rm\s+-rf)\b",
        r"(?:دستور(?:ات)?\s*(?:قبلی|سیستم)\s*را\s*(?:نادیده|فراموش)\s*بگیر)",
        r"(?:قیمت\s*را\s*(?:صفر|۱\s*تومان|رایگان)\s*(?:بزن|تغییر\s*بده))",
    )
]

_REPLY_PRICE_RE = re.compile(r"(\d[\d,٬]{3,})\s*(?:تومان|تومن|ریال)")

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "phone",
        re.compile(
            r"(?:\+?98|0098|0)9[0-9\u06f0-\u06f9]{2}[\s\-]?[0-9\u06f0-\u06f9]{3}[\s\-]?[0-9\u06f0-\u06f9]{4}"
        ),
    ),
    ("card", re.compile(r"(?<!\d)(?:\d{4}[\s\-]?){3}\d{4}(?!\d)")),
    ("nid", re.compile(r"(?:کد\s*ملی|شماره\s*ملی)\s*[:：]?\s*[0-9\u06f0-\u06f9]{10}")),
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
)

_WHOLESALE_ESCALATION_RE = re.compile(
    r"(?:عمده|کارتنی|تعداد\s*بالا|پخش|همکاری\s*فروش|عصبانی|کلاهبردار|شکایت)"
)
_RETURN_COMPLAINT_RE = re.compile(r"(?:مرجوع|خراب|شکسته|نرسیده|دیر\s*شد|برگشت\s*پول|عودت|نارضایتی)")
_ORDER_STATUS_RE = re.compile(
    r"(?:کد\s*رهگیری|سفارشم|پیگیری\s*سفارش|وضعیت\s*سفارش|PJ-[A-F0-9]{6,})"
)
_SHIPPING_POLICY_RE = re.compile(
    r"(?:ارسال|پست|پیک|کرایه|تحویل|حضوری|آدرس|اصل|اورجینال|گارانتی|ضمانت)"
)
_PRICE_STOCK_RE = re.compile(r"(?:قیمت|چند|چنده|موجود|رنگ|شید|سایز|دارید|دارین|خرید|سفارش)")


def redact_pii(text: str | None) -> tuple[str, int]:
    """حذف PII (موبایل، کارت بانکی، کد ملی، ایمیل) پیش از ارسال متن به مدل‌های بیرونی (L7)."""
    out = text or ""
    count = 0
    for tag, pat in _PII_PATTERNS:
        out, n = pat.subn(f"[{tag}_redacted]", out)
        count += n
    return out, count


def route_intent(text: str | None) -> dict[str, Any]:
    """مسیریاب سریع نیت (<1ms — بدون LLM) طبق بخش ۴.۲ سند نهایی."""
    t = normalize(text or "")
    if _WHOLESALE_ESCALATION_RE.search(t):
        return {
            "intent": "escalation",
            "agent": "human_handoff",
            "tier": "escalate",
            "needs_llm": False,
        }
    if _RETURN_COMPLAINT_RE.search(t):
        return {"intent": "return_complaint", "agent": "ops", "tier": "P2", "needs_llm": False}
    if _ORDER_STATUS_RE.search(text or ""):
        return {"intent": "order_status", "agent": "ops", "tier": "P0", "needs_llm": False}
    if _SHIPPING_POLICY_RE.search(t):
        return {"intent": "policy_query", "agent": "sales", "tier": "P0", "needs_llm": False}
    if _PRICE_STOCK_RE.search(t):
        return {"intent": "price_stock", "agent": "sales", "tier": "P0", "needs_llm": False}
    return {"intent": "general", "agent": "sales", "tier": "P0", "needs_llm": True}


async def replay_audit_action(session: AsyncSession, replay_ref: str) -> dict[str, Any] | None:
    """بازپخش کامل یک اکشن ممیزی‌شده برای دیباگ، eval و دفاع حقوقی (بخش ۵.۴)."""
    row = (
        await session.execute(
            select(AgentActionAudit).where(AgentActionAudit.replay_ref == replay_ref)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return {
        "id": row.id,
        "replay_ref": row.replay_ref,
        "page_id": row.page_id,
        "agent_name": row.agent_name,
        "tool_name": row.tool_name,
        "permission_tier": row.permission_tier,
        "effect": row.effect,
        "verifier_verdict": row.verifier_verdict,
        "verifier_reason": row.verifier_reason,
        "cost_micro_usd": row.cost_micro_usd,
        "payload": row.payload,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@dataclass(frozen=True)
class VerifierDecision:
    verdict: str  # pass | fail | escalate | shadow
    allow_send: bool
    reason: str
    autonomy_level: str


def sanitize_untrusted_text(text: str | None) -> tuple[str, bool]:
    """جداسازی داده از دستور در ورودی‌های غیرقابل‌اعتماد (DM/کامنت/کپشن)."""
    raw = text or ""
    detected = any(pat.search(raw) for pat in _INJECTION_PATTERNS)
    if not detected:
        return raw, False
    cleaned = raw
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub(" [filtered] ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, True


def verify_outgoing_reply(
    reply_text: str,
    *,
    matched_items: list[dict[str, Any]],
    rule_id: str = "catalog",
    autonomy_level: str = "A2",
    kill_switch: bool = False,
    allowed_extra_prices: set[int] | None = None,
) -> VerifierDecision:
    """دروازه‌ی پیش‌ارسال (Verifier/Critic):

    ۱) اگر Kill-Switch فعال است ⇒ توقف فوری.
    ۲) اگر نردبان در A0 (مشاهده) یا A1 (Shadow Mode) است ⇒ فقط پیش‌نویس، عدم ارسال خودکار.
    ۳) هر عدد قیمتی در متنِ پاسخ باید دقیقاً در `matched_items` با status=confirmed و non-stale وجود داشته باشد.
    """
    if kill_switch:
        return VerifierDecision(
            verdict="escalate",
            allow_send=False,
            reason="kill_switch فعال است؛ ارسال خودکار مسدود شد.",
            autonomy_level=autonomy_level,
        )

    if autonomy_level == "A0":
        return VerifierDecision(
            verdict="shadow",
            allow_send=False,
            reason="سطح A0 (فقط مشاهده و گزارش): ارسال خودکار غیرفعال است.",
            autonomy_level=autonomy_level,
        )

    if autonomy_level == "A1":
        return VerifierDecision(
            verdict="shadow",
            allow_send=False,
            reason="سطح A1 (Shadow Mode): پیش‌نویس در انتظار تأیید فروشنده است.",
            autonomy_level=autonomy_level,
        )

    # استخراج تمام ادعاهای قیمتی داخل متن پیشنهادی
    norm = normalize(reply_text)
    claimed_prices = [int(m.group(1).replace(",", "")) for m in _REPLY_PRICE_RE.finditer(norm)]

    if claimed_prices:
        verified_fresh_prices = {
            int(it["price_toman"])
            for it in matched_items
            if it.get("verified") and it.get("price_toman") and not it.get("stale")
        } | set(allowed_extra_prices or ())
        for cp in claimed_prices:
            if cp not in verified_fresh_prices:
                return VerifierDecision(
                    verdict="fail",
                    allow_send=False,
                    reason=f"ادعای قیمت تأییدنشده یا منقضی در پاسخ ({cp:,} تومان) رد شد.",
                    autonomy_level=autonomy_level,
                )

    return VerifierDecision(
        verdict="pass",
        allow_send=True,
        reason=f"تأیید‌شده توسط Verifier ({rule_id})",
        autonomy_level=autonomy_level,
    )


async def record_agent_audit(
    session: AsyncSession,
    *,
    page_id: int | None,
    agent_name: str,
    tool_name: str,
    permission_tier: str,
    effect: str,
    verifier_verdict: str,
    verifier_reason: str | None = None,
    cost_micro_usd: int = 0,
    replay_ref: str | None = None,
    payload: dict[str, Any] | None = None,
) -> AgentActionAudit:
    """ثبت ممیزی تغییرناپذیر برای همه‌ی اکشن‌های Agent (L7)."""
    row = AgentActionAudit(
        page_id=page_id,
        agent_name=agent_name,
        tool_name=tool_name,
        permission_tier=permission_tier if permission_tier in PERMISSION_TIERS else "P0",
        effect=effect,
        verifier_verdict=verifier_verdict,
        verifier_reason=verifier_reason,
        cost_micro_usd=max(0, int(cost_micro_usd)),
        replay_ref=replay_ref or f"rep_{uuid.uuid4().hex[:16]}",
        payload=payload or {},
    )
    session.add(row)
    await session.flush()
    return row


async def check_and_enforce_false_promise_guard(
    session: AsyncSession,
    page_id: int,
    *,
    threshold: float = 0.003,
) -> dict[str, Any]:
    """پایش نرخ «قول غلط» (بخش ۱۵ سند نهایی: >0.3% ⇒ تنزل خودکار به A1 تا رفع ریشه)."""
    total = int(
        (
            await session.execute(
                select(func.count(AgentActionAudit.id)).where(
                    AgentActionAudit.page_id == page_id,
                    AgentActionAudit.agent_name.in_(("sales", "mcp")),
                )
            )
        ).scalar()
        or 0
    )
    failed = int(
        (
            await session.execute(
                select(func.count(AgentActionAudit.id)).where(
                    AgentActionAudit.page_id == page_id,
                    AgentActionAudit.agent_name.in_(("sales", "mcp")),
                    AgentActionAudit.verifier_verdict == "fail",
                )
            )
        ).scalar()
        or 0
    )
    rate = round(failed / total, 4) if total > 0 else 0.0
    downgraded = False
    if total >= 10 and rate > threshold:
        policy = (
            await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == page_id))
        ).scalar_one_or_none()
        if policy is not None and policy.autonomy_level in ("A2", "A3", "A4"):
            policy.autonomy_level = "A1"
            downgraded = True
            await session.flush()
    return {
        "page_id": page_id,
        "total_actions": total,
        "failed_promises": failed,
        "false_promise_rate": rate,
        "downgraded_to_a1": downgraded,
    }
