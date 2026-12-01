"""طبقه‌بندی رویدادهای وب‌هوک + ثبت پیام‌ها — آماده‌سازی حلقه‌ی رسمی.

echo (پیام خودمان) ≠ پیام ورودی: echo سیگنال «بازخورد فروشنده» است
(قیمتی که فروشنده در چت می‌گوید = قیمت نهایی) و پنجره را باز نمی‌کند.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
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


_IG_URL_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/(?:p|reel|tv)/([A-Za-z0-9_-]{4,40})",
    re.IGNORECASE,
)
_FORWARD_ATTACHMENT_TYPES = frozenset(
    {
        "ig_reel",
        "ig_post",
        "share",
        "media_share",
        "reel",
        "image",
        "video",
        "media",
        "photo",
        "story_mention",
        "story_reply",
        "fallback",
        "template",
        "generic",
    }
)


def _extract_urls_recursive(node: Any, out: list[str]) -> None:
    if isinstance(node, dict):
        for k in (
            "url",
            "image_url",
            "thumbnail_url",
            "media_url",
            "display_url",
            "preview_url",
            "file_url",
        ):
            v = node.get(k)
            if (
                isinstance(v, str)
                and v.startswith(("http://", "https://"))
                and not _IG_URL_RE.match(v)
            ):
                out.append(v)
        for sub_k in ("image_data", "video_data", "payload", "target", "story", "mention"):
            if sub_k in node:
                _extract_urls_recursive(node[sub_k], out)
        for list_k in ("elements", "media_urls", "data"):
            if isinstance(node.get(list_k), list):
                for el in node[list_k]:
                    _extract_urls_recursive(el, out)
    elif (
        isinstance(node, str)
        and node.startswith(("http://", "https://"))
        and not _IG_URL_RE.match(node)
    ):
        out.append(node)


def _collect_ig_links_and_shortcodes(text: str | None) -> tuple[list[str], list[str]]:
    if not text:
        return [], []
    permalinks: list[str] = []
    shortcodes: list[str] = []
    for m in _IG_URL_RE.finditer(text):
        permalinks.append(m.group(0))
        shortcodes.append(m.group(1))
    return list(dict.fromkeys(permalinks)), list(dict.fromkeys(shortcodes))


def _unwrap_maybe_json(val: Any) -> Any:
    if isinstance(val, str) and val.strip().startswith(("{", "[")):
        try:
            return json.loads(val)
        except ValueError:
            return val
    return val


def _iter_conversation_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """استخراج یکپارچه‌ی پیام‌ها از هر ساختار وب‌هوک زنده، /service/actions/logs یا action.conversation*."""
    msgs: list[dict[str, Any]] = []
    data = _unwrap_maybe_json(payload.get("data")) or {}
    if not isinstance(data, dict) and isinstance(payload.get("payload"), dict):
        data = payload["payload"]

    def _collect_list(seq: Any, force_echo: bool = False) -> None:
        if not isinstance(seq, list):
            return
        for it in seq:
            if isinstance(it, dict):
                copy_it = dict(it)
                if force_echo:
                    copy_it.setdefault("_force_echo", True)
                msgs.append(copy_it)

    def _walk_container(container: Any) -> None:
        container = _unwrap_maybe_json(container)
        if isinstance(container, dict):
            if any(
                k in container
                for k in ("message", "attachments", "shares", "text", "reply_to", "story")
            ):
                msgs.append(container)
            for mk in (
                "result",
                "messaging",
                "messages",
                "items",
                "records",
                "list",
                "results",
                "data",
            ):
                sub = _unwrap_maybe_json(container.get(mk))
                if isinstance(sub, dict) and isinstance(sub.get("data"), list):
                    sub = sub["data"]
                if isinstance(sub, list):
                    for entry in sub:
                        if not isinstance(entry, dict):
                            continue
                        if any(
                            k in entry
                            for k in (
                                "message",
                                "attachments",
                                "shares",
                                "text",
                                "reply_to",
                                "story",
                            )
                        ):
                            msgs.append(entry)
                        nested = _unwrap_maybe_json(entry.get("messages"))
                        if isinstance(nested, dict) and isinstance(nested.get("data"), list):
                            _collect_list(nested["data"])
                        elif isinstance(nested, list):
                            _collect_list(nested)
        elif isinstance(container, list):
            for entry in container:
                if isinstance(entry, dict):
                    _walk_container(entry)

    if isinstance(data, dict):
        _collect_list(data.get("messaging"))
        _collect_list(data.get("messages"))
        _collect_list(data.get("echoes"), force_echo=True)
        for container_k in (
            "result",
            "conversations",
            "items",
            "records",
            "list",
            "results",
            "data",
        ):
            if container_k in data:
                _walk_container(data.get(container_k))
        if not msgs and any(
            k in data for k in ("message", "attachments", "shares", "reply_to", "story")
        ):
            msgs.append(data)
    _collect_list(payload.get("messaging"))
    _collect_list(payload.get("messages"))
    for ent in payload.get("entry") or []:
        if isinstance(ent, dict):
            _collect_list(ent.get("messaging"))
    if not msgs and any(k in payload for k in ("message", "sender", "reply_to", "story")):
        msgs.append(payload)
    return msgs


def extract_conversation_ids_from_payload(payload: dict[str, Any]) -> list[str]:
    """استخراج شناسه‌های مکالمات (aWdfZAG0...) از وب‌هوک/لاگ action.conversation_conversations."""
    if not isinstance(payload, dict):
        return []
    ev_type = str(payload.get("event_type") or "")
    action = str(payload.get("action") or "")
    if (
        ev_type
        and "conversation_conversations" not in ev_type
        and action != "conversation_conversations"
        and not (isinstance(payload.get("data"), dict) and "conversations" in payload["data"])
    ):
        return []

    found: list[str] = []
    seen: set[str] = set()

    def _add(cid: Any) -> None:
        if isinstance(cid, str) and len(cid.strip()) >= 2 and cid.strip() not in seen:
            clean_c = cid.strip()
            seen.add(clean_c)
            found.append(clean_c)

    def _scan(node: Any) -> None:
        node = _unwrap_maybe_json(node)
        if isinstance(node, list):
            for el in node:
                if isinstance(el, dict):
                    # شناسه مکالمه در Sendbox معمولاً id همراه updated_time/participants یا thread_id است
                    if "id" in el and any(
                        k in el for k in ("updated_time", "participants", "messages", "thread_id")
                    ):
                        _add(el.get("id"))
                    elif "conversation_id" in el:
                        _add(el.get("conversation_id"))
                    elif "thread_id" in el:
                        _add(el.get("thread_id"))
                    elif "id" in el and "message" not in el and "attachments" not in el:
                        _add(el.get("id"))
        elif isinstance(node, dict):
            for k in ("result", "conversations", "data", "items", "records"):
                if k in node:
                    _scan(node[k])

    _scan(payload.get("data"))
    _scan(payload.get("payload"))
    return found


def normalize_boxapi_log_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    """نرمال‌سازی هر رکورد `GET /service/actions/logs` به پاکت استاندارد وب‌هوک پیجا."""
    if not isinstance(entry, dict):
        return None
    event_id = str(entry.get("event_id") or entry.get("id") or "").strip()
    if not event_id:
        return None
    event_type = str(entry.get("event_type") or "unknown")
    account_id = entry.get("account_id")
    raw_pl = _unwrap_maybe_json(entry.get("payload"))
    if isinstance(raw_pl, dict):
        if "data" in raw_pl and ("event_type" in raw_pl or "event_id" in raw_pl):
            norm = dict(raw_pl)
            norm.setdefault("event_id", event_id)
            norm.setdefault("event_type", event_type)
            if account_id and not norm.get("account_id"):
                norm["account_id"] = account_id
            return norm
        data_obj: Any = raw_pl
    else:
        data_obj = {}
    return {
        "event_id": event_id,
        "event_type": event_type,
        "account_id": account_id,
        "instagram_user_id": entry.get("instagram_user_id"),
        "status": entry.get("status"),
        "data": data_obj,
    }


def extract_forwarded_dm_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """استخراج پست‌ها/ریلزها/استوری‌ها/محصولات فورواردشده از پیام‌های دایرکت و echo فروشنده."""
    raw_msgs = _iter_conversation_messages(payload)
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for msg_idx, item in enumerate(raw_msgs):
        raw_msg = _unwrap_maybe_json(item.get("message"))
        msg: dict[str, Any] = raw_msg if isinstance(raw_msg, dict) else item
        sender = item.get("sender") or item.get("from") or {}
        recipient = item.get("recipient") or {}
        is_echo = bool(
            item.get("_force_echo")
            or msg.get("is_echo")
            or (
                bool(recipient.get("id"))
                and sender.get("id")
                and sender.get("id") == recipient.get("id")
            )
            or str(payload.get("event_type", "")).lower() in ("echo", "message_echoes")
        )
        raw_txt = raw_msg if isinstance(raw_msg, str) else msg.get("text")
        text = str(raw_txt or "").strip()
        # نادیده‌گرفتن پیام‌های خود ربات
        if any(marker in text for marker in _BOT_REPLY_MARKERS):
            continue

        mid = str(msg.get("mid") or msg.get("id") or item.get("id") or f"m{msg_idx}")
        atts_raw: Any = _unwrap_maybe_json(msg.get("attachments") or item.get("attachments") or [])
        if isinstance(atts_raw, dict):
            atts_raw = atts_raw.get("data") or []
        shares_raw: Any = _unwrap_maybe_json(msg.get("shares") or item.get("shares") or [])
        if isinstance(shares_raw, dict):
            shares_raw = shares_raw.get("data") or []

        candidates: list[dict[str, Any]] = []
        if isinstance(atts_raw, list):
            for a_idx, att in enumerate(atts_raw):
                if not isinstance(att, dict):
                    continue
                atype = str(att.get("type") or att.get("mime_type") or "").lower()
                raw_pl = att.get("payload")
                pl: dict[str, Any] = raw_pl if isinstance(raw_pl, dict) else att
                att_text_bits = [
                    str(pl.get(k) or "").strip()
                    for k in ("title", "caption", "description", "subtitle", "name")
                    if pl.get(k)
                ]
                urls: list[str] = []
                _extract_urls_recursive(att, urls)
                link_src = " ".join(
                    str(v)
                    for v in (
                        pl.get("url"),
                        pl.get("permalink"),
                        pl.get("link"),
                        att.get("url"),
                        text,
                    )
                    if isinstance(v, str)
                )
                permalinks, shortcodes = _collect_ig_links_and_shortcodes(link_src)
                if pl.get("shortcode") and str(pl["shortcode"]) not in shortcodes:
                    shortcodes.append(str(pl["shortcode"]))
                media_id = str(
                    pl.get("ig_post_id")
                    or pl.get("reel_video_id")
                    or pl.get("media_id")
                    or pl.get("id")
                    or att.get("id")
                    or ""
                )
                is_cdn_media = any(
                    any(
                        h in u.lower()
                        for h in ("lookaside.fbsbx", "cdninstagram", "scontent", "fbcdn")
                    )
                    for u in urls
                )
                # فیلتر: فقط پیوست اشتراک‌گذاری/مدیا/پست/ریلز یا پیوست دارای محتوای محصول/لینک اینستاگرام/CDN
                is_relevant = (
                    atype in _FORWARD_ATTACHMENT_TYPES
                    or atype.startswith(("image/", "video/"))
                    or bool(shortcodes)
                    or bool(media_id)
                    or is_cdn_media
                    or bool(att_text_bits and (urls or is_echo))
                )
                if not is_relevant:
                    continue
                cap_parts = list(dict.fromkeys([*att_text_bits, *([text] if text else [])]))
                caption = "\n".join(p for p in cap_parts if p).strip()
                sc = shortcodes[0] if shortcodes else None
                permalink = (
                    permalinks[0]
                    if permalinks
                    else (f"https://www.instagram.com/p/{sc}/" if sc else None)
                )
                ig_id = f"fwd:{media_id or sc or mid}:{a_idx}"
                candidates.append(
                    {
                        "ig_id": ig_id,
                        "media_id": media_id or None,
                        "shortcode": sc,
                        "permalink": permalink,
                        "caption": caption,
                        "media_urls": list(dict.fromkeys(urls)),
                        "attachment_type": atype or "share",
                        "is_echo": is_echo,
                        "mid": mid,
                    }
                )

        if isinstance(shares_raw, list):
            for s_idx, sh in enumerate(shares_raw):
                if not isinstance(sh, dict):
                    continue
                link = str(sh.get("link") or "")
                permalinks, shortcodes = _collect_ig_links_and_shortcodes(f"{link} {text}")
                cap_bits = [
                    str(sh.get(k) or "").strip() for k in ("name", "description") if sh.get(k)
                ]
                if text:
                    cap_bits.append(text)
                urls = []
                _extract_urls_recursive(sh, urls)
                sc = shortcodes[0] if shortcodes else None
                sh_id = str(sh.get("id") or sc or mid)
                candidates.append(
                    {
                        "ig_id": f"fwd:{sh_id}:s{s_idx}",
                        "media_id": str(sh.get("id") or "") or None,
                        "shortcode": sc,
                        "permalink": link or (permalinks[0] if permalinks else None),
                        "caption": "\n".join(dict.fromkeys(b for b in cap_bits if b)),
                        "media_urls": list(dict.fromkeys(urls)),
                        "attachment_type": "share",
                        "is_echo": is_echo,
                        "mid": mid,
                    }
                )

        # استوری/پست در reply_to.story یا story.mention (ساختار مستندشده در /docs/instagram/dm/logs/)
        reply_to = msg.get("reply_to") or item.get("reply_to")
        story_node = msg.get("story") or item.get("story")
        story_objs: list[dict[str, Any]] = []
        if isinstance(reply_to, dict) and isinstance(reply_to.get("story"), dict):
            story_objs.append(reply_to["story"])
        if isinstance(story_node, dict):
            for sk in ("mention", "reply_to"):
                if isinstance(story_node.get(sk), dict):
                    story_objs.append(story_node[sk])
            if story_node.get("url") or story_node.get("link"):
                story_objs.append(story_node)
        for st_idx, st_obj in enumerate(story_objs):
            st_url = str(st_obj.get("url") or st_obj.get("link") or "").strip()
            st_id = str(st_obj.get("id") or "").strip()
            if not (st_url or st_id):
                continue
            permalinks, shortcodes = _collect_ig_links_and_shortcodes(f"{st_url} {text}")
            sc = shortcodes[0] if shortcodes else None
            media_urls = [st_url] if st_url.startswith(("http://", "https://")) and not sc else []
            candidates.append(
                {
                    "ig_id": f"fwd:story:{st_id or sc or mid}:{st_idx}",
                    "media_id": st_id or None,
                    "shortcode": sc,
                    "permalink": permalinks[0] if permalinks else None,
                    "caption": text,
                    "media_urls": media_urls,
                    "attachment_type": "story_reply",
                    "is_echo": is_echo,
                    "mid": mid,
                }
            )

        if not candidates and text:
            permalinks, shortcodes = _collect_ig_links_and_shortcodes(text)
            for l_idx, sc in enumerate(shortcodes):
                candidates.append(
                    {
                        "ig_id": f"fwd:{sc}:{mid}:{l_idx}",
                        "media_id": None,
                        "shortcode": sc,
                        "permalink": permalinks[l_idx]
                        if l_idx < len(permalinks)
                        else f"https://www.instagram.com/p/{sc}/",
                        "caption": re.sub(_IG_URL_RE, "", text).strip(),
                        "media_urls": [],
                        "attachment_type": "ig_link",
                        "is_echo": is_echo,
                        "mid": mid,
                    }
                )

        for cand in candidates:
            if cand["ig_id"] not in seen_ids:
                seen_ids.add(cand["ig_id"])
                out.append(cand)
    return out


async def ingest_forwarded_dm_events(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    page_id: int | None = None,
    enrich_data_api: bool = True,
) -> dict[str, Any] | None:
    """تبدیل پست‌ها و اشتراک‌های فورواردشده در دایرکت به RawItem(kind='dm_forward') و استخراج کاتالوگ."""
    forwarded = extract_forwarded_dm_items(payload)
    if not forwarded:
        return None

    account_id = str(payload.get("account_id") or "")
    data = payload.get("data") or {}
    username = str(
        (data.get("username") if isinstance(data, dict) else None) or payload.get("username") or ""
    )

    page: Page | None = None
    if page_id is not None:
        page = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
    if page is None and account_id:
        page = (
            await session.execute(select(Page).where(Page.account_id == account_id))
        ).scalar_one_or_none()
    if page is None and username:
        page = (
            await session.execute(select(Page).where(Page.username == username))
        ).scalar_one_or_none()
    if page is None:
        uname = username or f"official_{(account_id or 'page')[:12]}"
        page = Page(username=uname, source="official", account_id=account_id or None)
        session.add(page)
        await session.flush()

    # تکمیل خودکار کپشن/عکس پست‌های فورواردشده با Data API اگر فقط لینک/shortcode آمده باشد
    if enrich_data_api:
        from peyja.config import get_settings

        settings = get_settings()
        if settings.boxapi_data_token:
            from peyja.provider.boxapi_data import BoxApiDataProvider

            prov = BoxApiDataProvider()
            try:
                for fwd in forwarded:
                    if fwd.get("caption") and fwd.get("media_urls"):
                        continue
                    ig_m = None
                    try:
                        if fwd.get("shortcode"):
                            ig_m = await prov.get_media_by_shortcode(str(fwd["shortcode"]))
                        elif fwd.get("media_id"):
                            ig_m = await prov.get_media_by_id(str(fwd["media_id"]))
                    except Exception as exc:
                        _log.debug("تکمیل Data API برای فوروارد ناموفق بود: %s", exc)
                    if ig_m is not None:
                        if ig_m.caption and ig_m.caption not in str(fwd.get("caption") or ""):
                            fwd["caption"] = "\n".join(
                                p for p in (fwd.get("caption"), ig_m.caption) if p
                            ).strip()
                        if ig_m.media_urls:
                            fwd["media_urls"] = list(
                                dict.fromkeys([*(fwd.get("media_urls") or []), *ig_m.media_urls])
                            )
                        if ig_m.permalink and not fwd.get("permalink"):
                            fwd["permalink"] = ig_m.permalink
            finally:
                await prov.aclose()

    archived = 0
    for fwd in forwarded:
        norm = {
            "caption": fwd.get("caption") or "",
            "media_urls": fwd.get("media_urls") or [],
            "permalink": fwd.get("permalink"),
            "shortcode": fwd.get("shortcode"),
            "media_id": fwd.get("media_id"),
            "attachment_type": fwd.get("attachment_type"),
            "is_echo": bool(fwd.get("is_echo")),
            "source": "dm_forward",
            "mid": fwd.get("mid"),
        }
        existing = (
            await session.execute(
                select(RawItem).where(
                    RawItem.page_id == page.id,
                    RawItem.kind == "dm_forward",
                    RawItem.ig_id == fwd["ig_id"],
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            old_raw = existing.raw if isinstance(existing.raw, dict) else {}
            if not norm["caption"] and old_raw.get("caption"):
                norm["caption"] = old_raw["caption"]
            if not norm["media_urls"] and old_raw.get("media_urls"):
                norm["media_urls"] = old_raw["media_urls"]
            existing.raw = norm
            existing.fetched_at = utcnow()
        else:
            session.add(RawItem(page_id=page.id, kind="dm_forward", ig_id=fwd["ig_id"], raw=norm))
        archived += 1
    await session.flush()

    from peyja.extract.pipeline import ExtractionPipeline

    page.last_synced_at = utcnow()
    stats = await ExtractionPipeline(session, ai=None).run_for_page(page.id)
    _log.info(
        "📨 فورواردهای دایرکت (@%s): %s آیتم ← %s محصول",
        page.username,
        archived,
        stats.get("products", 0),
    )
    return {"page_id": page.id, "username": page.username, "forwarded": archived, **stats}


async def dispatch_conversation_message_fetches(
    account_id: str,
    conversation_ids: list[str],
    *,
    max_threads: int = 15,
    provider_override: Any | None = None,
) -> dict[str, Any]:
    """درخواست دریافت پیام‌های مکالمات از BoxAPI Official برای کشف پست‌های فورواردشده."""
    from peyja.config import get_settings
    from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError

    settings = get_settings()
    out: dict[str, Any] = {
        "requested_threads": 0,
        "conversation_ids": [],
        "errors": [],
    }
    clean_ids = [cid for cid in dict.fromkeys(conversation_ids) if cid][: max(1, max_threads)]
    if not clean_ids or not account_id:
        return out
    if provider_override is None and not settings.boxapi_api_key:
        return out

    prov = provider_override or BoxApiOfficialProvider()
    try:
        for cid in clean_ids:
            try:
                await prov.get_conversation_messages(account_id, cid)
                out["requested_threads"] += 1
                out["conversation_ids"].append(cid)
            except OfficialApiError as exc:
                err_s = str(exc)
                out["errors"].append({"conversation_id": cid, "error": err_s[:180]})
                # اگر سرور خودِ اکشن را پشتیبانی نکند بقیه تردها را متوقف می‌کنیم
                if "[404]" in err_s or "Unknown action" in err_s:
                    out["unsupported_action"] = "conversation_messages"
                    break
    finally:
        if provider_override is None:
            await prov.aclose()
    return out


async def sync_official_logs_and_conversations(
    session: AsyncSession,
    page_id: int | None = None,
    *,
    account_id: str | None = None,
    request_remote: bool = True,
    max_log_pages: int = 3,
    max_threads: int = 15,
    poll_wait_sec: float = 1.5,
    provider_override: Any | None = None,
) -> dict[str, Any]:
    """همگام‌سازی کامل لاگ‌های BoxAPI (`GET /service/actions/logs`) + مکالمات + فورواردها.

    - تاریخچه رویدادها/وب‌هوک‌های ثبت‌شده در Sendbox را می‌کشد (حتی اگر وب‌هوک cPanel از دست رفته باشد).
    - شناسه‌های مکالمات `action.conversation_conversations` را استخراج و برای دریافت پیام‌ها درخواست می‌فرستد.
    - همه وب‌هوک‌های `list_posts` و `messaging` / `message_echoes` / `conversation*` را بازپخش می‌کند.
    """
    from sqlalchemy import or_

    from peyja.config import get_settings
    from peyja.models import WebhookEvent
    from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError

    settings = get_settings()
    pg: Page | None = None
    if page_id is not None:
        pg = (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none()
    if pg is None:
        pg = (
            (
                await session.execute(
                    select(Page)
                    .where(Page.account_id.is_not(None))
                    .order_by(Page.id.asc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
    acc_id = (account_id or (str(pg.account_id) if (pg and pg.account_id) else "")).strip()

    summary: dict[str, Any] = {
        "logs_fetched": 0,
        "logs_stored": 0,
        "conversations_discovered": 0,
        "threads_requested": 0,
        "list_posts_replayed": 0,
        "forwarded_webhooks_replayed": 0,
        "forwarded_items": 0,
        "errors": [],
    }

    prov = provider_override or (BoxApiOfficialProvider() if settings.boxapi_api_key else None)
    try:

        async def _pull_logs() -> int:
            if prov is None:
                return 0
            stored_now = 0
            for pno in range(1, max(1, max_log_pages) + 1):
                try:
                    rows = await prov.get_logs(page=pno)
                except OfficialApiError as exc:
                    summary["errors"].append(f"logs_page_{pno}: {str(exc)[:160]}")
                    break
                if not rows:
                    break
                summary["logs_fetched"] += len(rows)
                page_new = 0
                for entry in rows:
                    norm = normalize_boxapi_log_entry(entry)
                    if norm is None:
                        continue
                    norm_acc = str(norm.get("account_id") or "")
                    if acc_id and norm_acc and norm_acc != acc_id:
                        continue
                    ev_id = str(norm["event_id"])
                    exists = (
                        await session.execute(
                            select(WebhookEvent.id).where(WebhookEvent.event_id == ev_id).limit(1)
                        )
                    ).scalar_one_or_none()
                    if exists is not None:
                        continue
                    session.add(
                        WebhookEvent(
                            event_id=ev_id,
                            account_id=norm.get("account_id"),
                            event_type=str(norm.get("event_type") or "unknown"),
                            payload=norm,
                            received_at=utcnow(),
                            processed_at=utcnow(),
                        )
                    )
                    stored_now += 1
                    page_new += 1
                if page_new == 0 and len(rows) < 20:
                    break
            await session.flush()
            return stored_now

        summary["logs_stored"] += await _pull_logs()

        # استخراج همه شناسه‌های مکالمه موجود از وب‌هوک‌ها (قدیمی + تازه‌وارد)
        wh_stmt = select(WebhookEvent).where(
            or_(
                WebhookEvent.event_type == "action.list_posts",
                WebhookEvent.event_id.like("action_list_posts%"),
                WebhookEvent.event_type.like("action.conversation%"),
                WebhookEvent.event_type.in_(
                    ("messaging", "message", "message_echoes", "echo", "messages")
                ),
            )
        )
        if acc_id:
            wh_stmt = wh_stmt.where(
                or_(WebhookEvent.account_id == acc_id, WebhookEvent.account_id.is_(None))
            )
        wh_rows = (await session.execute(wh_stmt.order_by(WebhookEvent.id.asc()))).scalars().all()

        conv_ids: list[str] = []
        for wh in wh_rows:
            if isinstance(wh.payload, dict):
                conv_ids.extend(extract_conversation_ids_from_payload(wh.payload))
        conv_ids = list(dict.fromkeys(conv_ids))

        if request_remote and prov is not None and acc_id:
            remote_triggered = False
            try:
                await prov.get_conversations(acc_id)
                remote_triggered = True
            except OfficialApiError as exc:
                summary["errors"].append(f"get_conversations: {str(exc)[:160]}")
            try:
                await prov.list_posts(acc_id)
                remote_triggered = True
            except OfficialApiError as exc:
                summary["errors"].append(f"list_posts: {str(exc)[:160]}")

            if conv_ids:
                disp = await dispatch_conversation_message_fetches(
                    acc_id, conv_ids, max_threads=max_threads, provider_override=prov
                )
                summary["threads_requested"] = disp["requested_threads"]
                if disp["errors"]:
                    summary["errors"].extend(e["error"] for e in disp["errors"][:3])
                if disp.get("unsupported_action"):
                    summary["unsupported_action"] = disp["unsupported_action"]
                remote_triggered = remote_triggered or disp["requested_threads"] > 0

            if remote_triggered and poll_wait_sec > 0:
                await asyncio.sleep(poll_wait_sec)
                summary["logs_stored"] += await _pull_logs()
                # اگر تازه لیست مکالمات از Sendbox برگشته ولی قبلاً نداشتیم، پیام‌هایشان را هم درخواست کنیم
                if not conv_ids:
                    wh_rows_2 = (
                        (await session.execute(wh_stmt.order_by(WebhookEvent.id.asc())))
                        .scalars()
                        .all()
                    )
                    for wh in wh_rows_2:
                        if isinstance(wh.payload, dict):
                            conv_ids.extend(extract_conversation_ids_from_payload(wh.payload))
                    conv_ids = list(dict.fromkeys(conv_ids))
                    if conv_ids:
                        disp2 = await dispatch_conversation_message_fetches(
                            acc_id, conv_ids, max_threads=max_threads, provider_override=prov
                        )
                        summary["threads_requested"] += disp2["requested_threads"]
                        if disp2["requested_threads"] > 0 and poll_wait_sec > 0:
                            await asyncio.sleep(poll_wait_sec)
                            summary["logs_stored"] += await _pull_logs()

        summary["conversations_discovered"] = len(conv_ids)

        # بازپخش کامل تمام وب‌هوک‌ها و لاگ‌های ذخیره‌شده
        wh_final = (await session.execute(wh_stmt.order_by(WebhookEvent.id.asc()))).scalars().all()
        for wh in wh_final:
            if not isinstance(wh.payload, dict):
                continue
            is_posts = (
                wh.event_type == "action.list_posts"
                or str(wh.payload.get("action", "")) == "list_posts"
            )
            if is_posts:
                res = await ingest_official_posts_event(session, wh.payload)
                if res is not None:
                    summary["list_posts_replayed"] += 1
            else:
                fwd = await ingest_forwarded_dm_events(
                    session, wh.payload, page_id=pg.id if pg else page_id
                )
                if fwd is not None:
                    summary["forwarded_webhooks_replayed"] += 1
                    summary["forwarded_items"] += int(fwd.get("forwarded") or 0)
    finally:
        if provider_override is None and prov is not None:
            await prov.aclose()

    return summary


async def hydrate_and_extract_official_page(
    page_id: int,
    *,
    ai_override: Any | None = None,
    archiver_client: Any | None = None,
) -> dict[str, Any]:
    """پس‌زمینه‌ی همگام‌سازی رسمی: دانلود تصاویر/ویدیوهای پست‌ها و فورواردها + استخراج چندوجهی با Qwen-VL."""
    from peyja.db import ensure_schema, get_session_factory
    from peyja.extract.pipeline import ExtractionPipeline
    from peyja.ingest.media import MediaArchiver, media_urls_from_raw, video_urls_from_raw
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
                            .where(
                                RawItem.page_id == page_id,
                                RawItem.kind.in_(("media", "dm_forward")),
                            )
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
                            + video_urls_from_raw(raw.raw or {})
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
                # پست‌ها و فورواردهایی که مدیا دارند یا هنوز محصولی/Evidence معتبری نساخته‌اند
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
                                RawItem.page_id == page_id,
                                RawItem.kind.in_(("media", "dm_forward")),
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
                    src_evs = ev_by_src.get(str(raw.ig_id), [])
                    if has_mf is None and raw.kind != "dm_forward":
                        continue
                    if not src_evs or (
                        not any(
                            m in ("vlm", "vlm+frames", "human_review", "echo_dm")
                            for m, _ in src_evs
                        )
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
