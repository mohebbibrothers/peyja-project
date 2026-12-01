"""مسیرهای کاتالوگ ایجنت‌فهم + ویترین وب (UCP / Agent-Native Surface)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from peyja.catalog_query import (
    answer_product_query,
    collect_catalog_price_alerts,
    get_connected_pages_diagnostics,
    get_learning_stats,
    query_catalog,
    render_storefront_html,
    review_catalog_product,
)
from peyja.commerce.channels import (
    build_product_machine_view,
    render_llms_txt,
    render_product_json_ld,
    render_torob_xml_feed,
)
from peyja.commerce.trust import compute_trust_passport
from peyja.db import ensure_schema, get_session_factory
from peyja.runtime.knowledge import get_or_create_seller_policy

router = APIRouter(tags=["catalog"])


class ReviewRequest(BaseModel):
    action: Literal["confirm", "reject"]
    price_toman: int | None = Field(default=None, ge=1000, le=5_000_000_000)
    category: str | None = None
    reviewer: str = "seller"


@router.get("/api/catalog")
async def get_catalog_json(
    q: str = Query(default="", description="عبارت جستجو (نام محصول یا برند)"),
    category: str | None = Query(default=None, description="فیلتر دسته"),
    confirmed_only: bool = Query(default=False, description="فقط اقلام تأییدشده"),
    page_id: int | None = Query(default=None, description="فیلتر فروشگاه"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(
            session,
            q=q,
            category=category,
            confirmed_only=confirmed_only,
            page_id=page_id,
            limit=limit,
        )
    return {
        "schema_version": "ucp-peyja-v0.2",
        "count": len(items),
        "items": items,
    }


@router.get("/api/catalog/ask")
async def ask_catalog(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    """پاسخ مدرک‌محور به سؤال خریدار (قانون صفر: بدون ادعای قیمت تأییدنشده)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await answer_product_query(session, q)


@router.post("/api/catalog/{product_id}/review")
async def review_catalog_item(product_id: int, req: ReviewRequest) -> dict[str, Any]:
    """تأیید/رد انسانی یا ثبت قیمت فروشنده همراه با Evidence (قانون صفر)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        updated = await review_catalog_product(
            session,
            product_id,
            action=req.action,
            price_toman=req.price_toman,
            category=req.category,
            reviewer=req.reviewer,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="محصول پیدا نشد")
        await session.commit()
    return {"ok": True, "item": updated}


@router.get("/catalog", response_class=HTMLResponse)
async def storefront_page(
    q: str = Query(default=""),
    category: str | None = Query(default=None),
    page_id: int | None = Query(default=None),
) -> HTMLResponse:
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, q=q, category=category, page_id=page_id, limit=200)
        connected_pages = () if items else await get_connected_pages_diagnostics(session)
    html_out = render_storefront_html(items, connected_pages=connected_pages)
    json_ld = render_product_json_ld(items)
    script_tag = f'<script type="application/ld+json">{json_ld}</script></head>'
    html_out = html_out.replace("</head>", script_tag, 1)
    return HTMLResponse(html_out)


@router.get("/api/catalog/price-alerts")
async def get_catalog_price_alerts(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """هشدارهای تغییر و افت قیمت از روی تاریخچه نسخه‌های کپشن."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        alerts = await collect_catalog_price_alerts(session, limit=limit)
    return {"count": len(alerts), "alerts": alerts}


@router.get("/api/catalog/learning-stats")
async def get_catalog_learning_stats() -> dict[str, Any]:
    """وضعیت زنده‌ی حافظه‌ی خودیادگیری، کاندیدهای OOV و آمار تأیید کاتالوگ."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        return await get_learning_stats(session)


@router.get("/api/catalog/{product_id:int}")
async def get_catalog_product_machine_view(
    product_id: int,
    channel: str = Query(default="storefront"),
) -> dict[str, Any]:
    """نمای ماشینی محصول (UCP + x_rasta_evidence + x_rasta_trust + قیمت کانال‌آگاه)."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, product_id=product_id, limit=1)
        if not items:
            raise HTTPException(status_code=404, detail="محصول پیدا نشد")
        item = items[0]
        page_id = int(item["page_id"])
        pol = await get_or_create_seller_policy(session, page_id)
        trust = await compute_trust_passport(session, page_id)
        await session.commit()
    return build_product_machine_view(item, policy=pol, trust=trust, channel=channel)


@router.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt_endpoint() -> PlainTextResponse:
    """فایل راهنمای استاندارد `/llms.txt` برای کشف سریع توسط ایجنت‌های خریدار."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, limit=200)
        pol = (
            await get_or_create_seller_policy(session, int(items[0]["page_id"])) if items else None
        )
        await session.commit()
    return PlainTextResponse(render_llms_txt(items, policy=pol))


@router.get("/feeds/products.json")
async def products_json_feed(channel: str = Query(default="torob")) -> dict[str, Any]:
    """فید JSON محصولات تأییدشده با قیمت کانال‌آگاه."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, confirmed_only=True, limit=500)
        pol_cache: dict[int, Any] = {}
        for it in items:
            pid = int(it["page_id"])
            if pid not in pol_cache:
                pol_cache[pid] = await get_or_create_seller_policy(session, pid)
        out = [
            build_product_machine_view(
                it, policy=pol_cache.get(int(it["page_id"])), channel=channel
            )
            for it in items
        ]
        await session.commit()
    return {"schema_version": "ucp-feed-v0.4", "channel": channel, "count": len(out), "items": out}


@router.get("/feeds/products.xml")
async def products_xml_feed(channel: str = Query(default="torob")) -> Response:
    """فید XML محصولات برای ترب / ایمالز / گوگل‌شاپینگ با قیمت کانال‌آگاه."""
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, confirmed_only=True, limit=500)
        fees: dict[str, float] | None = None
        if items:
            pol = await get_or_create_seller_policy(session, int(items[0]["page_id"]))
            fees = pol.channel_fees
            await session.commit()
    xml_body = render_torob_xml_feed(items, channel=channel, channel_fees=fees)
    return Response(content=xml_body, media_type="application/xml; charset=utf-8")


@router.get("/.well-known/mcp")
async def mcp_discovery() -> dict[str, Any]:
    """مانیفست کشف سرور MCP (Model Context Protocol) برای این فروشگاه."""
    from peyja.agentic.mcp_server import MCP_TOOLS

    return {
        "name": "Peyja MCP Server",
        "protocolVersion": "2025-11-25",
        "transport": "streamable-http",
        "endpoint": "/mcp",
        "tools": MCP_TOOLS,
    }


@router.get("/.well-known/ucp")
async def ucp_manifest() -> dict[str, Any]:
    """مانیفست استاندارد کشف فروشگاه توسط ایجنت‌های خریدار (UCP + MCP + Checkout + Trust)."""
    return {
        "name": "Peyja Supply-Side OS",
        "protocol": "ucp-v0.4",
        "capabilities": [
            "catalog.search",
            "catalog.evidence",
            "catalog.review",
            "catalog.price_alerts",
            "catalog.learning_stats",
            "commerce.reservation",
            "commerce.checkout",
            "commerce.orders",
            "commerce.trust_passport",
            "agent.readiness_score",
            "agent.mcp_tools",
            "feeds.torob_xml",
            "dm.inquiry",
            "dm.catalog_cards",
        ],
        "endpoints": {
            "catalog_json": "/api/catalog",
            "catalog_machine_view": "/api/catalog/{product_id}",
            "catalog_ask": "/api/catalog/ask",
            "catalog_review": "/api/catalog/{product_id}/review",
            "catalog_price_alerts": "/api/catalog/price-alerts",
            "catalog_learning_stats": "/api/catalog/learning-stats",
            "reservations": "/api/v1/reservations",
            "checkout": "/api/v1/checkout",
            "orders": "/api/v1/orders",
            "trust_passport": "/api/v1/trust/{page_id}",
            "agent_readiness": "/api/v1/readiness/{page_id}",
            "mcp_discovery": "/.well-known/mcp",
            "mcp_rpc": "/mcp",
            "llms_txt": "/llms.txt",
            "feed_json": "/feeds/products.json",
            "feed_xml": "/feeds/products.xml",
            "storefront_html": "/catalog",
            "seller_dashboard": "/dashboard",
            "webhook": "/webhooks/boxapi",
        },
    }
