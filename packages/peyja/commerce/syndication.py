"""موتور توزیع و غرفه‌سازی بازارگاهی (M5 — سمت ۲) + بازارچه‌ی چندفروشگاهی خریداران (سمت ۳).

سمت ۲ درآمدی:
  - ساخت و همگام‌سازی غرفه در باسلام، ترب، ایمالز، دیجی‌کالا و تلگرام بر پایه کاتالوگ یکتای پیجا
  - انتساب غرفه و محاسبه‌ی کارمزد/درآمد پلتفرم مقصد به ازای رشد غرفه و SKU
سمت ۳ درآمدی:
  - ویترین یکپارچه چندفروشگاهی پیجا برای خریداران (`/marketplace`) + کارمزد حفاظت و خدمات خریدار
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import query_catalog
from peyja.commerce.channels import compute_channel_price
from peyja.models import BoothListing, MarketplaceBooth, Page, utcnow
from peyja.runtime.knowledge import get_or_create_seller_policy

PLATFORM_PARTNER_BOUNTY: dict[str, int] = {
    "basalam": 250_000,
    "torob": 180_000,
    "emalls": 120_000,
    "digikala": 350_000,
    "telegram": 100_000,
}


async def provision_marketplace_booth(
    session: AsyncSession,
    *,
    page_id: int,
    platform: str,
    booth_handle: str,
    booth_url: str | None = None,
    partner_commission_toman: int | None = None,
) -> MarketplaceBooth:
    """ایجاد یا اتصال غرفه‌ی جدید برای فروشنده روی پلتفرم شریک (باسلام/ترب/ایمالز/تلگرام)."""
    plat = platform.strip().lower()
    existing = (
        await session.execute(
            select(MarketplaceBooth).where(
                MarketplaceBooth.page_id == page_id,
                MarketplaceBooth.platform == plat,
            )
        )
    ).scalar_one_or_none()
    bounty = (
        int(partner_commission_toman)
        if partner_commission_toman is not None
        else int(PLATFORM_PARTNER_BOUNTY.get(plat, 150_000))
    )
    if existing is not None:
        existing.booth_handle = booth_handle[:120]
        if booth_url is not None:
            existing.booth_url = booth_url
        existing.partner_commission_toman = bounty
        await session.flush()
        return existing

    booth = MarketplaceBooth(
        page_id=page_id,
        platform=plat[:32],
        booth_handle=booth_handle[:120],
        booth_url=booth_url or f"https://{plat}.example/shop/{booth_handle}",
        status="provisioned",
        partner_commission_toman=bounty,
    )
    session.add(booth)
    await session.flush()
    return booth


async def sync_booth_catalog(session: AsyncSession, booth_id: int) -> dict[str, Any]:
    """همگام‌سازی تمام کالاهای تأییدشده‌ی پیج با غرفه‌ی مقصد همراه با قیمت کانال‌آگاه و موجودی."""
    booth = (
        await session.execute(select(MarketplaceBooth).where(MarketplaceBooth.id == booth_id))
    ).scalar_one_or_none()
    if booth is None:
        raise ValueError("غرفه پیدا نشد")
    policy = await get_or_create_seller_policy(session, booth.page_id)
    items = await query_catalog(
        session, page_id=booth.page_id, confirmed_only=True, include_rejected=False, limit=500
    )

    synced = 0
    exported_skus: list[dict[str, Any]] = []
    for it in items:
        if not it.get("price_toman") or it.get("stale"):
            continue
        ch_price = compute_channel_price(
            int(it["price_toman"]),
            channel=booth.platform,
            channel_fees=policy.channel_fees,
        )
        if not ch_price:
            continue
        ext_id = f"{booth.platform}-{booth.page_id}-{it['id']}"
        listing = (
            await session.execute(
                select(BoothListing).where(
                    BoothListing.booth_id == booth.id,
                    BoothListing.product_id == int(it["id"]),
                )
            )
        ).scalar_one_or_none()
        if listing is None:
            listing = BoothListing(
                booth_id=booth.id,
                product_id=int(it["id"]),
                variant_id=it.get("variant_id"),
                external_sku_id=ext_id,
                channel_price_toman=int(ch_price),
                on_hand=it.get("on_hand"),
                sync_status="synced",
            )
            session.add(listing)
        else:
            listing.channel_price_toman = int(ch_price)
            listing.on_hand = it.get("on_hand")
            listing.sync_status = "synced"
            listing.updated_at = utcnow()
        synced += 1
        exported_skus.append(
            {
                "external_sku_id": ext_id,
                "title": it["title_fa"],
                "brand": it.get("brand"),
                "category": it.get("category"),
                "price_toman": int(ch_price),
                "on_hand": it.get("on_hand"),
            }
        )

    booth.synced_skus_count = synced
    booth.status = "active" if synced > 0 else booth.status
    booth.last_synced_at = utcnow()
    await session.flush()
    return {
        "booth_id": booth.id,
        "page_id": booth.page_id,
        "platform": booth.platform,
        "booth_handle": booth.booth_handle,
        "status": booth.status,
        "synced_skus_count": synced,
        "skus": exported_skus,
    }


async def compute_partner_revenue_report(session: AsyncSession) -> dict[str, Any]:
    """گزارش درآمد سمت ۲ (سهم پیجا از پلتفرم‌های مقصد به‌ازای افزایش غرفه و همگام‌سازی کاتالوگ)."""
    booths = (await session.execute(select(MarketplaceBooth))).scalars().all()
    by_platform: dict[str, dict[str, int]] = {}
    for b in booths:
        p = by_platform.setdefault(
            b.platform, {"booths_count": 0, "synced_skus": 0, "partner_revenue_toman": 0}
        )
        p["booths_count"] += 1
        p["synced_skus"] += int(b.synced_skus_count or 0)
        p["partner_revenue_toman"] += int(b.partner_commission_toman or 0)
    return {
        "total_booths": len(booths),
        "total_synced_skus": sum(int(b.synced_skus_count or 0) for b in booths),
        "total_partner_revenue_toman": sum(int(b.partner_commission_toman or 0) for b in booths),
        "by_platform": by_platform,
    }


async def search_buyer_marketplace(
    session: AsyncSession,
    *,
    q: str = "",
    category: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """جستجوی یکپارچه در بازارچه‌ی چندفروشگاهی خریداران پیجا (سمت ۳)."""
    items = await query_catalog(
        session,
        q=q,
        category=category,
        confirmed_only=True,
        include_rejected=False,
        limit=limit,
    )
    pages = (await session.execute(select(Page))).scalars().all()
    seller_count = len({it["page_id"] for it in items})
    return {
        "marketplace": "Peyja Verified Cosmetics Marketplace",
        "active_shops": len(pages),
        "matched_shops": seller_count,
        "count": len(items),
        "buyer_protection_fee_pct": 1.5,
        "items": items,
    }


def render_marketplace_html(data: dict[str, Any]) -> str:
    """نمایندگی رندر بازارچه عمومی پیجا از ماژول اختصاصی UI (`packages/peyja/ui/marketplace.py`)."""
    from peyja.ui.marketplace import render_marketplace_html as _render_marketplace_ui

    return _render_marketplace_ui(data)
