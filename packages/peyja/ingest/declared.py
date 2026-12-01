"""مسیر B (اعلام‌محور + ادمین صوتی): ثبت کاتالوگ از لیست متنی، عکس یا ویس فروشنده بدون وابستگی به API متا.

بخش ۳ و ۵.۲ و ۱۶.۷ سند FINAL-PROPOSAL:
  - مسیر کم‌ریسک روز اول ایران (مصون از بن و محدودیت سهمیه‌ی متا / قابل‌اجرا در خاموشی اینترنت)
  - استخراج چندمحصوله + یکتاسازی M1 (Entity Resolution) + موجودی عددی on_hand
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings
from peyja.extract.pipeline import (
    ExtractionPipeline,
    build_canonical_key,
    build_clean_title_fa,
    extract_pack_specs,
    restore_fa_surface,
    strip_price_pack_and_volume,
)
from peyja.extract.price_parser import parse_price_fa
from peyja.models import Evidence, Offer, Page, Product, RawItem, Variant, utcnow


async def ingest_seller_declared(
    session: AsyncSession,
    page_id: int,
    *,
    items_text: str | None = None,
    audio_path: Path | None = None,
    image_paths: list[Path] | None = None,
    default_on_hand: int | None = None,
    auto_confirm: bool = False,
    reviewer: str = "seller_declared",
    ai: Any | None = None,
) -> dict[str, Any]:
    """تبدیل مستقیم ویس/عکس/لیست متنی فروشنده به کاتالوگ ساخت‌یافته با مدرک `seller_declared`."""
    transcript: str | None = None
    asr_status = "not_needed"
    asr_message_fa: str | None = None

    if audio_path is not None and Path(audio_path).is_file():
        from peyja.ingest.video import transcribe_audio_via_chat_multimodal, transcribe_video_audio

        settings = get_settings()
        asr_url, asr_key = settings.effective_asr_url_and_key()
        if asr_url:
            transcript = await transcribe_video_audio(
                Path(audio_path),
                base_url=asr_url,
                api_key=asr_key,
                model=settings.asr_model,
            )
        if not transcript and settings.qwen_base_url.strip():
            # برخی پروکسی‌های OpenAI-compat اندپوینت whisper را روی همان پایه یا ورودی input_audio دارند
            q_url = settings.qwen_base_url.strip().rstrip("/")
            if q_url != (asr_url or "").rstrip("/"):
                transcript = await transcribe_video_audio(
                    Path(audio_path),
                    base_url=q_url,
                    api_key=settings.qwen_api_key.strip(),
                    model=settings.asr_model,
                )
        if not transcript and ai is not None:
            transcript = await transcribe_audio_via_chat_multimodal(Path(audio_path), ai=ai)

        if transcript:
            asr_status = "transcribed"
        elif items_text and items_text.strip():
            asr_status = "browser_transcript_used"
        else:
            asr_status = "asr_not_configured" if not asr_url else "asr_failed"
            asr_message_fa = (
                "برای رونویسی فایل صوتیِ ضبط‌شده روی سرور، کلید ASR_BASE_URL یا BOXAPI_AI_TOKEN لازم است؛ "
                "اما ضبط زنده مرورگر (Chrome/Edge) متن فارسی را خودکار وارد کادر می‌کند و همین الان با Qwen پردازش می‌شود."
                if not asr_url
                else "سرویس تبدیل ویس به متن سرور نتوانست این فایل را رونویسی کند؛ از دکمه میکروفون زنده یا نوشتن متن استفاده کنید."
            )

    combined = "\n".join(x for x in (items_text or "", transcript or "") if x.strip()).strip()
    if not combined and not image_paths:
        return {
            "created": 0,
            "merged": 0,
            "items": [],
            "transcript": transcript,
            "asr_status": asr_status,
            "asr_message_fa": asr_message_fa,
        }

    # تضمین وجود رکورد صفحه (سازگار با کلید خارجی Postgres/RLS در محیط تولید)
    if (await session.execute(select(Page).where(Page.id == page_id))).scalar_one_or_none() is None:
        session.add(Page(id=page_id, username=f"shop_{page_id}", source="declared"))
        await session.flush()

    # بایگانی ورودی اعلامی در raw_items برای تکرارپذیری (Replay)
    raw_digest = hashlib.sha256((combined or str(image_paths)).encode("utf-8")).hexdigest()[:16]
    ig_id = f"declared:{raw_digest}:{uuid.uuid4().hex[:6]}"
    session.add(
        RawItem(
            page_id=page_id,
            kind="declared",
            ig_id=ig_id,
            raw={
                "caption": combined,
                "source": "voice_note" if audio_path else "declared_text",
                "image_count": len(image_paths or ()),
            },
        )
    )
    await session.flush()

    specs = ExtractionPipeline.extract_multi_fa(combined) if combined else []
    used_vlm = False
    if ai is not None and (image_paths or combined):
        pipe = ExtractionPipeline(session, ai=ai)
        vlm = await pipe._vlm_extract_raw(combined, image_paths=list(image_paths or []))
        if vlm is not None and vlm.extraction_successful:
            used_vlm = True
            if vlm.products:
                vlm_specs = [
                    {
                        "title": build_clean_title_fa(
                            pname=p.name_fa,
                            brand=p.brand or vlm.brand,
                            category=p.category or vlm.category,
                            source_text=combined,
                        ),
                        "product_name": p.name_fa,
                        "brand": p.brand or vlm.brand,
                        "category": p.category or vlm.category,
                        "colors": p.colors or vlm.colors,
                        "shades": p.shades or vlm.shades,
                        "sizes": p.sizes or vlm.sizes,
                        "volume_ml": vlm.volume_ml,
                        "price_toman": p.price_toman,
                        "stock_state": p.stock_state
                        if p.stock_state != "unknown"
                        else vlm.stock_state,
                        "confidence": max(float(vlm.confidence), 0.7),
                    }
                    for p in vlm.products
                ]
            else:
                vlm_specs = [
                    {
                        "title": build_clean_title_fa(
                            pname=vlm.product_name or vlm.title_fa,
                            brand=vlm.brand,
                            category=vlm.category,
                            source_text=combined,
                        ),
                        "product_name": vlm.product_name,
                        "brand": vlm.brand,
                        "category": vlm.category,
                        "colors": vlm.colors,
                        "shades": vlm.shades,
                        "sizes": vlm.sizes,
                        "volume_ml": vlm.volume_ml,
                        "price_toman": vlm.price_toman,
                        "stock_state": vlm.stock_state,
                        "confidence": max(float(vlm.confidence), 0.7),
                    }
                ]
            if not specs or len(vlm_specs) > 1:
                specs = vlm_specs
            elif vlm_specs:
                vs = vlm_specs[0]
                for k in ("product_name", "brand", "category", "price_toman", "volume_ml"):
                    if not specs[0].get(k) and vs.get(k):
                        specs[0][k] = vs[k]
                for lk in ("colors", "shades", "sizes"):
                    if not specs[0].get(lk) and vs.get(lk):
                        specs[0][lk] = vs[lk]
                if specs[0].get("stock_state") in (None, "unknown") and vs.get("stock_state"):
                    specs[0]["stock_state"] = vs["stock_state"]

    created = 0
    merged = 0
    out_items: list[dict[str, Any]] = []
    method = "voice_note" if audio_path else ("vlm_photo" if used_vlm else "declared_text")

    for sp in specs:
        src_span = str(sp.get("span") or combined or "")
        raw_pname = sp.get("product_name")
        if isinstance(raw_pname, str) and raw_pname.strip():
            stripped_pn = strip_price_pack_and_volume(raw_pname)
            pname: str | None = restore_fa_surface(stripped_pn or raw_pname.strip(), src_span)
        else:
            pname = None
        brand = sp.get("brand")
        cat = sp.get("category")
        price = sp.get("price_toman")
        pack_meta = extract_pack_specs(src_span)
        vol_ml = sp.get("volume_ml") or pack_meta.get("volume_ml")
        pack_unit = sp.get("pack_unit") or pack_meta.get("pack_unit")
        pack_count = sp.get("pack_count") or pack_meta.get("pack_count")
        title = build_clean_title_fa(
            pname=pname,
            brand=brand,
            category=cat,
            source_text=src_span,
        )
        if not (pname or brand or cat or price):
            continue

        c_key = build_canonical_key(brand=brand, product_name=pname, category=cat)
        existing: Product | None = None
        if c_key:
            existing = (
                (
                    await session.execute(
                        select(Product)
                        .where(
                            Product.page_id == page_id,
                            Product.canonical_key == c_key,
                            Product.status != "rejected",
                        )
                        .order_by(Product.id.asc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )

        target_status = "confirmed" if (auto_confirm and price) else "candidate"
        if existing is not None:
            prod = existing
            if target_status == "confirmed":
                prod.status = "confirmed"
            var = (
                (await session.execute(select(Variant).where(Variant.product_id == prod.id)))
                .scalars()
                .first()
            )
            if var is None:
                var = Variant(product_id=prod.id, on_hand=default_on_hand)
                session.add(var)
                await session.flush()
            elif default_on_hand is not None:
                var.on_hand = int(default_on_hand)
                var.version += 1
            merged += 1
        else:
            attrs_payload: dict[str, Any] = {
                "product_name": pname,
                "brand": brand,
                "colors": sp.get("colors") or [],
                "shades": sp.get("shades") or [],
                "sizes": sp.get("sizes") or [],
            }
            if vol_ml is not None:
                attrs_payload["volume_ml"] = vol_ml
            if pack_unit is not None:
                attrs_payload["pack_unit"] = pack_unit
            if pack_count is not None:
                attrs_payload["pack_count"] = pack_count
            prod = Product(
                page_id=page_id,
                title_fa=title,
                canonical_key=c_key,
                category=cat,
                attributes=attrs_payload,
                status=target_status,
            )
            session.add(prod)
            await session.flush()
            var = Variant(product_id=prod.id, on_hand=default_on_hand)
            session.add(var)
            await session.flush()
            created += 1

        stock = "in_stock" if price else (sp.get("stock_state") or "unknown")
        offer = Offer(
            variant_id=var.id,
            price_minor=price,
            stock_state=stock,
            valid_from=utcnow(),
            ttl_hours=48 if auto_confirm else 24,
            stale=False,
        )
        session.add(offer)
        await session.flush()
        session.add(
            Evidence(
                offer_id=offer.id,
                product_id=prod.id,
                source_type="seller_declared",
                source_id=ig_id,
                method=method,
                confidence=1.0 if auto_confirm else max(float(sp.get("confidence") or 0.7), 0.7),
                verified_by=reviewer if auto_confirm else None,
                verified_at=utcnow() if auto_confirm else None,
            )
        )
        out_items.append(
            {
                "product_id": prod.id,
                "variant_id": var.id,
                "title_fa": prod.title_fa,
                "product_name": pname,
                "brand": brand,
                "category": cat,
                "sizes": sp.get("sizes") or [],
                "volume_ml": vol_ml,
                "pack_unit": pack_unit,
                "pack_count": pack_count,
                "price_toman": price,
                "needs_price": price is None,
                "status": prod.status,
                "on_hand": var.on_hand,
                "merged": existing is not None,
            }
        )

    await session.flush()
    return {
        "created": created,
        "merged": merged,
        "transcript": transcript,
        "asr_status": asr_status,
        "asr_message_fa": asr_message_fa,
        "items": out_items,
    }


async def repair_dirty_catalog_items(
    session: AsyncSession,
    page_id: int | None = None,
) -> dict[str, Any]:
    """پاک‌سازی و اصلاح محصولات قدیمی که عنوان آلوده به «کارتون/۲۲۰ میل/قیمت» یا قیمت جعلی ۲۲۰میلیونی دارند."""
    stmt = select(Product).where(Product.status != "rejected")
    if page_id is not None:
        stmt = stmt.where(Product.page_id == page_id)
    prods = (await session.execute(stmt.order_by(Product.id.asc()))).scalars().all()

    titles_cleaned = 0
    prices_repaired = 0
    repaired_ids: list[int] = []

    for prod in prods:
        orig_title = str(prod.title_fa or "")
        attrs = dict(prod.attributes or {})
        pack_meta = extract_pack_specs(orig_title)
        vol_ml = attrs.get("volume_ml") or pack_meta.get("volume_ml")
        changed_prod = False

        # تشخیص عنوان آلوده به بسته‌بندی/حجم/قیمت («یک کارتون ... 220 میل»، «... 500 تومن»)
        stripped = strip_price_pack_and_volume(orig_title)
        has_dirty_token = bool(
            pack_meta.get("pack_unit")
            or pack_meta.get("volume_ml")
            or any(
                w in orig_title
                for w in ("تومن", "تومان", "هزار", "میلیون", "دونه ای", "کارتون", "کارتن")
            )
        )
        if has_dirty_token and stripped and stripped != orig_title and len(stripped) >= 2:
            new_title = build_clean_title_fa(
                pname=attrs.get("product_name"),
                brand=attrs.get("brand"),
                category=prod.category,
                source_text=orig_title,
            )
            if new_title and new_title != orig_title:
                prod.title_fa = new_title
                attrs["product_name"] = new_title
                changed_prod = True
                titles_cleaned += 1

        if pack_meta.get("volume_ml") and not attrs.get("volume_ml"):
            attrs["volume_ml"] = pack_meta["volume_ml"]
            changed_prod = True
        if pack_meta.get("pack_unit") and not attrs.get("pack_unit"):
            attrs["pack_unit"] = pack_meta["pack_unit"]
            changed_prod = True
        if pack_meta.get("pack_count") and not attrs.get("pack_count"):
            attrs["pack_count"] = pack_meta["pack_count"]
            changed_prod = True
        if changed_prod:
            prod.attributes = attrs

        # بررسی قیمت‌های اشتباه ناشی از حجم («220 میل» -> 220,000,000 تومان)
        variants = (
            (await session.execute(select(Variant).where(Variant.product_id == prod.id)))
            .scalars()
            .all()
        )
        has_million_word = "میلیون" in orig_title or "میلیارد" in orig_title
        parsed_from_title = parse_price_fa(orig_title).current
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
            if not offers:
                continue
            latest = offers[0]
            if (
                latest.price_minor
                and latest.price_minor >= 10_000_000
                and not has_million_word
                and (
                    (vol_ml and latest.price_minor == int(vol_ml) * 1_000_000)
                    or latest.price_minor > 50_000_000
                )
            ):
                fixed_p = (
                    parsed_from_title.value_toman
                    if (parsed_from_title and parsed_from_title.value_toman != latest.price_minor)
                    else None
                )
                latest.price_minor = fixed_p
                if fixed_p is None:
                    latest.stock_state = "unknown"
                    if prod.status == "confirmed":
                        prod.status = "candidate"
                prices_repaired += 1
                changed_prod = True

        if changed_prod:
            repaired_ids.append(int(prod.id))

    await session.flush()
    return {
        "checked_products": len(prods),
        "titles_cleaned": titles_cleaned,
        "prices_repaired": prices_repaired,
        "repaired_product_ids": repaired_ids,
    }
