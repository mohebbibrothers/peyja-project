"""روتر وب‌هوک — تأیید HMAC + حذف تکراری + ثبت رویدادها.

نکته‌ی حیاتی: raw body قبل از هر parse برای امضا استفاده می‌شود.
رویدادهای action.* نتایج اکشن‌های async (202) هستند.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request
from sqlalchemy import select

from peyja.config import get_settings
from peyja.db import get_session_factory
from peyja.ingest.webhook import verify_boxapi_signature
from peyja.models import WebhookEvent, utcnow

router = APIRouter(tags=["webhooks"])

# حافظه‌ی کوتاه‌مدت event_id برای dedup سریع (DB هم مرجع نهایی است)
_seen_events: dict[str, float] = {}
_DEDUP_TTL = 3600.0
_log = logging.getLogger("peyja.webhook")

_schema_db_url: str | None = None


async def _ensure_schema_once() -> None:
    """ساخت schema پیش از اولین دسترسی DB — برای هر DATABASE_URL در این پروسه.

    تحت Passenger پل a2wsgi «lifespan» را اجرا نمی‌کند (0 mention در سورس)،
    پس تکیه‌ی صرف به startup event = خطای 500 «no such table» در محصول (تجربه‌ی واقعی).
    """
    global _schema_db_url
    curr_url = get_settings().effective_database_url
    if _schema_db_url == curr_url:
        return
    from peyja.db import ensure_schema

    await ensure_schema()
    _schema_db_url = curr_url


def _prune_seen() -> None:
    now = time.time()
    for k, v in list(_seen_events.items()):
        if now - v > _DEDUP_TTL:
            del _seen_events[k]


@router.post("/boxapi")
@router.post("/boxapi/")
async def boxapi_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_boxapi_signature: str | None = Header(default=None),
    x_boxapi_timestamp: str | None = Header(default=None),
    x_boxapi_event_id: str | None = Header(default=None),
) -> dict[str, Any]:
    settings = get_settings()
    raw = await request.body()

    # احراز امضا — طبق داک رسمی: HMAC-SHA256 روی «{timestamp}.{raw_body}»؛
    # هدر شامل پیشوند sha256= و timestamp بر حسب ثانیه‌ی یونیکس
    verification = verify_boxapi_signature(
        secret=settings.boxapi_webhook_secret,
        raw_body=raw,
        signature_header=x_boxapi_signature or "",
        timestamp_header=x_boxapi_timestamp or "",
        tolerance_seconds=settings.webhook_tolerance_seconds,
    )
    if not verification.ok:
        # بدون این لاگ، رد شدن رویدادهای واقعی در عملیات نامرئی می‌ماند
        _log.warning(
            "webhook رد شد: %s (signature=%s… timestamp=%s secret=%s)",
            verification.reason,
            (x_boxapi_signature or "")[:16] or "-",
            x_boxapi_timestamp or "-",
            "set" if settings.boxapi_webhook_secret else "unset",
        )
        raise HTTPException(status_code=401, detail=verification.reason)

    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="بدنه باید JSON معتبر باشد") from None
    event_type = str(payload.get("event_type", "unknown"))

    # event_id طبق داک: هدر X-BoxApi-Event-Id یا فیلد event_id بدنه (که همیشه می‌آید)
    event_id = x_boxapi_event_id or str(payload.get("event_id") or "")
    if not event_id:
        raise HTTPException(status_code=400, detail="event_id (هدر یا بدنه) الزامی است")

    _prune_seen()
    if event_id in _seen_events:
        return {"status": "duplicate"}
    _seen_events[event_id] = time.time()

    await _ensure_schema_once()
    factory = get_session_factory()
    async with factory() as session:
        existing = (
            await session.execute(select(WebhookEvent).where(WebhookEvent.event_id == event_id))
        ).scalar_one_or_none()
        if existing:
            return {"status": "duplicate"}

        # طبقه‌بندی + ثبت پیام‌های ورودی + یادگیری از echo فروشنده + جذب پست‌های رسمی (action.list_posts)
        # قرارداد BoxAPI: پیام‌ها داخل آرایه‌ی data.messaging[] — چند رویداد در یک payload
        from peyja.loop.dispatcher import (
            classify_events,
            dispatch_conversation_message_fetches,
            extract_conversation_ids_from_payload,
            hydrate_and_extract_official_page,
            ingest_forwarded_dm_events,
            ingest_official_posts_event,
            learn_from_seller_echo,
            record_inbound,
        )

        official_sync: dict[str, Any] | None = None
        conv_ids_to_fetch: list[str] = []
        if event_type == "action.list_posts" or str(payload.get("action", "")) == "list_posts":
            official_sync = await ingest_official_posts_event(session, payload)
        else:
            dm_fwd_sync = await ingest_forwarded_dm_events(session, payload)
            if dm_fwd_sync is not None:
                official_sync = dm_fwd_sync
            if (
                "conversation_conversations" in event_type
                or str(payload.get("action", "")) == "conversation_conversations"
            ):
                conv_ids_to_fetch = extract_conversation_ids_from_payload(payload)

        classified_list = classify_events(payload)
        for classified in classified_list:
            await record_inbound(session, classified)
            if classified.kind == "echo_message":
                await learn_from_seller_echo(session, classified)

        processed = any(
            c.kind in ("action_result", "inbound_message", "echo_message", "comment")
            for c in classified_list
        )
        session.add(
            WebhookEvent(
                event_id=event_id,
                account_id=payload.get("account_id"),
                event_type=event_type,
                payload=payload,
                received_at=utcnow(),
                processed_at=utcnow() if processed else None,
            )
        )
        await session.commit()

    if official_sync and official_sync.get("page_id"):
        background_tasks.add_task(hydrate_and_extract_official_page, int(official_sync["page_id"]))
    if conv_ids_to_fetch and payload.get("account_id"):
        background_tasks.add_task(
            dispatch_conversation_message_fetches,
            str(payload["account_id"]),
            conv_ids_to_fetch,
        )

    # پاسخ خودکار P0 + پیش‌نویس کاتالوگ A1 — در پس‌زمینه، تا پاسخ وب‌هوک تأخیر نگیرد
    # (BoxAPI در صورت timeout تا ۳ بار retry می‌کند؛ پاسخ سریع = بدون پاسخ تکراری)
    from dataclasses import replace

    from peyja.loop.reply import (
        _extract_media_id,
        build_catalog_auto_reply,
        record_action_log,
        send_auto_reply,
    )

    # برای هر فرستنده یا کامنت فقط یک پاسخ خودکار (چند پیام در یک payload = یک پاسخ)
    ai_closer: Any = None
    if settings.catalog_auto_reply and (
        settings.qwen_base_url or settings.vlm_provider == "boxapi"
    ):
        try:
            from peyja.provider.llm import get_ai_provider

            ai_closer = get_ai_provider()
        except Exception:
            ai_closer = None

    replied_to: set[str] = set()
    try:
        async with factory() as session:
            for classified in classified_list:
                reply, shadow_draft = await build_catalog_auto_reply(
                    session,
                    classified,
                    fallback_text=settings.auto_reply_text,
                    use_catalog=settings.catalog_auto_reply,
                    ai=ai_closer,
                )
                if shadow_draft and (classified.ig_user_id or classified.mid):
                    _log.info(
                        "📝 پیش‌نویس کاتالوگ (A1) برای %s: %s",
                        classified.ig_user_id or classified.mid,
                        shadow_draft,
                    )
                dedup_key = (reply.comment_id or reply.recipient_id) if reply else ""
                if reply and dedup_key not in replied_to:
                    replied_to.add(dedup_key)
                    scheduled = replace(reply, event_id=event_id)
                    _log.info("🤖 پاسخ خودکار زمان‌بندی شد → %s (%s)", dedup_key, scheduled.rule_id)
                    background_tasks.add_task(send_auto_reply, scheduled)
                elif (
                    classified.kind in ("inbound_message", "comment")
                    and dedup_key not in replied_to
                ):
                    if classified.kind == "comment":
                        reason = (
                            "catalog_auto_reply=false و AUTO_REPLY_TEXT خالی"
                            if not settings.catalog_auto_reply and not settings.auto_reply_text
                            else (
                                "کامنت فاقد کلیدواژه‌ی استعلام یا تطابق کاتالوگ"
                                if not shadow_draft
                                else "catalog_auto_reply=false (فقط پیش‌نویس A1 ساخته شد)"
                            )
                        )
                    else:
                        reason = "AUTO_REPLY_TEXT خالی و عدم تطابق کاتالوگ"
                    _log.info(
                        "↩️ بدون پاسخ خودکار برای %s (kind=%s reason=%s)",
                        classified.ig_user_id or classified.mid,
                        classified.kind,
                        reason,
                    )
                    await record_action_log(
                        event_id=event_id,
                        rule_id=f"{classified.kind}_skip",
                        channel="private_reply" if classified.kind == "comment" else "dm",
                        account_id=classified.account_id,
                        target_user_id=classified.ig_user_id,
                        target_media_id=_extract_media_id(classified),
                        comment_id=classified.mid if classified.kind == "comment" else None,
                        message_preview=shadow_draft,
                        status="skipped",
                        error=reason,
                    )
            await session.commit()
    finally:
        if ai_closer is not None:
            await ai_closer.aclose()

    return {"status": "accepted", "event_type": event_type}


@router.get("/boxapi")
async def boxapi_webhook_health() -> dict[str, str]:
    """برخی داشبوردها هنگام ثبت URL با GET آن را بررسی می‌کنند."""
    return {"status": "ok", "endpoint": "boxapi-webhook"}
