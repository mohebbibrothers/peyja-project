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
from peyja.extract.pipeline import ExtractionPipeline, build_canonical_key
from peyja.models import Evidence, Offer, Product, RawItem, Variant, utcnow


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
    if audio_path is not None and Path(audio_path).is_file():
        from peyja.ingest.video import transcribe_video_audio

        settings = get_settings()
        asr_url, asr_key = settings.effective_asr_url_and_key()
        if asr_url:
            transcript = await transcribe_video_audio(
                Path(audio_path),
                base_url=asr_url,
                api_key=asr_key,
                model=settings.asr_model,
            )

    combined = "\n".join(x for x in (items_text or "", transcript or "") if x.strip()).strip()
    if not combined and not image_paths:
        return {"created": 0, "merged": 0, "items": [], "transcript": transcript}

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
    if image_paths and ai is not None:
        pipe = ExtractionPipeline(session, ai=ai)
        vlm = await pipe._vlm_extract_raw(combined, image_paths=list(image_paths))
        if vlm is not None and vlm.extraction_successful:
            used_vlm = True
            vlm_specs: list[dict[str, Any]] = []
            if vlm.products:
                for p in vlm.products:
                    vlm_specs.append(
                        {
                            "title": p.name_fa or vlm.title_fa or "محصول اعلام‌شده",
                            "product_name": p.name_fa or vlm.product_name,
                            "brand": p.brand or vlm.brand,
                            "category": p.category or vlm.category,
                            "colors": p.colors or vlm.colors,
                            "shades": p.shades or vlm.shades,
                            "sizes": p.sizes or vlm.sizes,
                            "price_toman": p.price_toman
                            if p.price_toman is not None
                            else (vlm.price_toman if len(vlm.products) == 1 else None),
                            "stock_state": p.stock_state or vlm.stock_state,
                            "confidence": max(float(vlm.confidence), 0.75),
                        }
                    )
            else:
                vlm_specs.append(
                    {
                        "title": vlm.title_fa or vlm.product_name or "محصول اعلام‌شده",
                        "product_name": vlm.product_name,
                        "brand": vlm.brand,
                        "category": vlm.category,
                        "colors": vlm.colors,
                        "shades": vlm.shades,
                        "sizes": vlm.sizes,
                        "price_toman": vlm.price_toman,
                        "stock_state": vlm.stock_state,
                        "confidence": max(float(vlm.confidence), 0.75),
                    }
                )
            if not specs:
                specs = vlm_specs
            elif len(specs) == 1 and len(vlm_specs) == 1:
                sp0, vp0 = specs[0], vlm_specs[0]
                for field in ("price_toman", "brand", "category", "product_name"):
                    if not sp0.get(field) and vp0.get(field):
                        sp0[field] = vp0[field]
                for list_field in ("colors", "shades", "sizes"):
                    if not sp0.get(list_field) and vp0.get(list_field):
                        sp0[list_field] = vp0[list_field]
                if sp0.get("stock_state") in (None, "unknown") and vp0.get("stock_state"):
                    sp0["stock_state"] = vp0["stock_state"]
            elif len(vlm_specs) > len(specs):
                specs = vlm_specs

    created = 0
    merged = 0
    out_items: list[dict[str, Any]] = []
    method = "voice_note" if audio_path else ("vlm_photo" if used_vlm else "declared_text")

    for sp in specs:
        pname = sp.get("product_name")
        brand = sp.get("brand")
        cat = sp.get("category")
        price = sp.get("price_toman")
        title = str(sp.get("title") or sp.get("span") or pname or "محصول اعلام‌شده")[:80]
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
            prod = Product(
                page_id=page_id,
                title_fa=title,
                canonical_key=c_key,
                category=cat,
                attributes={
                    "product_name": pname,
                    "brand": brand,
                    "colors": sp.get("colors") or [],
                    "shades": sp.get("shades") or [],
                    "sizes": sp.get("sizes") or [],
                },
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
                "price_toman": price,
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
        "items": out_items,
    }
