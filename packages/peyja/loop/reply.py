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


async def _resolve_page_and_policy(
    session: Any, account_id: str | None
) -> tuple[int | None, str, bool, Any]:
    """استخراج page_id، سطح خودمختاری A0-A4، kill-switch و سیاست کامل فروشنده."""
    if session is None or not account_id:
        return None, "A2", False, None
    from sqlalchemy import select

    from peyja.models import Page, SellerPolicy

    pg = (
        (await session.execute(select(Page).where(Page.account_id == account_id))).scalars().first()
    )
    if pg is None:
        return None, "A2", False, None
    pol = (
        (await session.execute(select(SellerPolicy).where(SellerPolicy.page_id == pg.id)))
        .scalars()
        .first()
    )
    if pol is None:
        return pg.id, "A2", False, None
    return pg.id, pol.autonomy_level, bool(pol.kill_switch), pol


def _match_policy_reply(
    clean_text: str, pol: Any
) -> tuple[str | None, set[int], tuple[str, str] | None]:
    """پاسخ قطعی از Policy-as-Code («یک‌بار بپرس، همیشه بدان») یا شناسایی شکاف دانش سیاستی."""
    txt = clean_text or ""
    if not txt.strip():
        return None, set(), None
    policies = dict(getattr(pol, "policies_json", None) or {}) if pol is not None else {}

    if any(w in txt for w in ("ارسال", "پست", "پیک", "کرایه", "تحویل")):
        if policies.get("shipping"):
            return str(policies["shipping"]), set(), None
        if pol is not None:
            allowed = {int(pol.shipping_tehran_toman), int(pol.shipping_other_toman)}
            free_str = ""
            if pol.free_shipping_threshold_toman:
                allowed.add(int(pol.free_shipping_threshold_toman))
                free_str = f" (خرید بالای {pol.free_shipping_threshold_toman:,} تومان ارسال رایگان)"
            msg = (
                f"سلام 🌸 هزینه‌ی ارسال برای تهران {pol.shipping_tehran_toman:,} تومان "
                f"و سایر شهرها {pol.shipping_other_toman:,} تومان است{free_str}."
            )
            return msg, allowed, None
        return None, set(), ("shipping", "نحوه و زمان‌بندی ارسال سفارش‌ها چگونه است؟")

    if any(
        w in txt for w in ("مرجوع", "برگشت", "عوض", "تعویض", "اصل", "اورجینال", "ضمانت", "گارانتی")
    ) and (policies.get("warranty") or policies.get("authenticity")):
        auth_txt = str(policies.get("warranty") or policies.get("authenticity"))
        ret_days = int(getattr(pol, "return_window_days", 7) or 7)
        return f"سلام 🌸 {auth_txt}؛ مهلت مرجوعی و بررسی کالا {ret_days} روز است.", set(), None

    if any(w in txt for w in ("حضوری", "آدرس", "لوکیشن", "مغازه")):
        if policies.get("in_person_address"):
            return str(policies["in_person_address"]), set(), None
        return (
            None,
            set(),
            ("in_person_address", "آیا امکان خرید حضوری وجود دارد و آدرس دقیق چیست؟"),
        )

    return None, set(), None


async def _maybe_record_gap(
    session: Any, page_id: int | None, matched_items: list[dict[str, Any]]
) -> None:
    if session is None or page_id is None or not matched_items:
        return
    top = matched_items[0]
    if not (top.get("verified") and top.get("price_toman")) or top.get("stale"):
        from peyja.runtime.knowledge import record_knowledge_gap

        title = top.get("title_fa") or top.get("product_name") or "محصول"
        await record_knowledge_gap(
            session,
            page_id=page_id,
            topic="price",
            question_fa=f"قیمت روز و موجودی دقیق «{title}» چیست؟",
            product_id=int(top["id"]) if top.get("id") else None,
            urgency="high" if top.get("stale") else "normal",
        )


async def _compose_ai_sales_reply(
    ai: Any,
    *,
    buyer_text: str,
    matched_items: list[dict[str, Any]],
    policy_obj: Any | None,
    is_comment: bool = False,
) -> str | None:
    """تولید پاسخ فروش مشاوره‌ای با Qwen/VLM کاملاً محدود به کاتالوگ تأییدشده (کنترل‌شده با Verifier)."""
    import json

    from peyja.runtime.verifier import redact_pii

    safe_buyer, _ = redact_pii(buyer_text)
    verified_catalog = [
        {
            "title_fa": m.get("title_fa") or m.get("product_name"),
            "brand": m.get("brand"),
            "price_toman": int(m["price_toman"]) if m.get("price_toman") else None,
            "verified": bool(m.get("verified")) and not bool(m.get("stale")),
            "on_hand": m.get("on_hand"),
            "stock_state": m.get("stock_state"),
        }
        for m in matched_items[:4]
    ]
    pol_ctx: dict[str, Any] = {}
    if policy_obj is not None:
        pol_ctx = {
            "shipping_tehran_toman": getattr(policy_obj, "shipping_tehran_toman", None),
            "shipping_other_toman": getattr(policy_obj, "shipping_other_toman", None),
            "free_shipping_threshold_toman": getattr(
                policy_obj, "free_shipping_threshold_toman", None
            ),
            "return_window_days": getattr(policy_obj, "return_window_days", None),
            "authenticity_claim_fa": getattr(policy_obj, "authenticity_claim_fa", None),
        }
    context_json = json.dumps(
        {"catalog_hits": verified_catalog, "store_policy": pol_ctx},
        ensure_ascii=False,
    )
    tone = (
        "پاسخ کوتاه کامنت دایرکتی (حداکثر ۲ خط)"
        if is_comment
        else "پاسخ دایرکت فروشنده حرفه‌ای (حداکثر ۳ خط)"
    )
    prompt = (
        f"تو مشاور فروش مودب و دقیق این آنلاین‌شاپ هستی ({tone}).\n"
        "قانون سخت و غیرقابل‌تخطی:\n"
        "۱) هرگز قیمتی را که در JSON زیر verified=true و price_toman مشخص ندارد اعلام نکن.\n"
        "۲) هیچ عدد/تخفیف/هزینه ارسالی خارج از JSON نساز.\n"
        "۳) اگر قیمت نامشخص بود بگو منتظر تأیید فروشنده است.\n"
        "۴) پاسخ محترمانه، گرم، فارسی و آماده ارسال با یک دعوت ملایم به ثبت سفارش باشد.\n\n"
        f"داده‌های قطعی فروشگاه:\n{context_json}\n\n"
        f"پیام مشتری:\n{safe_buyer}"
    )
    try:
        out = await ai.chat([{"role": "user", "content": prompt}], temperature=0.2)
    except Exception:
        return None
    cleaned = (out or "").strip()
    if not cleaned or len(cleaned) > 480:
        return None
    return cleaned


async def build_catalog_auto_reply(
    session: Any,
    ev: ClassifiedEvent,
    *,
    fallback_text: str,
    use_catalog: bool = False,
    state: WindowState = WindowState.OPEN_24H,
    human_agent_tag: bool = False,
    ai: Any | None = None,
) -> tuple[AutoReply | None, str | None]:
    """تولید پاسخ مدرک‌محور از کاتالوگ (DM + private_reply) با Verifier، نردبان A0-A4 و ضد-تزریق."""
    from peyja.runtime.verifier import (
        record_agent_audit,
        route_intent,
        sanitize_untrusted_text,
        verify_outgoing_reply,
    )

    media_id = _extract_media_id(ev)
    page_id, autonomy_level, kill_switch, policy_obj = await _resolve_page_and_policy(
        session, ev.account_id
    )
    clean_text, inj_detected = sanitize_untrusted_text(ev.text)
    if inj_detected and session is not None:
        await record_agent_audit(
            session,
            page_id=page_id,
            agent_name="sales",
            tool_name="sanitize_inbound",
            permission_tier="P0",
            effect="read",
            verifier_verdict="escalate",
            verifier_reason="الگوی prompt-injection در پیام ورودی مسدود شد.",
            payload={"raw_preview": (ev.text or "")[:160]},
        )

    if ev.kind == "handoff":
        if session is not None:
            await record_agent_audit(
                session,
                page_id=page_id,
                agent_name="ops",
                tool_name="meta_handoff",
                permission_tier="P1",
                effect="read",
                verifier_verdict="escalate",
                verifier_reason="تحویل رویداد از Meta Business Agent / درخواست خرید به اپراتور.",
                payload={"summary": clean_text[:200], "ig_user_id": ev.ig_user_id},
            )
        return None, None

    if ev.kind == "comment":
        if not (ev.account_id and ev.mid):
            return None, None
        draft_text: str | None = None
        matched_items: list[dict[str, Any]] = []
        rule_id = "comment_catalog"
        if clean_text.strip():
            from peyja.catalog_query import answer_product_query

            ans = await answer_product_query(session, clean_text, media_id=media_id)
            if ans.get("matched"):
                draft_text = ans.get("reply_text")
                matched_items = ans.get("items") or []
                await _maybe_record_gap(session, page_id, matched_items)
            elif any(w in clean_text for w in _COMMENT_INQUIRY_RE):
                rule_id = "comment_inquiry"
                draft_text = fallback_text or (
                    "سلام 🌸 پیام شما ثبت شد؛ برای استعلام قیمت دقیق و موجودی همینجا در دایرکت پاسخ می‌دهیم."
                )
        final_comment_text = draft_text if (use_catalog and draft_text) else (fallback_text or None)
        if final_comment_text:
            if not draft_text:
                rule_id = "comment_fallback"
            dec = verify_outgoing_reply(
                final_comment_text,
                matched_items=matched_items,
                rule_id=rule_id,
                autonomy_level=autonomy_level,
                kill_switch=kill_switch,
            )
            if session is not None:
                await record_agent_audit(
                    session,
                    page_id=page_id,
                    agent_name="sales",
                    tool_name="private_reply",
                    permission_tier="P1",
                    effect="write",
                    verifier_verdict=dec.verdict,
                    verifier_reason=dec.reason,
                    payload={"comment_id": ev.mid, "rule_id": rule_id},
                )
            if not dec.allow_send:
                return None, draft_text or final_comment_text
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

    intent_info = route_intent(clean_text)
    if intent_info["intent"] in ("escalation", "return_complaint"):
        if session is not None:
            await record_agent_audit(
                session,
                page_id=page_id,
                agent_name=str(intent_info["agent"]),
                tool_name="escalate_to_human",
                permission_tier="P1",
                effect="read",
                verifier_verdict="escalate",
                verifier_reason=f"ارجاع ساختاری نیت «{intent_info['intent']}» به ادمین انسان.",
                payload={"recipient_id": ev.ig_user_id, "preview": clean_text[:160]},
            )
        handoff_msg = (
            "پیام شما برای پیگیری سریع و دقیق به ادمین فروش منتقل شد 🌸 لطفاً کد سفارش یا جزئیات را در یک پیام ارسال کنید."
            if intent_info["intent"] == "return_complaint"
            else "درخواست شما برای بررسی همکاران فروش/عمده ثبت شد و خیلی زود پاسخ می‌دهند 🌸"
        )
        return (
            AutoReply(
                account_id=ev.account_id,
                recipient_id=ev.ig_user_id,
                message=handoff_msg,
                rule_id=f"handoff_{intent_info['intent']}",
                target_media_id=media_id,
            ),
            handoff_msg,
        )

    draft_text = None
    matched_items = []
    allowed_extra_prices: set[int] = set()
    cards: tuple[dict[str, Any], ...] = ()
    if clean_text.strip():
        from peyja.catalog_query import answer_product_query

        ans = await answer_product_query(session, clean_text, media_id=media_id)
        if ans.get("matched"):
            draft_text = ans.get("reply_text")
            matched_items = ans.get("items") or []
            await _maybe_record_gap(session, page_id, matched_items)
            verified_hits = [
                m
                for m in matched_items
                if m.get("verified") and m.get("price_toman") and not m.get("stale")
            ]
            if use_catalog and len(verified_hits) >= 2:
                cards = tuple(build_catalog_cards(verified_hits, max_cards=5))
        else:
            pol_reply, pol_prices, pol_gap = _match_policy_reply(clean_text, policy_obj)
            if pol_reply:
                draft_text = pol_reply
                allowed_extra_prices = pol_prices
            elif pol_gap and session is not None and page_id is not None:
                from peyja.runtime.knowledge import record_knowledge_gap

                await record_knowledge_gap(
                    session, page_id=page_id, topic=pol_gap[0], question_fa=pol_gap[1]
                )

    final_text = (draft_text if use_catalog and draft_text else None) or fallback_text
    if not final_text:
        return None, draft_text
    rule_dm = "dm_catalog" if (use_catalog and draft_text) else "dm_fallback"
    used_ai_closer = False
    if (
        ai is not None
        and use_catalog
        and not inj_detected
        and (matched_items or (policy_obj is not None and allowed_extra_prices))
    ):
        ai_candidate = await _compose_ai_sales_reply(
            ai,
            buyer_text=clean_text,
            matched_items=matched_items,
            policy_obj=policy_obj,
            is_comment=False,
        )
        if ai_candidate:
            ai_dec = verify_outgoing_reply(
                ai_candidate,
                matched_items=matched_items,
                rule_id=f"{rule_dm}_ai",
                autonomy_level=autonomy_level,
                kill_switch=kill_switch,
                allowed_extra_prices=allowed_extra_prices,
            )
            if ai_dec.allow_send:
                final_text = ai_candidate
                rule_dm = f"{rule_dm}_ai"
                used_ai_closer = True
            elif session is not None:
                await record_agent_audit(
                    session,
                    page_id=page_id,
                    agent_name="sales",
                    tool_name="ai_closer_verifier",
                    permission_tier="P1",
                    effect="read",
                    verifier_verdict="fallback",
                    verifier_reason=f"پاسخ مدل مسدود و به قالب قطعی برگشت: {ai_dec.reason}",
                    payload={"ai_preview": ai_candidate[:200]},
                )
    dec = verify_outgoing_reply(
        final_text,
        matched_items=matched_items,
        rule_id=rule_dm,
        autonomy_level=autonomy_level,
        kill_switch=kill_switch,
        allowed_extra_prices=allowed_extra_prices,
    )
    if session is not None:
        await record_agent_audit(
            session,
            page_id=page_id,
            agent_name="sales",
            tool_name="send_message",
            permission_tier="P1",
            effect="write",
            verifier_verdict=dec.verdict,
            verifier_reason=("ai_closer_grounded" if used_ai_closer else dec.reason),
            payload={
                "recipient_id": ev.ig_user_id,
                "rule_id": rule_dm,
                "used_ai": used_ai_closer,
            },
        )
    if not dec.allow_send:
        return None, draft_text or final_text
    return (
        AutoReply(
            account_id=ev.account_id,
            recipient_id=ev.ig_user_id,
            message=final_text,
            rule_id=rule_dm,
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
