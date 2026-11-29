"""سرور MCP استاندارد per-tenant (JSON-RPC 2.0) + احراز هویت Web Bot Auth (بخش ۹.۳ و ۹.۵ سند نهایی).

ابزارهای روز اول با برچسب اثر (`read`/`write`/`money`) و رتبه‌ی مجوز (`P0`–`P3`):
  - search_products (P0, read)
  - get_offer (P0, read) — با قیمت کانال‌آگاه و x_rasta_evidence
  - check_stock (P0, read)
  - get_policies (P0, read)
  - create_reservation (P2, write)
  - create_order (P3, money) — با dry_run و idempotency_key
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from peyja.catalog_query import query_catalog
from peyja.commerce.channels import build_product_machine_view
from peyja.commerce.orders import (
    OrderError,
    create_order,
    create_reservation,
    request_order_return,
    serialize_order,
)
from peyja.commerce.trust import compute_trust_passport
from peyja.runtime.knowledge import get_or_create_seller_policy
from peyja.runtime.verifier import record_agent_audit

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_products",
        "description": "جستجوی کاتالوگ محصولات با مدرک (Evidence)، قیمت و وضعیت تازگی TTL.",
        "annotations": {"permission_tier": "P0", "effect": "read", "readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string"},
                "confirmed_only": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "get_offer",
        "description": "دریافت نمای کامل ماشینی محصول (قیمت کانال‌آگاه، شواهد، تازگی، قیمت per-agent و امتیاز اعتماد فروشنده).",
        "annotations": {"permission_tier": "P0", "effect": "read", "readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "required": ["product_id"],
            "properties": {
                "product_id": {"type": "integer"},
                "channel": {"type": "string", "default": "mcp"},
                "agent_id": {"type": "string"},
                "agent_discount_pct": {"type": "number", "default": 0.0},
            },
        },
    },
    {
        "name": "check_stock",
        "description": "بررسی سریع وضعیت موجودی و نیاز به تأیید تازگی برای یک محصول.",
        "annotations": {"permission_tier": "P0", "effect": "read", "readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "required": ["product_id"],
            "properties": {"product_id": {"type": "integer"}},
        },
    },
    {
        "name": "get_policies",
        "description": "دریافت سیاست‌های ساختاریافته‌ی فروشنده (ارسال، مرجوعی، تسویه امانی) به عنوان داده.",
        "annotations": {"permission_tier": "P0", "effect": "read", "readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {"page_id": {"type": "integer", "default": 1}},
        },
    },
    {
        "name": "create_reservation",
        "description": "رزرو کوتاه‌مدت موجودی روی واریانت تأییدشده با کلید Idempotency.",
        "annotations": {"permission_tier": "P2", "effect": "write", "idempotentHint": True},
        "inputSchema": {
            "type": "object",
            "required": ["variant_id", "buyer_ref"],
            "properties": {
                "variant_id": {"type": "integer"},
                "quantity": {"type": "integer", "default": 1},
                "buyer_ref": {"type": "string"},
                "ttl_minutes": {"type": "integer", "default": 15},
                "idempotency_key": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "create_order",
        "description": "ایجاد سفارش قطعی با محاسبه‌ی کد-محور قیمت و ثبت رویداد مالی (money + dry_run).",
        "annotations": {"permission_tier": "P3", "effect": "money", "destructiveHint": False},
        "inputSchema": {
            "type": "object",
            "required": ["buyer_id"],
            "properties": {
                "variant_id": {"type": "integer"},
                "reservation_id": {"type": "integer"},
                "quantity": {"type": "integer", "default": 1},
                "buyer_id": {"type": "string"},
                "buyer_city": {"type": "string", "default": "تهران"},
                "idempotency_key": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "request_return",
        "description": "ثبت درخواست مرجوعی یا اختلاف سفارش همراه با شواهد (P2, write).",
        "annotations": {"permission_tier": "P2", "effect": "write", "idempotentHint": True},
        "inputSchema": {
            "type": "object",
            "required": ["order_no", "reason"],
            "properties": {
                "order_no": {"type": "string"},
                "reason": {"type": "string"},
                "evidence": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
]

_TOOL_META = {t["name"]: t["annotations"] for t in MCP_TOOLS}


def verify_web_bot_auth(headers: dict[str, str] | None = None) -> dict[str, Any]:
    """تشخیص و اعتبارسنجی اولیه امضای Web Bot Auth (IETF RFC 9421) یا شناسه ایجنت."""
    hdr = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    sig_input = hdr.get("signature-input") or ""
    signature = hdr.get("signature") or ""
    agent_id = hdr.get("x-agent-id") or hdr.get("user-agent") or "anonymous-agent"
    signed = bool(sig_input and signature)
    return {
        "signed": signed,
        "agent_id": agent_id[:96],
        "tier": "verified_agent" if signed else "public",
    }


async def _exec_mcp_tool(
    session: AsyncSession,
    name: str,
    args: dict[str, Any],
    *,
    bot_auth: dict[str, Any],
) -> tuple[dict[str, Any], int | None, str]:
    """اجرای یک ابزار MCP با ممیزی خودکار در AgentActionAudit."""
    if name == "search_products":
        items = await query_catalog(
            session,
            q=str(args.get("query") or ""),
            category=args.get("category"),
            confirmed_only=bool(args.get("confirmed_only", True)),
            limit=max(1, min(50, int(args.get("limit") or 10))),
        )
        return {"count": len(items), "items": items}, None, "pass"

    if name == "get_offer":
        pid = int(args["product_id"])
        items = await query_catalog(session, product_id=pid, include_rejected=False, limit=1)
        if not items:
            raise OrderError("product_not_found", "محصول پیدا نشد.")
        item = items[0]
        page_id = int(item["page_id"])
        pol = await get_or_create_seller_policy(session, page_id)
        trust = await compute_trust_passport(session, page_id)
        view = build_product_machine_view(
            item,
            policy=pol,
            trust=trust,
            channel=str(args.get("channel") or "mcp"),
            agent_discount_pct=float(args.get("agent_discount_pct") or 0.0),
        )
        return view, page_id, "pass"

    if name == "check_stock":
        pid = int(args["product_id"])
        items = await query_catalog(session, product_id=pid, include_rejected=False, limit=1)
        if not items:
            raise OrderError("product_not_found", "محصول پیدا نشد.")
        item = items[0]
        return (
            {
                "product_id": pid,
                "variant_id": item.get("variant_id"),
                "verified": item.get("verified"),
                "stock_state": item.get("stock_state"),
                "stale": item.get("stale"),
                "available_for_order": bool(
                    item.get("verified")
                    and item.get("price_toman")
                    and item.get("stock_state") == "in_stock"
                    and not item.get("stale")
                ),
            },
            int(item["page_id"]),
            "pass",
        )

    if name == "get_policies":
        page_id = int(args.get("page_id") or 1)
        pol = await get_or_create_seller_policy(session, page_id)
        return (
            {
                "page_id": page_id,
                "autonomy_level": pol.autonomy_level,
                "kill_switch": pol.kill_switch,
                "return_window_days": pol.return_window_days,
                "shipping_tehran_toman": pol.shipping_tehran_toman,
                "shipping_other_toman": pol.shipping_other_toman,
                "free_shipping_threshold_toman": pol.free_shipping_threshold_toman,
                "escrow_enabled": pol.escrow_enabled,
                "extra_policies": pol.policies_json,
            },
            page_id,
            "pass",
        )

    if name == "create_reservation":
        if args.get("dry_run"):
            return (
                {
                    "dry_run": True,
                    "would_reserve": True,
                    "variant_id": int(args["variant_id"]),
                    "quantity": int(args.get("quantity") or 1),
                },
                None,
                "pass",
            )
        rsv = await create_reservation(
            session,
            variant_id=int(args["variant_id"]),
            quantity=int(args.get("quantity") or 1),
            buyer_ref=str(args["buyer_ref"]),
            channel="mcp",
            ttl_minutes=int(args.get("ttl_minutes") or 15),
            idempotency_key=args.get("idempotency_key"),
        )
        return (
            {
                "reservation_id": rsv.id,
                "variant_id": rsv.variant_id,
                "quantity": rsv.quantity,
                "status": rsv.status,
                "expires_at": rsv.expires_at.isoformat() if rsv.expires_at else None,
            },
            None,
            "pass",
        )

    if name == "create_order":
        if args.get("dry_run"):
            return (
                {
                    "dry_run": True,
                    "would_create_order": True,
                    "buyer_id": str(args["buyer_id"]),
                    "agent_id": bot_auth["agent_id"],
                },
                None,
                "pass",
            )
        order = await create_order(
            session,
            variant_id=int(args["variant_id"]) if args.get("variant_id") is not None else None,
            reservation_id=(
                int(args["reservation_id"]) if args.get("reservation_id") is not None else None
            ),
            quantity=int(args.get("quantity") or 1),
            buyer_id=str(args["buyer_id"]),
            buyer_city=str(args.get("buyer_city") or "تهران"),
            channel="mcp",
            agent_id=bot_auth["agent_id"],
            agent_initiated=True,
            idempotency_key=args.get("idempotency_key"),
        )
        return serialize_order(order), order.page_id, "pass"

    if name == "request_return":
        order = await request_order_return(
            session,
            str(args["order_no"]),
            reason=str(args["reason"]),
            evidence=[str(x) for x in (args.get("evidence") or [])],
            actor=bot_auth["agent_id"],
        )
        return serialize_order(order), order.page_id, "pass"

    raise OrderError("unknown_tool", f"ابزار ناشناخته: {name}")


async def dispatch_mcp_jsonrpc(
    session: AsyncSession,
    req: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    raw_body: bytes | None = None,
) -> dict[str, Any]:
    """پیاده‌سازی کامل JSON-RPC 2.0 برای پروتکل MCP + کنترل امضای رمزنگاری RFC 9421 و Metering."""
    import json

    from peyja.agentic.a2a import verify_and_meter_agent_request

    rpc_id = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}
    bot_auth = verify_web_bot_auth(headers)

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2025-11-25",
                "serverInfo": {"name": "peyja-mcp", "version": "0.6.0"},
                "capabilities": {"tools": {"listChanged": False}},
                "webBotAuth": bot_auth,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        meta = _TOOL_META.get(name, {"permission_tier": "P0", "effect": "read"})
        try:
            if headers:
                eff_bytes = raw_body if raw_body is not None else json.dumps(req).encode("utf-8")
                metered = await verify_and_meter_agent_request(
                    session,
                    headers=headers,
                    method="POST",
                    path="/mcp",
                    body_bytes=eff_bytes,
                    protocol="mcp",
                    action=name,
                )
                bot_auth = {**bot_auth, **metered}
            data, page_id, verdict = await _exec_mcp_tool(session, name, args, bot_auth=bot_auth)
            await record_agent_audit(
                session,
                page_id=page_id,
                agent_name="mcp",
                tool_name=name,
                permission_tier=meta["permission_tier"],
                effect=meta["effect"],
                verifier_verdict=verdict,
                verifier_reason=f"web_bot_auth={bot_auth['tier']}",
                payload={"args": args, "agent": bot_auth},
            )
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"isError": False, "structuredContent": data},
            }
        except OrderError as err:
            await record_agent_audit(
                session,
                page_id=None,
                agent_name="mcp",
                tool_name=name,
                permission_tier=meta["permission_tier"],
                effect=meta["effect"],
                verifier_verdict="blocked",
                verifier_reason=err.message,
                payload={"args": args, "error": err.code},
            )
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"isError": True, "error": {"code": err.code, "message": err.message}},
            }

    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }
