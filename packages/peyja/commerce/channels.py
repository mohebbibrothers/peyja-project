"""لایه توزیع چندکاناله و ماشین‌خوان (L5): قیمت کانال‌آگاه، JSON-LD، llms.txt، فید ترب/گوگل و نمای UCP."""

from __future__ import annotations

import json
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from peyja.models import SellerPolicy
from peyja.runtime.knowledge import DEFAULT_CHANNEL_FEES


def compute_channel_price(
    base_price_toman: int | None,
    *,
    channel: str = "storefront",
    channel_fees: dict[str, float] | None = None,
) -> int | None:
    """فرمول قیمتِ کانال‌آگاه (سند نهایی): جبران کارمزد پلتفرم مقصد با رند به ۱٬۰۰۰ تومان."""
    if not base_price_toman or base_price_toman <= 0:
        return base_price_toman
    fees = {**DEFAULT_CHANNEL_FEES, **(channel_fees or {})}
    fee = max(0.0, min(0.45, float(fees.get(channel, 0.0))))
    if fee <= 0.0:
        return int(base_price_toman)
    raw = float(base_price_toman) / (1.0 - fee)
    return int(round(raw / 1000.0) * 1000)


def build_product_machine_view(
    item: dict[str, Any],
    *,
    policy: SellerPolicy | None = None,
    trust: dict[str, Any] | None = None,
    channel: str = "storefront",
    agent_discount_pct: float = 0.0,
) -> dict[str, Any]:
    """نمای کامل ماشینی یک محصول (مطابق بخش ۹.۲ سند نهایی: UCP + x_rasta_evidence + x_rasta_trust + قیمت per-agent)."""
    base_price = item.get("price_toman")
    eff_price = compute_channel_price(
        base_price,
        channel=channel,
        channel_fees=policy.channel_fees if policy else None,
    )
    max_corr = float(policy.max_discount_pct or 0.0) if policy else 0.0
    applied_disc = min(max(0.0, float(agent_discount_pct)), max_corr)
    if eff_price and applied_disc > 0:
        eff_price = int(round((eff_price * (1.0 - applied_disc / 100.0)) / 1000.0) * 1000)
    ev_list = item.get("evidence") or []
    top_ev = ev_list[0] if ev_list else {}
    return {
        "id": f"prd_{item['id']}",
        "product_id": item["id"],
        "variant_id": item.get("variant_id"),
        "title": item.get("title_fa"),
        "brand": item.get("brand"),
        "category": item.get("category"),
        "seller": item.get("seller"),
        "channel": channel,
        "price": (
            {
                "amount": int(eff_price) * 10,
                "amount_toman": eff_price,
                "currency": "IRR",
                "agent_discount_pct": applied_disc,
            }
            if eff_price
            else None
        ),
        "availability": {
            "available": item.get("stock_state") == "in_stock" and not item.get("stale"),
            "stock_state": item.get("stock_state"),
            "on_hand": item.get("on_hand"),
            "reserved": item.get("reserved_qty", 0),
            "needs_confirmation": bool(item.get("stale") or not item.get("verified")),
        },
        "lead_time": {"tehran_days": 1, "other_days": 3},
        "policies": {
            "returns": {
                "window_days": policy.return_window_days if policy else 7,
                "shipping_paid_by": "buyer",
            },
            "shipping": {
                "tehran_toman": policy.shipping_tehran_toman if policy else 65_000,
                "other_toman": policy.shipping_other_toman if policy else 85_000,
                "free_above_toman": policy.free_shipping_threshold_toman if policy else None,
            },
        },
        "x_rasta_evidence": {
            "source": top_ev.get("source_id") or top_ev.get("source_type"),
            "method": top_ev.get("method"),
            "confidence": item.get("confidence", 0.0),
            "human_verified": bool(item.get("verified")),
            "stale": bool(item.get("stale")),
        },
        "x_rasta_trust": trust
        or {
            "seller_score": 70,
            "escrow_available": bool(policy.escrow_enabled) if policy else True,
        },
    }


def render_llms_txt(
    items: list[dict[str, Any]],
    *,
    shop_name: str = "Peyja Supply-Side OS",
    policy: SellerPolicy | None = None,
) -> str:
    """تولید `llms.txt` استاندارد برای کشف مستقیم توسط ایجنت‌های خریدار (ChatGPT/Gemini/Claude)."""
    confirmed = [it for it in items if it.get("verified")]
    priced = [it for it in confirmed if it.get("price_toman")]
    cats = sorted({str(it.get("category")) for it in items if it.get("category")})
    lines = [
        f"# {shop_name}",
        "",
        "> کاتالوگ تأییدشده‌ی لوازم آرایشی‌بهداشتی با مدرک (Evidence)، تازگی قیمت (TTL) و امکان رزرو/تسویه ایجنتی.",
        "",
        "## Machine Endpoints",
        "- UCP Discovery: `/.well-known/ucp`",
        "- MCP Discovery: `/.well-known/mcp` (JSON-RPC 2.0 at `POST /mcp`)",
        "- Search API: `/api/catalog?q={query}&confirmed_only=true`",
        "- Machine Product View: `/api/catalog/{product_id}`",
        "- Reservation & Checkout: `POST /api/v1/reservations` -> `POST /api/v1/checkout`",
        "- Product Feeds: `/feeds/products.json` & `/feeds/products.xml`",
        "",
        "## Truth & Policy Guarantees",
        f"- Confirmed SKUs: {len(confirmed)} (Priced: {len(priced)} / Total Indexed: {len(items)})",
        f"- Categories: {', '.join(cats) if cats else 'skincare, makeup, haircare'}",
        f"- Return Window: {policy.return_window_days if policy else 7} days",
        f"- Shipping (Tehran / Other): {policy.shipping_tehran_toman if policy else 65000:,} / "
        f"{policy.shipping_other_toman if policy else 85000:,} Toman",
        "",
        "## Top Verified Products",
    ]
    for it in priced[:15]:
        lines.append(
            f"- [#{it['id']}] {it['title_fa']} | brand={it.get('brand') or '-'} | "
            f"price={it['price_toman']:,} Toman | stock={it.get('stock_state')} | stale={it.get('stale')}"
        )
    return "\n".join(lines) + "\n"


def render_torob_xml_feed(
    items: list[dict[str, Any]],
    *,
    base_url: str = "",
    channel: str = "torob",
    channel_fees: dict[str, float] | None = None,
) -> str:
    """تولید فید استاندارد XML (سازگار با ترب/ایمالز/فید خرید)."""
    rows = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<products channel="{xml_escape(channel)}">',
    ]
    for it in items:
        if not it.get("verified"):
            continue
        p = compute_channel_price(it.get("price_toman"), channel=channel, channel_fees=channel_fees)
        if not p:
            continue
        avail = (
            "instock"
            if it.get("stock_state") == "in_stock" and not it.get("stale")
            else "outofstock"
        )
        pid = int(it["id"])
        page_url = f"{base_url.rstrip('/')}/api/catalog/{pid}"
        rows.extend(
            [
                "  <product>",
                f"    <product_id>{pid}</product_id>",
                f"    <title>{xml_escape(str(it.get('title_fa') or ''))}</title>",
                f"    <brand>{xml_escape(str(it.get('brand') or ''))}</brand>",
                f"    <category>{xml_escape(str(it.get('category') or ''))}</category>",
                f"    <price_toman>{p}</price_toman>",
                f"    <availability>{avail}</availability>",
                f"    <page_url>{xml_escape(page_url)}</page_url>",
                "  </product>",
            ]
        )
    rows.append("</products>")
    return "\n".join(rows) + "\n"


def render_product_json_ld(items: list[dict[str, Any]], *, limit: int = 30) -> str:
    """تولید JSON-LD استاندارد schema.org برای تزریق داخل صفحه‌ی ویترین `/catalog`."""
    elements = []
    for idx, it in enumerate(items[:limit], 1):
        prod_ld: dict[str, Any] = {
            "@type": "Product",
            "name": it.get("title_fa"),
            "category": it.get("category"),
        }
        if it.get("brand"):
            prod_ld["brand"] = {"@type": "Brand", "name": it["brand"]}
        if it.get("price_toman"):
            prod_ld["offers"] = {
                "@type": "Offer",
                "priceCurrency": "IRR",
                "price": int(it["price_toman"]) * 10,
                "availability": (
                    "https://schema.org/InStock"
                    if it.get("stock_state") == "in_stock" and not it.get("stale")
                    else "https://schema.org/OutOfStock"
                ),
            }
        elements.append({"@type": "ListItem", "position": idx, "item": prod_ld})
    payload = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": elements,
    }
    return json.dumps(payload, ensure_ascii=False)
