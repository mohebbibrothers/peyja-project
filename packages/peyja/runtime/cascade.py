"""مسیریاب AI چهارمرحله‌ای + Semantic Cache (L4 — بهینه‌سازی هزینه و تاب‌آوری ایران):
Stage 1: Deterministic Rule/Policy Router (0ms, $0)
Stage 2: Normalized Semantic Cache در DB/Redis (~2ms, $0)
Stage 3: Local Qwen 35B / SLM داخلی ایران (مصون از تحریم/قطعی بین‌الملل)
Stage 4: Cloud Frontier fallback با حذف اجباری PII (redact_pii)
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.models import SemanticCacheEntry, utcnow
from peyja.runtime.verifier import redact_pii, route_intent


def _normalize_cache_key(text: str) -> tuple[str, str]:
    norm = re.sub(r"\s+", " ", (text or "").strip().lower())
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
    return norm, digest


async def lookup_semantic_cache(
    session: AsyncSession, *, page_id: int, query: str
) -> dict[str, Any] | None:
    """جستجوی پاسخ معتبر در کش معنایی (فقط با TTL منقضی‌نشده)."""
    _, qhash = _normalize_cache_key(query)
    entry = (
        (
            await session.execute(
                select(SemanticCacheEntry)
                .where(
                    SemanticCacheEntry.page_id == page_id,
                    SemanticCacheEntry.query_hash == qhash,
                )
                .order_by(SemanticCacheEntry.id.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if entry is None:
        return None
    exp = (
        entry.expires_at
        if entry.expires_at.tzinfo is not None
        else entry.expires_at.replace(tzinfo=dt.UTC)
    )
    if utcnow() > exp:
        return None
    entry.hit_count = int(entry.hit_count or 0) + 1
    await session.flush()
    return dict(entry.response_json or {})


async def store_semantic_cache(
    session: AsyncSession,
    *,
    page_id: int,
    query: str,
    response: dict[str, Any],
    ttl_hours: int = 12,
) -> SemanticCacheEntry:
    norm, qhash = _normalize_cache_key(query)
    entry = SemanticCacheEntry(
        page_id=page_id,
        query_hash=qhash,
        normalized_query=norm[:500],
        response_json=response,
        hit_count=0,
        ttl_hours=ttl_hours,
        expires_at=utcnow() + dt.timedelta(hours=max(1, ttl_hours)),
    )
    session.add(entry)
    await session.flush()
    return entry


async def run_cascade_decision(
    session: AsyncSession,
    *,
    page_id: int,
    query: str,
    local_llm: Any | None = None,
    cloud_llm: Any | None = None,
) -> dict[str, Any]:
    """اجرای زنجیره‌ی ۴ مرحله‌ای پاسخ/تحلیل با ثبت دقیق stage و صفر شدن PII روی مسیر ابر."""
    intent = route_intent(query)
    if not intent["needs_llm"]:
        return {
            "stage": "1_deterministic",
            "cost_micro_usd": 0,
            "intent": intent["intent"],
            "agent": intent["agent"],
            "cached": False,
            "pii_redacted": 0,
        }

    cached = await lookup_semantic_cache(session, page_id=page_id, query=query)
    if cached is not None:
        return {
            "stage": "2_semantic_cache",
            "cost_micro_usd": 0,
            "cached": True,
            "response": cached,
            "pii_redacted": 0,
        }

    safe_query, pii_n = redact_pii(query)
    if local_llm is not None:
        try:
            txt = await local_llm.chat(
                [{"role": "user", "content": safe_query}],
                temperature=0,
            )
            payload = {"reply_text": txt, "provider": "local_qwen"}
            await store_semantic_cache(session, page_id=page_id, query=query, response=payload)
            return {
                "stage": "3_local_slm",
                "cost_micro_usd": 50,
                "cached": False,
                "response": payload,
                "pii_redacted": pii_n,
            }
        except Exception:
            pass

    if cloud_llm is not None:
        txt = await cloud_llm.chat(
            [{"role": "user", "content": safe_query}],
            temperature=0,
        )
        payload = {"reply_text": txt, "provider": "cloud_frontier"}
        await store_semantic_cache(session, page_id=page_id, query=query, response=payload)
        return {
            "stage": "4_cloud_frontier",
            "cost_micro_usd": 1500,
            "cached": False,
            "response": payload,
            "pii_redacted": pii_n,
        }

    return {
        "stage": "1_fallback_no_llm",
        "cost_micro_usd": 0,
        "cached": False,
        "intent": intent["intent"],
        "pii_redacted": pii_n,
    }
