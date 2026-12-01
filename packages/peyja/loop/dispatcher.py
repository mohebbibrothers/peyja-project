"""طبقه‌بندی رویدادهای وب‌هوک + ثبت پیام‌ها — آماده‌سازی حلقه‌ی رسمی.

echo (پیام خودمان) ≠ پیام ورودی: echo سیگنال «بازخورد فروشنده» است
(قیمتی که فروشنده در چت می‌گوید = قیمت نهایی) و پنجره را باز نمی‌کند.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.models import (
    Conversation,
    Evidence,
    MediaFile,
    Message,
    Offer,
    Page,
    Product,
    RawItem,
    Variant,
    utcnow,
)

EventKind = Literal[
    "inbound_message", "echo_message", "comment", "action_result", "handoff", "unknown"
]
_log = logging.getLogger("peyja.dispatcher")

# نشانه‌های پیام خودِ ربات برای جلوگیری از حلقه‌ی بازخوردِ بی‌نهایت روی echo
_BOT_REPLY_MARKERS = (
    "قیمت تأییدشده‌ی ثبت‌شده",
    "قیمت به‌صورت استعلامی ثبت شده",
    "در انتظار تأیید نهایی فروشنده",
)
_ECHO_NON_PRODUCT_TOKENS = frozenset(
    {
        "سلام",
        "درود",
        "بله",
        "خیر",
        "ممنون",
        "مرسی",
        "لطفا",
        "لطفاً",
        "عزیزم",
        "مبارک",
        "تومان",
        "تومن",
        "هزار",
        "میلیون",
        "قیمت",
        "داریم",
        "دارید",
        "موجود",
        "موجوده",
        "است",
        "هست",
    }
)


@dataclass
class ClassifiedEvent:
    kind: EventKind
    account_id: str | None = None
    ig_user_id: str | None = None
    text: str | None = None
    mid: str | None = None
    at: dt.datetime | None = None
    raw: dict[str, Any] | None = None


def _parse_ts(ms: Any) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(int(ms) / 1000, tz=dt.UTC)
    except (TypeError, ValueError):
        return None


def _classify_item(
    account_id: str | None,
    item: dict[str, Any],
    payload: dict[str, Any],
    force_echo: bool = False,
) -> ClassifiedEvent:
    """یک آیتم از data.messaging[] (یا شکل تخت قدیمی) را طبقه‌بندی می‌کند.

    معناشناسی ig_user_id همیشه «کاربرِ مقابل گفتگو» است: در پیام ورودی = فرستنده،
    در echo/پیام خودمان = گیرنده (تا پیام‌های out درست به مکالمه بچسبند).
    """
    sender = item.get("sender") or item.get("from") or {}
    recipient = item.get("recipient") or {}
    msg = item.get("message") or item.get("postback") or {}
    is_echo = (
        force_echo
        or bool(msg.get("is_echo"))
        or (bool(recipient.get("id")) and sender.get("id") == recipient.get("id"))
    )
    if is_echo:
        # پیام خودمان: طرفِ مقابل = گیرنده
        ig_user_id = str(recipient.get("id") or recipient.get("username") or "") or None
    else:
        ig_user_id = str(sender.get("id") or sender.get("username") or "") or None
    return ClassifiedEvent(
        kind="echo_message" if is_echo else "inbound_message",
        account_id=account_id,
        ig_user_id=ig_user_id,
        text=msg.get("text") or msg.get("title"),
        mid=msg.get("mid") or msg.get("message_id"),
        at=_parse_ts(item.get("timestamp")),
        raw=payload,
    )


def classify_events(payload: dict[str, Any]) -> list[ClassifiedEvent]:
    """همه‌ی رویدادهای یک payload وب‌هوک را طبقه‌بندی می‌کند.

    طبق قرارداد رسمی BoxAPI پیام‌ها داخل آرایه‌ی data.messaging[] می‌آیند
    (چند پیام در یک payload ممکن است). شکل تخت قدیمی هم برای سازگاری پذیرفته می‌شود.
    """
    event_type = str(payload.get("event_type", ""))
    account_id = payload.get("account_id")
    data = payload.get("data") or {}

    if event_type.startswith("action."):
        return [ClassifiedEvent("action_result", account_id, raw=payload)]

    if event_type in ("handoff", "business_agent.handoff", "purchase_intent", "human_requested"):
        sender = data.get("sender") or data.get("buyer") or {}
        ig_user = str(sender.get("id") or data.get("ig_user_id") or "") or None
        return [
            ClassifiedEvent(
                kind="handoff",
                account_id=account_id,
                ig_user_id=ig_user,
                text=str(data.get("summary") or data.get("text") or event_type),
                at=_parse_ts(data.get("timestamp")),
                raw=payload,
            )
        ]

    if event_type in (
        "messaging",
        "message",
        "messaging_postbacks",
        "echo",
        "message_echoes",
    ):
        # message_echoes = نوعِ جداگانه‌ی echo در واقعیت (پیام‌های خودمان) — همه echo اند
        force_echo = event_type in ("echo", "message_echoes")
        items = data.get("messaging")
        if not isinstance(items, list):
            items = [data]
        return [_classify_item(account_id, item, payload, force_echo=force_echo) for item in items]

    if event_type in ("comments", "mentions"):
        sender = data.get("from") or data.get("sender") or {}
        ig_user = str(sender.get("id") or sender.get("username") or "") or None
        cid = data.get("id") or data.get("comment_id")
        return [
            ClassifiedEvent(
                kind="comment",
                account_id=account_id,
                ig_user_id=ig_user,
                text=data.get("text"),
                mid=str(cid) if cid is not None else None,
                at=_parse_ts(data.get("timestamp")),
                raw=payload,
            )
        ]

    return [ClassifiedEvent("unknown", account_id, raw=payload)]


def classify_event(payload: dict[str, Any]) -> ClassifiedEvent:
    """سازگاری با قبل: اولین رویداد طبقه‌بندی‌شده."""
    events = classify_events(payload)
    return events[0] if events else ClassifiedEvent("unknown", raw=payload)


async def record_inbound(session: AsyncSession, ev: ClassifiedEvent) -> None:
    """پیام را در گفتگو ثبت می‌کند.

    ورودی ⇒ باز/تازه‌سازی پنجره‌ی ۲۴ ساعته (direction=in)؛
    echo/پیام خودمان ⇒ فقط آرشیو (direction=out) و پنجره را دست نمی‌زند.
    """
    if ev.kind not in ("inbound_message", "echo_message") or not (ev.account_id and ev.ig_user_id):
        return
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.account_id == ev.account_id,
                Conversation.ig_user_id == ev.ig_user_id,
            )
        )
    ).scalar_one_or_none()
    at = ev.at or utcnow()
    if conv is None:
        conv = Conversation(
            account_id=ev.account_id,
            ig_user_id=ev.ig_user_id,
            state="open",
            # پنجره فقط با پیام ورودی باز می‌شود — echo هرگز
            window_expires_at=(
                at + dt.timedelta(hours=24) if ev.kind == "inbound_message" else None
            ),
        )
        session.add(conv)
        await session.flush()
    elif ev.kind == "inbound_message":
        conv.state = "open"
        conv.window_expires_at = at + dt.timedelta(hours=24)
    session.add(
        Message(
            conversation_id=conv.id,
            direction="in" if ev.kind == "inbound_message" else "out",
            text=ev.text,
            mid=ev.mid,
            sent_at=at,
        )
    )


async def learn_from_seller_echo(
    session: AsyncSession, ev: ClassifiedEvent
) -> dict[str, Any] | None:
    """سیگنال طلایی echo: استخراج قیمت تأییدشده از پاسخ فروشنده و ثبت Evidence (`seller_echo`).

    قانون صفر + ضدِ حلقه‌ی بازخورد:
    - پیام‌های خودکارِ خود ربات (شامل نشانگرهای قالب پاسخ) نادیده گرفته می‌شوند.
    - برای جلوگیری از ثبتِ تکراری، `source_id=ev.mid` یکتا نگه داشته می‌شود.
    - جست‌وجو بدون وجود واژه‌ی محصول/برند یا توکنِ غیرعددی انجام نمی‌شود تا «بله ۵۲۰» به کالای بی‌ربط نخورد.
    """
    if ev.kind != "echo_message" or not (ev.text and ev.text.strip()):
        return None
    if any(marker in ev.text for marker in _BOT_REPLY_MARKERS):
        return None
    if ev.mid:
        dup = (
            await session.execute(
                select(Evidence.id).where(
                    Evidence.source_type == "seller_echo", Evidence.source_id == ev.mid
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            return None

    from peyja.catalog_query import query_catalog
    from peyja.extract.caption import analyze_caption
    from peyja.extract.catalog import find_brand, find_product_name, fold

    parsed = analyze_caption(ev.text)
    cand = parsed.prices.current
    if cand is None or cand.confidence < 0.8 or not cand.value_toman:
        return None

    search_text = ev.text
    has_product_cue = bool(find_brand(ev.text) or find_product_name(ev.text))
    if not has_product_cue and ev.account_id and ev.ig_user_id:
        conv = (
            await session.execute(
                select(Conversation).where(
                    Conversation.account_id == ev.account_id,
                    Conversation.ig_user_id == ev.ig_user_id,
                )
            )
        ).scalar_one_or_none()
        if conv is not None:
            last_in = (
                (
                    await session.execute(
                        select(Message)
                        .where(Message.conversation_id == conv.id, Message.direction == "in")
                        .order_by(Message.id.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            if last_in and last_in.text:
                search_text = f"{last_in.text} {ev.text}"

    # حتماً باید دست‌کم یک توکن غیرعددی/غیرتعارفی یا نام برند/محصول برای ارجاع وجود داشته باشد
    meaningful = [
        t
        for t in re.split(r"\s+", fold(search_text))
        if len(t) >= 2
        and not re.fullmatch(r"[\d۰-۹٠-٩.,/]+", t)
        and t not in _ECHO_NON_PRODUCT_TOKENS
    ]
    if not meaningful and not (find_brand(search_text) or find_product_name(search_text)):
        return None

    matches = await query_catalog(
        session, q=" ".join(meaningful) or search_text, include_rejected=False, limit=3
    )
    if not matches:
        return None

    target_id = int(matches[0]["id"])
    product = (
        await session.execute(select(Product).where(Product.id == target_id))
    ).scalar_one_or_none()
    if product is None:
        return None

    variant = (
        (await session.execute(select(Variant).where(Variant.product_id == product.id)))
        .scalars()
        .first()
    )
    if variant is None:
        variant = Variant(product_id=product.id, options=None)
        session.add(variant)
        await session.flush()

    offer = Offer(
        variant_id=variant.id,
        price_minor=int(cand.value_toman),
        stock_state="in_stock",
        valid_from=utcnow(),
        ttl_hours=24,
        stale=False,
    )
    session.add(offer)
    await session.flush()

    product.status = "confirmed"
    session.add(
        Evidence(
            offer_id=offer.id,
            product_id=product.id,
            source_type="seller_echo",
            source_id=ev.mid,
            method="echo_dm",
            confidence=0.95,
            verified_by=f"seller:{ev.account_id or 'echo'}",
            verified_at=utcnow(),
        )
    )
    _log.info(
        "💎 قیمت از echo فروشنده آموخته شد: product_id=%s ← %s تومان",
        product.id,
        cand.value_toman,
    )
    # حلقه‌ی خودیادگیری: ثبت تجربه‌ی تأییدشده‌ی فروشنده در experience_samples (فقط dev)
    from peyja.learn.engine import record_echo_experience
    from peyja.models import CaptionVersion, RawItem
    from peyja.models import Evidence as EvModel

    ev_src = (
        (await session.execute(select(EvModel).where(EvModel.product_id == product.id).limit(1)))
        .scalars()
        .first()
    )
    cap_txt = product.title_fa or ""
    if ev_src and ev_src.source_id:
        raw_row = (
            (
                await session.execute(
                    select(RawItem).where(RawItem.ig_id == ev_src.source_id).limit(1)
                )
            )
            .scalars()
            .first()
        )
        if raw_row is not None:
            cv = (
                (
                    await session.execute(
                        select(CaptionVersion)
                        .where(CaptionVersion.raw_item_id == raw_row.id)
                        .order_by(CaptionVersion.id.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            if cv and cv.caption_text:
                cap_txt = cv.caption_text
    attrs = product.attributes if isinstance(product.attributes, dict) else {}
    await record_echo_experience(
        session,
        account_id=ev.account_id,
        product_id=product.id,
        caption_text=cap_txt,
        category=product.category,
        brand=attrs.get("brand"),
        product_name=attrs.get("product_name"),
        price_toman=int(cand.value_toman),
    )
    return {"product_id": product.id, "price_toman": int(cand.value_toman)}


_POST_HINT_KEYS = frozenset(
    {
        "id",
        "pk",
        "media_id",
        "post_id",
        "shortcode",
        "code",
        "caption",
        "caption_text",
        "text",
        "media_url",
        "display_url",
        "image_url",
        "thumbnail_url",
        "image_versions2",
        "video_versions",
        "carousel_media",
        "permalink",
        "timestamp",
        "taken_at",
        "media_type",
        "children",
    }
)


def _extract_posts_list(data: Any, depth: int = 0) -> list[dict[str, Any]]:
    """استخراج ایمن آرایه پست‌ها از ساختارهای تودرتوی Sendbox / Graph API (حتی رشته JSON)."""
    if depth > 8 or data is None:
        return []
    if isinstance(data, str):
        stripped = data.strip()
        if stripped.startswith(("{", "[")):
            import json

            try:
                parsed = json.loads(stripped)
            except ValueError:
                return []
            return _extract_posts_list(parsed, depth + 1)
        return []
    if isinstance(data, list):
        posts: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            node_val = item.get("node")
            cand: dict[str, Any] = node_val if isinstance(node_val, dict) else item
            if any(k in cand for k in _POST_HINT_KEYS):
                posts.append(cand)
        return posts
    if isinstance(data, dict):
        for k in (
            "posts",
            "media",
            "items",
            "list",
            "records",
            "feed",
            "timeline",
            "media_items",
            "results",
            "edges",
            "result",
            "response",
            "body",
            "output",
            "payload",
            "data",
        ):
            if k in data and data[k] is not None:
                found = _extract_posts_list(data[k], depth + 1)
                if found:
                    return found
    return []


async def ingest_official_posts_event(
    session: AsyncSession, payload: dict[str, Any]
) -> dict[str, Any] | None:
    """دریافت نتیجه `action.list_posts` از وب‌هوک رسمی و ساخت فوری کاتالوگ بدون نیاز به Data API."""
    ev_type = str(payload.get("event_type", ""))
    if ev_type != "action.list_posts" and str(payload.get("action", "")) != "list_posts":
        return None
    account_id = str(payload.get("account_id") or "")
    data = payload.get("data") or {}
    posts = _extract_posts_list(data) or _extract_posts_list(payload)
    username = str(
        (data.get("username") if isinstance(data, dict) else None) or payload.get("username") or ""
    )
    ig_user_id = (
        str(
            (
                data.get("instagram_user_id") or data.get("user_id")
                if isinstance(data, dict)
                else None
            )
            or payload.get("instagram_user_id")
            or payload.get("user_id")
            or ""
        )
        or None
    )
    if not posts:
        return None

    page: Page | None = None
    if account_id:
        page = (
            await session.execute(select(Page).where(Page.account_id == account_id))
        ).scalar_one_or_none()
    if page is None and username:
        page = (
            await session.execute(select(Page).where(Page.username == username))
        ).scalar_one_or_none()
    if page is None:
        uname = username or f"official_{(account_id or 'page')[:12]}"
        page = Page(
            username=uname, ig_user_id=ig_user_id, source="official", account_id=account_id or None
        )
        session.add(page)
        await session.flush()

    archived = 0
    for idx, raw_post in enumerate(posts):
        if not isinstance(raw_post, dict):
            continue
        ig_id = str(
            raw_post.get("id")
            or raw_post.get("media_id")
            or raw_post.get("post_id")
            or raw_post.get("pk")
            or raw_post.get("shortcode")
            or raw_post.get("code")
            or f"post-{idx}"
        )
        norm = dict(raw_post)
        raw_cap = norm.get("caption")
        if isinstance(raw_cap, dict):
            norm["caption"] = raw_cap.get("text") or ""
        elif "caption" not in norm:
            if isinstance(norm.get("caption_text"), str):
                norm["caption"] = norm["caption_text"]
            elif isinstance(norm.get("text"), str):
                norm["caption"] = norm["text"]
        if "permalink" not in norm and (norm.get("shortcode") or norm.get("code")):
            sc = norm.get("shortcode") or norm.get("code")
            norm["permalink"] = f"https://www.instagram.com/p/{sc}/"
        existing = (
            await session.execute(
                select(RawItem).where(
                    RawItem.page_id == page.id, RawItem.kind == "media", RawItem.ig_id == ig_id
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.raw = norm
            existing.fetched_at = utcnow()
        else:
            session.add(RawItem(page_id=page.id, kind="media", ig_id=ig_id, raw=norm))
        archived += 1
    await session.flush()

    from peyja.extract.pipeline import ExtractionPipeline

    page.last_synced_at = utcnow()
    stats = await ExtractionPipeline(session, ai=None).run_for_page(page.id)
    _log.info("📥 پست‌های رسمی (@%s): %s پست ← %s محصول", page.username, archived, stats["products"])
    return {"page_id": page.id, "username": page.username, "archived": archived, **stats}


def _extract_official_media_urls(raw_post: dict[str, Any]) -> list[str]:
    """استخراج ایمن URL تصاویر/ویدیوی پست رسمی برای آرشیو و تحلیل Qwen-VL."""
    urls: list[str] = []
    for k in ("media_url", "display_url", "image_url", "thumbnail_url"):
        u = raw_post.get(k)
        if isinstance(u, str) and u.startswith(("http://", "https://")):
            urls.append(u)
    children = raw_post.get("children")
    if isinstance(children, dict):
        children = children.get("data") or []
    if isinstance(children, list):
        for ch in children:
            if not isinstance(ch, dict):
                continue
            for k in ("media_url", "display_url", "image_url", "thumbnail_url"):
                u = ch.get(k)
                if isinstance(u, str) and u.startswith(("http://", "https://")):
                    urls.append(u)
    return list(dict.fromkeys(urls))


async def hydrate_and_extract_official_page(
    page_id: int,
    *,
    ai_override: Any | None = None,
    archiver_client: Any | None = None,
) -> dict[str, Any]:
    """پس‌زمینه‌ی همگام‌سازی رسمی: دانلود تصاویر پست‌ها + استخراج چندوجهی با Qwen-VL."""
    from peyja.db import ensure_schema, get_session_factory
    from peyja.extract.pipeline import ExtractionPipeline
    from peyja.ingest.media import MediaArchiver, media_urls_from_raw
    from peyja.provider.llm import OpenAICompatProvider, get_ai_provider

    await ensure_schema()
    factory = get_session_factory()
    archived_files = 0
    ai_prov: Any = ai_override
    close_ai = False
    if ai_prov is None:
        cand = get_ai_provider()
        if isinstance(cand, OpenAICompatProvider):
            h = await cand.health()
            if h.get("ok"):
                ai_prov = cand
                close_ai = True
            else:
                await cand.aclose()
        else:
            ai_prov = cand
            close_ai = hasattr(ai_prov, "aclose")

    try:
        async with factory() as session:
            archiver = MediaArchiver(session, client=archiver_client)
            try:
                raws = (
                    (
                        await session.execute(
                            select(RawItem)
                            .where(RawItem.page_id == page_id, RawItem.kind == "media")
                            .order_by(RawItem.id.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                for raw in raws:
                    existing_mf = (
                        await session.execute(
                            select(MediaFile.id).where(MediaFile.raw_item_id == raw.id).limit(1)
                        )
                    ).scalar_one_or_none()
                    if existing_mf is not None:
                        continue
                    urls = list(
                        dict.fromkeys(
                            _extract_official_media_urls(raw.raw or {})
                            + media_urls_from_raw(raw.raw or {})
                        )
                    )
                    if not urls:
                        continue
                    saved = await archiver.archive_urls(raw, urls, max_per_item=3)
                    archived_files += len(saved)
            finally:
                if archiver_client is None:
                    await archiver.aclose()

            needs_vlm_reprocess = False
            if ai_prov is not None:
                # پست‌هایی که اکنون عکس دارند اما هنوز با VLM تحلیل نشده‌اند (و تأیید دستی نشده‌اند)
                ev_rows = (
                    await session.execute(
                        select(Evidence.source_id, Evidence.method, Product.status)
                        .join(Product, Product.id == Evidence.product_id)
                        .where(Product.page_id == page_id)
                    )
                ).all()
                ev_by_src: dict[str, list[tuple[str, str]]] = {}
                for src, meth, st in ev_rows:
                    if src:
                        ev_by_src.setdefault(str(src), []).append((str(meth or ""), str(st or "")))

                raw_rows = (
                    (
                        await session.execute(
                            select(RawItem).where(
                                RawItem.page_id == page_id, RawItem.kind == "media"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for raw in raw_rows:
                    has_mf = (
                        await session.execute(
                            select(MediaFile.id).where(MediaFile.raw_item_id == raw.id).limit(1)
                        )
                    ).scalar_one_or_none()
                    if has_mf is None:
                        continue
                    src_evs = ev_by_src.get(str(raw.ig_id), [])
                    if not src_evs or (
                        not any(m in ("vlm", "human_review", "echo_dm") for m, _ in src_evs)
                        and all(st == "candidate" for _, st in src_evs)
                    ):
                        needs_vlm_reprocess = True
                        break

            stats = await ExtractionPipeline(session, ai=ai_prov).run_for_page(
                page_id,
                reprocess=needs_vlm_reprocess,
            )
            await session.commit()
            return {
                "page_id": page_id,
                "archived_files": archived_files,
                "used_vlm": ai_prov is not None,
                **stats,
            }
    finally:
        if close_ai and ai_prov is not None and hasattr(ai_prov, "aclose"):
            await ai_prov.aclose()
