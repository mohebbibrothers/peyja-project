"""پاسخ خودکار اولیه (P0) — با رعایت سخت‌گیرانه‌ی قوانین پنجره‌ی متا.

- echo (پیام خودمان) هرگز پاسخ نمی‌گیرد (echo = بازخورد فروشنده است، نه مشتری).
- پنجره‌ی بسته ⇒ بدون پاسخ (طبق windows.can_send).
- auto_reply_text خالی ⇒ موتور غیرفعال.
- ارسال همیشه از مسیر provider رسمی (BoxApiOfficialProvider)، هرگز مستقیم.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from peyja.loop.dispatcher import ClassifiedEvent
from peyja.loop.windows import WindowState, can_send

log = logging.getLogger("peyja.autoreply")


@dataclass(frozen=True)
class AutoReply:
    """دستور ارسال پاسخ خودکار (DM یا private_reply روی کامنت یا کارت گالری کاتالوگ)."""

    account_id: str
    recipient_id: str
    message: str
    comment_id: str | None = None
    event_id: str | None = None
    rule_id: str = "auto_reply"
    target_media_id: str | None = None
    cards: tuple[dict[str, Any], ...] = ()


def build_catalog_cards(items: list[dict[str, Any]], max_cards: int = 5) -> list[dict[str, Any]]:
    """ساخت کارت محصول برای send_generic_template با رعایت سخت‌گیرانه‌ی قانون صفر."""
    cards: list[dict[str, Any]] = []
    for it in items[:max_cards]:
        title = (it.get("title_fa") or it.get("product_name") or "محصول")[:80]
        if it.get("verified") and it.get("price_toman"):
            price_txt = f"{int(it['price_toman']):,} تومان ✓"
        elif it.get("stock_state") == "on_request":
            price_txt = "قیمت استعلامی در دایرکت"
        else:
            price_txt = "در انتظار تأیید فروشنده"
        brand_txt = f"برند {it['brand']} · " if it.get("brand") else ""
        cards.append({"title": title, "subtitle": f"{brand_txt}{price_txt}"[:80]})
    return cards


def build_auto_reply(
    ev: ClassifiedEvent,
    *,
    auto_reply_text: str,
    state: WindowState = WindowState.OPEN_24H,
    human_agent_tag: bool = False,
) -> AutoReply | None:
    """اگر پاسخ خودکار لازم و مجاز است، دستور ارسال را بسازد؛ وگرنه None."""
    if not auto_reply_text:
        return None
    if ev.kind != "inbound_message" or not (ev.account_id and ev.ig_user_id):
        return None
    allowed, _reason = can_send(state, human_agent_tag=human_agent_tag)
    if not allowed:
        return None
    return AutoReply(ev.account_id, ev.ig_user_id, auto_reply_text)


_COMMENT_INQUIRY_RE = (
    "قیمت",
    "چنده",
    "چند",
    "موجود",
    "سفارش",
    "شرایط",
    "خرید",
    "هزینه",
    "ارسال",
    "رنگ",
    "آدرس",
    "ادرس",
    "کجا",
    "دایرکت",
    "بفرست",
    "شماره",
    "چطور",
)


def _extract_media_id(ev: ClassifiedEvent) -> str | None:
    data = (ev.raw or {}).get("data") or {}
    raw_media = data.get("media")
    mid = (raw_media.get("id") if isinstance(raw_media, dict) else None) or data.get("media_id")
    return str(mid) if mid is not None else None


async def record_action_log(
    *,
    event_id: str | None,
    rule_id: str,
    channel: str,
    account_id: str | None,
    target_user_id: str | None,
    target_media_id: str | None = None,
    comment_id: str | None = None,
    message_preview: str | None = None,
    status: str,
    error: str | None = None,
) -> None:
    """ثبت اکشن خروجی (یا دلیل رد شدن آن) در جدول `action_logs` تا دیباگ cPanel کاملاً شفاف باشد."""
    try:
        from peyja.db import ensure_schema, get_session_factory
        from peyja.models import ActionLog

        await ensure_schema()
        factory = get_session_factory()
        async with factory() as session:
            session.add(
                ActionLog(
                    event_id=event_id,
                    rule_id=rule_id,
                    channel=channel,
                    account_id=account_id,
                    target_user_id=target_user_id,
                    target_media_id=target_media_id,
                    comment_id=comment_id,
                    message_preview=(message_preview or "")[:240] or None,
                    status=status,
                    error=error[:1000] if error else None,
                )
            )
            await session.commit()
    except Exception as e:
        log.warning("ثبت action_log ناموفق: %s", e)


async def build_catalog_auto_reply(
    session: Any,
    ev: ClassifiedEvent,
    *,
    fallback_text: str,
    use_catalog: bool = False,
    state: WindowState = WindowState.OPEN_24H,
    human_agent_tag: bool = False,
) -> tuple[AutoReply | None, str | None]:
    """تولید پاسخ مدرک‌محور از کاتالوگ (DM + private_reply روی کامنت)."""
    media_id = _extract_media_id(ev)
    if ev.kind == "comment":
        if not (ev.account_id and ev.mid):
            return None, None
        draft_text: str | None = None
        rule_id = "comment_catalog"
        if ev.text and ev.text.strip():
            from peyja.catalog_query import answer_product_query

            ans = await answer_product_query(session, ev.text, media_id=media_id)
            if ans.get("matched"):
                draft_text = ans.get("reply_text")
            elif any(w in ev.text for w in _COMMENT_INQUIRY_RE):
                rule_id = "comment_inquiry"
                draft_text = fallback_text or (
                    "سلام 🌸 پیام شما ثبت شد؛ برای استعلام قیمت دقیق و موجودی همینجا در دایرکت پاسخ می‌دهیم."
                )
        final_comment_text = draft_text if (use_catalog and draft_text) else (fallback_text or None)
        if final_comment_text:
            if not draft_text:
                rule_id = "comment_fallback"
            return (
                AutoReply(
                    account_id=ev.account_id,
                    recipient_id=ev.ig_user_id or ev.mid,
                    message=final_comment_text,
                    comment_id=ev.mid,
                    rule_id=rule_id,
                    target_media_id=media_id,
                ),
                draft_text,
            )
        return None, draft_text

    if ev.kind != "inbound_message" or not (ev.account_id and ev.ig_user_id):
        return None, None
    allowed, _reason = can_send(state, human_agent_tag=human_agent_tag)
    if not allowed:
        return None, None

    draft_text = None
    cards: tuple[dict[str, Any], ...] = ()
    if ev.text and ev.text.strip():
        from peyja.catalog_query import answer_product_query

        ans = await answer_product_query(session, ev.text, media_id=media_id)
        if ans.get("matched"):
            draft_text = ans.get("reply_text")
            matched_items = ans.get("items") or []
            verified_hits = [m for m in matched_items if m.get("verified") and m.get("price_toman")]
            if use_catalog and len(verified_hits) >= 2:
                cards = tuple(build_catalog_cards(verified_hits, max_cards=5))

    final_text = (draft_text if use_catalog and draft_text else None) or fallback_text
    if not final_text:
        return None, draft_text
    return (
        AutoReply(
            account_id=ev.account_id,
            recipient_id=ev.ig_user_id,
            message=final_text,
            rule_id="dm_catalog" if (use_catalog and draft_text) else "dm_fallback",
            target_media_id=media_id,
            cards=cards,
        ),
        draft_text,
    )


async def send_auto_reply(reply: AutoReply) -> bool:
    """ارسال از مسیر API رسمی (DM، کارت گالری کاتالوگ، یا private_reply کامنت) + ثبت کامل در `action_logs`."""
    from peyja.provider.boxapi_official import BoxApiOfficialProvider

    channel = "private_reply" if reply.comment_id else "dm"
    provider = BoxApiOfficialProvider()
    try:
        log.info(
            "🤖 تلاش ارسال پاسخ خودکار → %s (account=%s comment=%s rule=%s)",
            reply.recipient_id,
            reply.account_id,
            reply.comment_id or "-",
            reply.rule_id,
        )
        if reply.comment_id:
            result = await provider.private_reply(
                account_id=reply.account_id,
                comment_id=reply.comment_id,
                message=reply.message,
            )
        else:
            result = await provider.send_message(
                account_id=reply.account_id,
                recipient_id=reply.recipient_id,
                message=reply.message,
            )
            if reply.cards:
                try:
                    await provider.send_generic_template(
                        account_id=reply.account_id,
                        recipient_id=reply.recipient_id,
                        elements=list(reply.cards),
                    )
                except Exception as ce:
                    log.debug("ارسال کارت مکمل ناموفق (پیام متنی ارسال شد): %s", ce)
        log.info("پاسخ خودکار ارسال شد → %s (%s)", reply.recipient_id, result.get("accepted"))
        await record_action_log(
            event_id=reply.event_id,
            rule_id=reply.rule_id,
            channel=channel,
            account_id=reply.account_id,
            target_user_id=reply.recipient_id,
            target_media_id=reply.target_media_id,
            comment_id=reply.comment_id,
            message_preview=reply.message,
            status="sent" if result.get("accepted", True) else "queued",
        )
        return True
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        log.warning("ارسال پاسخ خودکار ناموفق: %s", err_msg)
        await record_action_log(
            event_id=reply.event_id,
            rule_id=reply.rule_id,
            channel=channel,
            account_id=reply.account_id,
            target_user_id=reply.recipient_id,
            target_media_id=reply.target_media_id,
            comment_id=reply.comment_id,
            message_preview=reply.message,
            status="failed",
            error=err_msg,
        )
        return False
    finally:
        await provider.aclose()
