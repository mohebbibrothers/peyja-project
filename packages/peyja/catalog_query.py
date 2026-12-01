"""لایه‌ی پرس‌وجوی کاتالوگ + پاسخ‌گوی DM مدرک‌محور (قانون صفر: استخراج‌شده ≠ تأییدشده).

مسیر واحد بین:
- API عامل‌محور (`GET /api/catalog` و `GET /catalog`)
- خروجیِ CLI (`peyja catalog-export`)
- دستیارِ پاسخ به مشتری (`answer_product_query` — بدون توهم و فقط با اتکا به Evidence)
"""

from __future__ import annotations

import datetime as dt
import html
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.extract.catalog import canonical_brand, find_brand, fold
from peyja.models import (
    CaptionVersion,
    Evidence,
    ExperienceSample,
    InventoryReservation,
    LexiconCandidate,
    Offer,
    Page,
    Product,
    RawItem,
    Variant,
    utcnow,
)

_QUERY_STOP = {
    "سلام",
    "وقت",
    "بخیر",
    "قیمت",
    "چنده",
    "چند",
    "موجود",
    "موجوده",
    "دارید",
    "دارین",
    "داره",
    "هست",
    "این",
    "اینو",
    "لطفا",
    "لطفاً",
    "تومان",
    "تومن",
    "محصول",
    "رو",
    "را",
    "از",
    "میخوام",
    "میخواستم",
    "شما",
}

_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ضدافتاب": ("ضد افتاب",),
    "ضدآفتاب": ("ضد افتاب",),
    "رژلب": ("رژ لب",),
    "خطچشم": ("خط چشم",),
    "بادی": ("اسپری", "بادی اسپلش"),
    "اسپری": ("بادی اسپلش",),
    "ادوکلن": ("ادکلن", "عطر"),
    "پرفیوم": ("ادوپرفیوم", "عطر"),
}


def _levenshtein_le1(a: str, b: str) -> bool:
    """بررسی سریع فاصله‌ی ویرایشی ≤ ۱ برای تحمل غلط املایی مشتری (C10)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1 or min(la, lb) < 4:
        return False
    if la == lb:
        diffs = sum(1 for x, y in zip(a, b, strict=True) if x != y)
        return diffs <= 1
    shorter, longer = (a, b) if la < lb else (b, a)
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def is_offer_stale(offer: Offer) -> bool:
    """محاسبه‌ی تازگی واقعی پیشنهاد قیمت/موجودی بر اساس TTL (قانون صفر: TTL=24h/6h)."""
    if offer.stale:
        return True
    if offer.valid_from is None or not offer.ttl_hours or offer.ttl_hours <= 0:
        return False
    vf = (
        offer.valid_from
        if offer.valid_from.tzinfo is not None
        else offer.valid_from.replace(tzinfo=dt.UTC)
    )
    return utcnow() > vf + dt.timedelta(hours=int(offer.ttl_hours))


def _token_hits(token: str, searchable: str) -> float:
    """تطبیق مرزداری‌شده با امتیاز (۱٫۰ دقیق / ۰٫۸ مترادف / ۰٫۶۵ غلط تایپی فاصله-۱)."""
    if re.search(
        rf"(?<![a-z\u0600-\u06ff]){re.escape(token)}(?:هایی|های|ها|ی|ه)?(?![a-z\u0600-\u06ff])",
        searchable,
    ):
        return 1.0
    for syn in _QUERY_SYNONYMS.get(token, ()):
        if re.search(
            rf"(?<![a-z\u0600-\u06ff]){re.escape(fold(syn))}(?:هایی|های|ها|ی|ه)?(?![a-z\u0600-\u06ff])",
            searchable,
        ):
            return 0.85
    if len(token) >= 4:
        words = [w for w in re.split(r"\s+", searchable) if len(w) >= 4]
        if any(_levenshtein_le1(token, w) for w in words):
            return 0.65
    return 0.0


def _extract_query_brand(q: str) -> str | None:
    """استخراج برند حتی از درون جمله‌ی گفتگویی مثل «ضدآفتاب گارنیر دارید؟»."""
    if not q:
        return None
    direct = find_brand(q)
    if direct:
        return direct
    toks = [t for t in re.split(r"\s+", fold(q)) if len(t) >= 2 and t not in _QUERY_STOP]
    for size in (2, 1):
        for i in range(len(toks) - size + 1):
            span = " ".join(toks[i : i + size])
            cb = canonical_brand(span)
            if cb != span:
                return cb
    return None


async def query_catalog(
    session: AsyncSession,
    *,
    q: str = "",
    category: str | None = None,
    confirmed_only: bool = False,
    include_rejected: bool = True,
    product_id: int | None = None,
    page_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """دریافت کاتالوگ ساختاریافته همراه با وضعیت تأیید، رتبه‌بندی انطباق و مدارک (Evidence)."""
    stmt = select(Product, Page.username).join(Page, Page.id == Product.page_id, isouter=True)
    if product_id is not None:
        stmt = stmt.where(Product.id == product_id)
    if page_id is not None:
        stmt = stmt.where(Product.page_id == page_id)
    if category:
        stmt = stmt.where(Product.category == category)
    if confirmed_only:
        stmt = stmt.where(Product.status == "confirmed")
    elif not include_rejected:
        stmt = stmt.where(Product.status != "rejected")
    stmt = stmt.order_by(Product.id.desc())

    rows = (await session.execute(stmt)).all()
    q_norm = fold(q).strip()
    q_brand = _extract_query_brand(q) if q else None
    q_tokens = [t for t in re.split(r"\s+", q_norm) if len(t) >= 2 and t not in _QUERY_STOP]

    scored_items: list[tuple[tuple[float, int, int, float, int], dict[str, Any]]] = []
    for product, username in rows:
        attrs = dict(product.attributes or {})
        searchable = fold(
            " ".join(
                str(x or "")
                for x in (
                    product.title_fa,
                    attrs.get("product_name"),
                    attrs.get("brand"),
                    product.category,
                    " ".join(attrs.get("colors") or []),
                    " ".join(attrs.get("shades") or []),
                )
            )
        )
        prod_brand = str(attrs.get("brand") or "")
        brand_hit = bool(
            q_brand
            and prod_brand
            and (
                fold(prod_brand) == fold(q_brand)
                or fold(canonical_brand(prod_brand) or "") == fold(q_brand)
            )
        )
        tok_score = sum(_token_hits(tok, searchable) for tok in q_tokens)
        if q_tokens and not brand_hit and tok_score == 0:
            continue
        match_score = (2.0 if brand_hit else 0.0) + tok_score

        variants = (
            (await session.execute(select(Variant).where(Variant.product_id == product.id)))
            .scalars()
            .all()
        )
        offers_out: list[dict[str, Any]] = []
        ev_out: list[dict[str, Any]] = []
        best_price: int | None = None
        best_stock = "unknown"
        best_conf = 0.0

        for var in variants:
            offers = (
                (
                    await session.execute(
                        select(Offer).where(Offer.variant_id == var.id).order_by(Offer.id.desc())
                    )
                )
                .scalars()
                .all()
            )
            for off in offers:
                stale_now = is_offer_stale(off)
                if best_price is None and off.price_minor:
                    best_price = off.price_minor
                if best_stock == "unknown" and off.stock_state:
                    best_stock = off.stock_state
                offers_out.append(
                    {
                        "offer_id": off.id,
                        "variant_id": var.id,
                        "price_toman": off.price_minor,
                        "stock_state": off.stock_state,
                        "ttl_hours": off.ttl_hours,
                        "stale": stale_now,
                        "needs_confirmation": stale_now,
                    }
                )
                evs = (
                    (await session.execute(select(Evidence).where(Evidence.offer_id == off.id)))
                    .scalars()
                    .all()
                )
                for ev in evs:
                    best_conf = max(best_conf, float(ev.confidence or 0.0))
                    ev_out.append(
                        {
                            "source_type": ev.source_type,
                            "source_id": ev.source_id,
                            "method": ev.method,
                            "confidence": ev.confidence,
                            "verified_by": ev.verified_by,
                        }
                    )

        any_fresh = any(not o["stale"] for o in offers_out) if offers_out else False
        eff_stale = bool(offers_out) and not any_fresh
        primary_var = variants[0] if variants else None
        primary_variant_id = primary_var.id if primary_var else None
        on_hand = primary_var.on_hand if primary_var is not None else None
        reserved_qty = 0
        if primary_variant_id is not None:
            rsv_rows = (
                (
                    await session.execute(
                        select(InventoryReservation).where(
                            InventoryReservation.variant_id == primary_variant_id,
                            InventoryReservation.status == "active",
                        )
                    )
                )
                .scalars()
                .all()
            )
            now_utc = utcnow()
            for rr in rsv_rows:
                exp = (
                    rr.expires_at
                    if rr.expires_at.tzinfo is not None
                    else rr.expires_at.replace(tzinfo=dt.UTC)
                )
                if exp > now_utc:
                    reserved_qty += int(rr.quantity)
        item = {
            "id": product.id,
            "page_id": product.page_id,
            "variant_id": primary_variant_id,
            "seller": username,
            "title_fa": product.title_fa,
            "product_name": attrs.get("product_name"),
            "brand": attrs.get("brand"),
            "category": product.category,
            "colors": attrs.get("colors") or [],
            "shades": attrs.get("shades") or [],
            "sizes": attrs.get("sizes") or [],
            "status": product.status,
            "verified": product.status == "confirmed",
            "price_toman": best_price,
            "stock_state": best_stock,
            "on_hand": on_hand,
            "reserved_qty": reserved_qty,
            "stale": eff_stale,
            "needs_confirmation": eff_stale,
            "confidence": round(best_conf, 3),
            "offers": offers_out,
            "evidence": ev_out,
        }
        rank_key = (
            match_score if q_tokens else 0,
            1 if product.status == "confirmed" else 0,
            1 if best_price else 0,
            best_conf,
            product.id,
        )
        scored_items.append((rank_key, item))

    if q_tokens:
        scored_items.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored_items[:limit]]


async def review_catalog_product(
    session: AsyncSession,
    product_id: int,
    *,
    action: str,
    price_toman: int | None = None,
    category: str | None = None,
    on_hand: int | None = None,
    reviewer: str = "seller",
) -> dict[str, Any] | None:
    """تأیید یا رد انسانی یک محصول در کاتالوگ با ثبت کامل Evidence (قانون صفر)."""
    product = (
        await session.execute(select(Product).where(Product.id == product_id))
    ).scalar_one_or_none()
    if product is None:
        return None
    if action not in ("confirm", "reject"):
        raise ValueError(f"اکشن نامعتبر: {action}")

    if category:
        product.category = category
    product.status = "confirmed" if action == "confirm" else "rejected"

    variant = (
        (await session.execute(select(Variant).where(Variant.product_id == product.id)))
        .scalars()
        .first()
    )
    if variant is None:
        variant = Variant(product_id=product.id, options=None, on_hand=on_hand)
        session.add(variant)
        await session.flush()
    elif on_hand is not None:
        variant.on_hand = max(0, int(on_hand))
        variant.version = int(variant.version or 1) + 1

    offer_id: int | None = None
    if action == "confirm" and price_toman is not None and price_toman > 0:
        offer = Offer(
            variant_id=variant.id,
            price_minor=int(price_toman),
            stock_state="out_of_stock" if on_hand == 0 else "in_stock",
            valid_from=utcnow(),
            ttl_hours=24,
            stale=False,
        )
        session.add(offer)
        await session.flush()
        offer_id = offer.id
    else:
        existing_offer = (
            (
                await session.execute(
                    select(Offer).where(Offer.variant_id == variant.id).order_by(Offer.id.desc())
                )
            )
            .scalars()
            .first()
        )
        if existing_offer is not None:
            if action == "confirm":
                existing_offer.valid_from = utcnow()
                existing_offer.stale = False
                if on_hand == 0:
                    existing_offer.stock_state = "out_of_stock"
            offer_id = existing_offer.id

    session.add(
        Evidence(
            offer_id=offer_id,
            product_id=product.id,
            source_type="seller_echo",
            source_id=f"review:{product.id}",
            method="human_review",
            confidence=1.0 if action == "confirm" else 0.0,
            verified_by=reviewer,
            verified_at=utcnow(),
        )
    )
    if action == "confirm":
        # ثبت تجربه‌ی واقعیِ تأییدشده توسط فروشنده در حافظه‌ی self-learning (فقط split=dev)
        ev_orig = (
            (
                await session.execute(
                    select(Evidence)
                    .where(Evidence.product_id == product.id, Evidence.method != "human_review")
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        cap_txt = product.title_fa or ""
        if ev_orig and ev_orig.source_id:
            raw_row = (
                (
                    await session.execute(
                        select(RawItem).where(RawItem.ig_id == ev_orig.source_id).limit(1)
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
        attrs = dict(product.attributes or {})
        eff_price = price_toman
        if eff_price is None and offer_id is not None:
            off_row = (
                await session.execute(select(Offer).where(Offer.id == offer_id))
            ).scalar_one_or_none()
            if off_row is not None:
                eff_price = off_row.price_minor
        if cap_txt.strip():
            session.add(
                ExperienceSample(
                    source="active_verified",
                    split="dev",
                    account_id=str(product.page_id),
                    product_id=product.id,
                    caption_text=cap_txt,
                    category=product.category,
                    truth={
                        "category": product.category,
                        "brand": attrs.get("brand"),
                        "product_name": attrs.get("product_name"),
                        "price_toman": eff_price,
                        "stock_state": "in_stock" if eff_price else "unknown",
                    },
                    confidence=1.0,
                )
            )
    await session.flush()
    items = await query_catalog(session, product_id=product.id, limit=1)
    if items:
        return items[0]
    return {"id": product.id, "status": product.status, "verified": product.status == "confirmed"}


async def bulk_verify_catalog(
    session: AsyncSession,
    page_id: int,
    decisions: list[dict[str, Any]],
    *,
    reviewer: str = "seller_cockpit",
) -> dict[str, Any]:
    """تأیید، رد یا اصلاح دسته‌جمعی قیمت و موجودی محصولات فقط برای همان فروشنده (ایزوله‌سازی مستاجر)."""
    updated_items: list[dict[str, Any]] = []
    skipped_ids: list[int] = []
    for d in decisions:
        pid = int(d["product_id"])
        prod = (
            await session.execute(
                select(Product).where(Product.id == pid, Product.page_id == page_id)
            )
        ).scalar_one_or_none()
        if prod is None:
            skipped_ids.append(pid)
            continue
        item = await review_catalog_product(
            session,
            pid,
            action=str(d.get("action") or "confirm"),
            price_toman=int(d["price_toman"]) if d.get("price_toman") is not None else None,
            category=str(d["category"]) if d.get("category") else None,
            on_hand=int(d["on_hand"]) if d.get("on_hand") is not None else None,
            reviewer=reviewer,
        )
        if item is not None:
            updated_items.append(item)
    return {
        "page_id": page_id,
        "updated_count": len(updated_items),
        "skipped_ids": skipped_ids,
        "items": updated_items,
    }


async def lookup_products_by_media_id(
    session: AsyncSession, media_id: str, *, include_rejected: bool = False
) -> list[dict[str, Any]]:
    """پیدا کردن دقیق محصولاتِ متعلق به یک پستِ اینستاگرامی از روی `media_id`."""
    if not media_id:
        return []
    ev_pids = (
        (
            await session.execute(
                select(Evidence.product_id)
                .where(Evidence.source_id == str(media_id), Evidence.product_id.is_not(None))
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    target_ids = {int(pid) for pid in ev_pids if pid is not None}
    if not target_ids:
        return []
    catalog = await query_catalog(session, include_rejected=include_rejected, limit=500)
    return [it for it in catalog if int(it["id"]) in target_ids]


async def answer_product_query(
    session: AsyncSession, query_text: str, *, media_id: str | None = None
) -> dict[str, Any]:
    """تولید پیش‌نویس پاسخ DM/کامنت با اتکا به کاتالوگ، `media_id` پست و قانون صفر."""
    matches: list[dict[str, Any]] = []
    if media_id:
        post_items = await lookup_products_by_media_id(session, media_id)
        if post_items:
            q_toks = [
                t
                for t in re.split(r"\s+", fold(query_text))
                if len(t) >= 2 and t not in _QUERY_STOP
            ]
            if q_toks and len(post_items) > 1:
                scored = sorted(
                    post_items,
                    key=lambda it: sum(
                        _token_hits(
                            tok,
                            fold(f"{it.get('title_fa') or ''} {it.get('brand') or ''}"),
                        )
                        for tok in q_toks
                    ),
                    reverse=True,
                )
                matches = scored[:5]
            else:
                matches = post_items[:5]
    if not matches:
        matches = await query_catalog(session, q=query_text, include_rejected=False, limit=5)
    if not matches:
        return {"matched": False, "items": [], "reply_text": None}

    top = matches[0]
    name = top["title_fa"] or top["product_name"] or "محصول"
    if top["verified"] and top["price_toman"] and not top.get("stale"):
        reply = f"سلام 🌸 درباره‌ی «{name}»: قیمت تأییدشده‌ی ثبت‌شده {top['price_toman']:,} تومان است."
        extras = [
            f"«{m['title_fa'] or m['product_name']}» ({m['price_toman']:,} تومان)"
            for m in matches[1:3]
            if m.get("verified")
            and m.get("price_toman")
            and not m.get("stale")
            and m.get("id") != top.get("id")
        ]
        if extras:
            reply += " گزینه‌های مشابه موجود: " + " و ".join(extras) + "."
    elif top["verified"] and top["price_toman"] and top.get("stale"):
        reply = (
            f"سلام 🌸 برای «{name}» آخرین قیمت ثبت‌شده نیاز به تأیید تازگی دارد؛ "
            "فروشنده تا لحظاتی دیگر موجودی و قیمت روز را تأیید می‌کند."
        )
    elif top["stock_state"] == "on_request":
        reply = (
            f"سلام 🌸 برای «{name}» قیمت به‌صورت استعلامی ثبت شده؛ "
            "همکاران ما همین الان قیمت روز و موجودی دقیق را برایتان ارسال می‌کنند."
        )
    else:
        reply = (
            f"سلام 🌸 پیام شما درباره‌ی «{name}» ثبت شد؛ "
            "چون قیمت/موجودی این کالا در انتظار تأیید نهایی فروشنده است، به‌زودی دقیق پاسخ می‌دهیم."
        )
    return {"matched": True, "items": matches, "reply_text": reply}


async def collect_catalog_price_alerts(
    session: AsyncSession, *, page_id: int | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """استخراج هشدارهای تغییر/افت قیمت از نسخه‌های کپشن (دارایی هوش رقابتی فروشنده)."""
    from peyja.extract.price_history import detect_price_changes

    stmt = select(RawItem, Page.username).join(Page, Page.id == RawItem.page_id)
    if page_id is not None:
        stmt = stmt.where(RawItem.page_id == page_id)
    items = (await session.execute(stmt)).all()
    alerts: list[dict[str, Any]] = []
    for raw_item, seller in items:
        versions = (
            (
                await session.execute(
                    select(CaptionVersion)
                    .where(CaptionVersion.raw_item_id == raw_item.id)
                    .order_by(CaptionVersion.captured_at.asc(), CaptionVersion.id.asc())
                )
            )
            .scalars()
            .all()
        )
        if len(versions) < 2:
            continue
        changes = detect_price_changes([(v.captured_at, v.caption_text) for v in versions])
        for ch in changes:
            if ch.kind == "first_seen":
                continue
            alerts.append(
                {
                    "ig_id": raw_item.ig_id,
                    "seller": seller,
                    "kind": ch.kind,
                    "old_price_toman": ch.old_price,
                    "new_price_toman": ch.new_price,
                    "delta_pct": ch.delta_pct,
                    "at": ch.at.isoformat(),
                }
            )
    alerts.sort(key=lambda a: str(a["at"]), reverse=True)
    return alerts[:limit]


async def get_learning_stats(session: AsyncSession) -> dict[str, Any]:
    """خلاصه‌ی زنده‌ی خودیادگیریِ بسته‌حلقه، کاندیدهای OOV و سلامت کاتالوگ."""
    exps = (await session.execute(select(ExperienceSample))).scalars().all()
    by_source: dict[str, int] = {}
    for e in exps:
        by_source[e.source] = by_source.get(e.source, 0) + 1
    cands = (await session.execute(select(LexiconCandidate))).scalars().all()
    prods = (await session.execute(select(Product))).scalars().all()
    return {
        "experience_total": len(exps),
        "experience_by_source": by_source,
        "lexicon_candidates_pending": sum(1 for c in cands if c.status == "pending"),
        "lexicon_candidates_total": len(cands),
        "products_total": len(prods),
        "products_confirmed": sum(1 for p in prods if p.status == "confirmed"),
        "products_candidate": sum(1 for p in prods if p.status == "candidate"),
    }


async def get_connected_pages_diagnostics(session: AsyncSession) -> list[dict[str, Any]]:
    """خلاصه وضعیت صفحه‌های متصل (برای نمایش شفاف در ویترین خالی و داشبورد)."""
    from sqlalchemy import func

    pages = (await session.execute(select(Page).order_by(Page.id.asc()))).scalars().all()
    raw_counts = dict(
        (
            await session.execute(
                select(RawItem.page_id, func.count(RawItem.id))
                .where(RawItem.kind == "media")
                .group_by(RawItem.page_id)
            )
        ).all()
    )
    prod_counts = dict(
        (
            await session.execute(
                select(Product.page_id, func.count(Product.id))
                .where(Product.status != "rejected")
                .group_by(Product.page_id)
            )
        ).all()
    )
    return [
        {
            "id": int(p.id),
            "username": str(p.username or f"shop_{p.id}"),
            "source": str(p.source or "instagram"),
            "raw_media_count": int(raw_counts.get(p.id, 0)),
            "product_count": int(prod_counts.get(p.id, 0)),
        }
        for p in pages
    ]


def render_storefront_html(
    items: list[dict[str, Any]],
    *,
    page_title: str = "ویترین و کنسول تأیید پیجا",
    connected_pages: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> str:
    """ویترین + کنسول تأیید مستقل RTL بدون درخواست بیرونی (قابل‌پیش‌نمایش در هر مرورگر و sandbox)."""
    confirmed = sum(1 for i in items if i.get("verified"))
    priced = sum(1 for i in items if i.get("price_toman"))
    cats = sorted({str(i.get("category") or "بدون دسته") for i in items})
    cat_opts = ['<option value="all">همه دسته‌ها</option>'] + [
        f'<option value="{html.escape(c)}">{html.escape(c)}</option>' for c in cats
    ]
    cards: list[str] = []
    for it in items:
        pid = int(it.get("id") or 0)
        title = html.escape(str(it.get("title_fa") or it.get("product_name") or "محصول"))
        cat = html.escape(str(it.get("category") or "بدون دسته"))
        brand = html.escape(str(it.get("brand") or "—"))
        status = html.escape(str(it.get("status") or "candidate"))
        price_val = it.get("price_toman")
        price_str = (
            f"{price_val:,} تومان"
            if price_val
            else (
                "استعلام قیمت در دایرکت"
                if it.get("stock_state") == "on_request"
                else "نامشخص / بدون قیمت"
            )
        )
        badge_cls = "ok" if it.get("verified") else ("rej" if status == "rejected" else "rev")
        badge_txt = (
            "تأییدشده"
            if it.get("verified")
            else ("ردشده" if status == "rejected" else "در صف بررسی")
        )
        conf = round(float(it.get("confidence") or 0) * 100)
        vid = int(it.get("variant_id") or 0)
        actions = ""
        if pid > 0:
            buy_btn = (
                f'<button type="button" class="btn buy" onclick="openBuy({vid},\'{title}\',{int(price_val or 0)})">🛒 خرید</button>'
                if it.get("verified") and price_val and vid > 0
                else ""
            )
            actions = (
                f'<div class="acts">'
                f'<input type="number" min="1000" step="1000" placeholder="قیمت تومان" '
                f'value="{int(price_val) if price_val else ""}" class="pinp" id="p-{pid}">'
                f'<button type="button" class="btn ok" onclick="rev({pid},\'confirm\')">✓ تأیید</button>'
                f'<button type="button" class="btn no" onclick="rev({pid},\'reject\')">✗</button>'
                f"{buy_btn}"
                f"</div>"
            )
        cards.append(
            f'<div class="card" data-id="{pid}" data-cat="{cat}" data-status="{status}" '
            f'data-q="{title} {brand} {cat}">'
            f'<div class="top"><span class="cat">{cat}</span>'
            f'<span class="badge {badge_cls}" id="b-{pid}">{badge_txt} ({conf}٪)</span></div>'
            f'<h3>{title}</h3><div class="meta">برند: {brand}</div>'
            f'<div class="price" id="pr-{pid}">{html.escape(price_str)}</div>{actions}</div>'
        )
    if cards:
        cards_html = "\n".join(cards)
    else:
        diag_lines = "".join(
            f"<li><code>@{html.escape(str(pg['username']))}</code> ({html.escape(str(pg['source']))}) — "
            f"{int(pg['raw_media_count'])} پست خام · {int(pg['product_count'])} محصول "
            f'<a href="/dashboard?page_id={int(pg["id"])}" style="color:#38bdf8">[باز کردن داشبورد]</a></li>'
            for pg in connected_pages
        )
        diag_block = (
            f'<ul style="text-align:right;margin:.7rem auto;max-width:520px;line-height:1.8">{diag_lines}</ul>'
            if diag_lines
            else "<p class='meta'>هنوز هیچ صفحه‌ای به پایگاه داده متصل نشده است.</p>"
        )
        first_pid = int(connected_pages[0]["id"]) if connected_pages else 1
        cards_html = (
            '<div class="card" style="grid-column:1/-1;text-align:center;padding:1.6rem">'
            '<h3 style="margin-top:0">هنوز محصولی در کاتالوگ ثبت نشده است</h3>'
            '<p class="meta">اگر صفحه اینستاگرام شما تازه‌تأسیس یا بدون پست است (media_count=0) یا هنوز استخراجی اجرا نشده، '
            "می‌توانید در ۲ دقیقه با ویس، عکس قفسه یا متن لیست کالاها کاتالوگ را بسازید:</p>"
            f"{diag_block}"
            '<div style="display:flex;gap:.6rem;justify-content:center;flex-wrap:wrap;margin-top:.8rem">'
            f'<a class="btn ok" style="text-decoration:none;padding:.5rem 1rem" href="/dashboard?page_id={first_pid}">🎙️ ثبت سریع ویس / عکس / متن (Path B)</a>'
            '<a class="btn buy" style="text-decoration:none;padding:.5rem 1rem" href="/marketplace">✨ بازارچه عمومی</a>'
            '<a class="btn" style="background:#334155;color:#e2e8f0;text-decoration:none;padding:.5rem 1rem" href="/.well-known/ucp">UCP / API</a>'
            "</div></div>"
        )
    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(page_title)}</title>
<style>
body{{font-family:Tahoma,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:1.5rem}}
.hdr,.bar{{max-width:1100px;margin:0 auto 1rem;display:flex;flex-wrap:wrap;gap:.8rem;align-items:center;justify-content:space-between}}
.stats{{display:flex;gap:.6rem;font-size:.85rem;flex-wrap:wrap}}
.pill{{background:#1e293b;border:1px solid #334155;padding:.35rem .7rem;border-radius:999px}}
.bar input,.bar select{{background:#1e293b;color:#f8fafc;border:1px solid #334155;border-radius:.5rem;padding:.45rem .7rem;font-family:inherit;font-size:.85rem}}
.bar input{{flex:1;min-width:200px}}
.grid{{max-width:1100px;margin:0 auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:.9rem}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:.8rem;padding:.95rem;display:flex;flex-direction:column;gap:.45rem}}
.top{{display:flex;justify-content:space-between;align-items:center;font-size:.75rem}}
.cat{{background:#334155;padding:.15rem .5rem;border-radius:.4rem}}
.badge.ok{{background:#065f46;color:#a7f3d0;padding:.15rem .5rem;border-radius:.4rem}}
.badge.rev{{background:#78350f;color:#fde68a;padding:.15rem .5rem;border-radius:.4rem}}
.badge.rej{{background:#7f1d1d;color:#fecaca;padding:.15rem .5rem;border-radius:.4rem}}
h3{{margin:.2rem 0;font-size:.95rem;line-height:1.45;color:#f8fafc}}
.meta{{font-size:.8rem;color:#94a3b8}}
.price{{margin-top:auto;font-weight:700;color:#38bdf8;font-size:.92rem;padding-top:.3rem}}
.acts{{display:flex;gap:.35rem;margin-top:.35rem;align-items:center}}
.pinp{{width:100%;min-width:0;background:#0f172a;color:#f8fafc;border:1px solid #334155;border-radius:.4rem;padding:.3rem .45rem;font-size:.78rem}}
.btn{{border:0;border-radius:.4rem;padding:.32rem .55rem;cursor:pointer;font-family:inherit;font-size:.78rem;white-space:nowrap}}
.btn.ok{{background:#059669;color:#fff}}
.btn.no{{background:#b91c1c;color:#fff}}
.btn.buy{{background:#0284c7;color:#fff}}
.drawer{{display:none;position:fixed;inset:0;background:rgba(2,6,23,.78);align-items:center;justify-content:center;padding:1rem;z-index:50}}
.drawer.open{{display:flex}}
.modal{{background:#1e293b;border:1px solid #475569;border-radius:1rem;padding:1.25rem;width:min(420px,100%);display:flex;flex-direction:column;gap:.7rem}}
.modal input,.modal select{{background:#0f172a;color:#f8fafc;border:1px solid #334155;border-radius:.5rem;padding:.5rem;font-family:inherit}}
</style></head><body>
<div class="hdr"><h1>🛍️ {html.escape(page_title)}</h1>
<div class="stats"><span class="pill">کل: {len(items)}</span>
<span class="pill">تأییدشده: {confirmed}</span>
<span class="pill">قیمت‌دار: {priced}</span>
<a class="pill" style="color:#38bdf8;text-decoration:none" href="/dashboard">کنسول فروشنده ↗</a>
<a class="pill" style="color:#a7f3d0;text-decoration:none" href="/marketplace">بازارچه ↗</a></div></div>
<div class="bar"><input id="q" type="search" placeholder="جستجو در عنوان، برند یا دسته..." oninput="flt()">
<select id="fc" onchange="flt()">{"".join(cat_opts)}</select>
<select id="fs" onchange="flt()"><option value="all">همه وضعیت‌ها</option><option value="confirmed">تأییدشده</option><option value="candidate">در صف بررسی</option><option value="rejected">ردشده</option></select></div>
<div class="grid" id="grid">{cards_html}</div>
<div class="drawer" id="buyModal"><div class="modal">
<h3 id="bmTitle">ثبت سفارش سریع</h3>
<div class="meta" id="bmPrice"></div>
<input id="bmName" placeholder="نام و نام خانوادگی">
<input id="bmPhone" placeholder="شماره تماس (مثلاً 09120000000)">
<select id="bmCity"><option value="تهران">تهران</option><option value="مشهد">مشهد</option><option value="اصفهان">اصفهان</option><option value="شیراز">شیراز</option><option value="سایر">سایر شهرها</option></select>
<input id="bmQty" type="number" min="1" max="10" value="1">
<div style="display:flex;gap:.5rem"><button type="button" class="btn ok" style="flex:1;padding:.55rem" onclick="submitBuy()">رزرو و ثبت سفارش</button><button type="button" class="btn no" onclick="closeBuy()">بستن</button></div>
<div id="bmRes" class="meta"></div>
</div></div>
<script>
var _buyVid=0;
function flt(){{var q=(document.getElementById('q').value||'').toLowerCase(),c=document.getElementById('fc').value,s=document.getElementById('fs').value;document.querySelectorAll('.card').forEach(function(el){{var ok=(!q||el.dataset.q.toLowerCase().indexOf(q)>=0)&&(c==='all'||el.dataset.cat===c)&&(s==='all'||el.dataset.status===s);el.style.display=ok?'flex':'none';}});}}
function openBuy(vid,title,price){{_buyVid=vid;document.getElementById('bmTitle').textContent=title;document.getElementById('bmPrice').textContent='قیمت واحد: '+Number(price).toLocaleString('en-US')+' تومان';document.getElementById('bmRes').textContent='';document.getElementById('buyModal').classList.add('open');}}
function closeBuy(){{document.getElementById('buyModal').classList.remove('open');}}
async function submitBuy(){{var out=document.getElementById('bmRes');out.textContent='در حال رزرو و محاسبه...';try{{var qty=parseInt(document.getElementById('bmQty').value||'1',10);var city=document.getElementById('bmCity').value;var buyer=document.getElementById('bmPhone').value||('web_'+Date.now());var rr=await fetch('/api/v1/reservations',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{variant_id:_buyVid,quantity:qty,buyer_ref:buyer,channel:'storefront'}})}});if(!rr.ok)throw new Error(await rr.text());var rsv=await rr.json();var cr=await fetch('/api/v1/checkout',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{reservation_id:rsv.reservation_id,buyer_id:buyer,buyer_name:document.getElementById('bmName').value,buyer_phone:document.getElementById('bmPhone').value,buyer_city:city,channel:'storefront',agent_initiated:false}})}});if(!cr.ok)throw new Error(await cr.text());var ord=await cr.json();out.textContent='سفارش ثبت شد: '+ord.order_no+' | مبلغ کل (با ارسال): '+Number(ord.total_toman).toLocaleString('en-US')+' تومان';}}catch(e){{out.textContent='خطا: '+e.message;}}}}
async function rev(id,act){{var pEl=document.getElementById('p-'+id);var pv=pEl&&pEl.value?parseInt(pEl.value,10):null;try{{var r=await fetch('/api/catalog/'+id+'/review',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{action:act,price_toman:pv}})}});if(!r.ok)throw new Error(r.status);var d=await r.json();var b=document.getElementById('b-'+id);var pr=document.getElementById('pr-'+id);var card=b.closest('.card');card.dataset.status=d.item.status;b.className='badge '+(d.item.verified?'ok':'rej');b.textContent=d.item.verified?'تأییدشده (100٪)':'ردشده';if(d.item.price_toman)pr.textContent=Number(d.item.price_toman).toLocaleString('en-US')+' تومان';}}catch(e){{alert('برای ثبت تغییر باید از سرور /catalog باز شده باشد.');}}}}
</script></body></html>"""
