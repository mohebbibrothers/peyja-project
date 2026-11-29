"""تست‌های جامع گام بعد از FINAL-PROPOSAL:
- M1 Entity Resolution (dedup در ExtractionPipeline)
- M5 قفل موجودی on_hand + آزادسازی رزرو منقضی + قیمت per-agent
- Path B اعلام‌محور فروشنده (/api/seller/ingest-declared + CLI)
- M7 درگاه IPG امضاشده (Payment Intent + Callback HMAC) + دفترکل سود/کارمزد + request_return در MCP
- L4/L7: حذف PII پیش از LLM، مسیریاب نیت، Meta Handoff، خروجی کامل داده (No Lock-in) و آژانس
"""

from __future__ import annotations

import asyncio
import datetime as dt

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

import peyja.db as db_mod
from apps.api.main import app
from apps.cli.main import app as cli_app
from peyja.catalog_query import query_catalog, render_storefront_html
from peyja.commerce.channels import build_product_machine_view
from peyja.commerce.orders import release_expired_reservations
from peyja.config import get_settings
from peyja.extract.pipeline import ExtractionPipeline, build_canonical_key
from peyja.loop.dispatcher import classify_events
from peyja.loop.reply import build_catalog_auto_reply
from peyja.models import (
    Evidence,
    InventoryReservation,
    Offer,
    Page,
    Product,
    RawItem,
    Variant,
    utcnow,
)
from peyja.runtime.verifier import redact_pii, route_intent


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "supply_next.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None
    yield db_path
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None


def test_m1_entity_resolution_merges_duplicate_posts(isolated_db) -> None:
    async def _run() -> None:
        await db_mod.ensure_schema()
        assert build_canonical_key(brand="گارنیر", product_name="میسلار واتر", category="skincare")
        assert build_canonical_key(brand=None, product_name="محصول", category="skincare") is None

        factory = db_mod.get_session_factory()
        async with factory() as session:
            page = Page(username="cosmetic_shop", account_id="acc-m1", admin_owner="agency-alpha")
            session.add(page)
            await session.flush()

            r1 = RawItem(
                page_id=page.id,
                kind="post",
                ig_id="post_m1_1",
                raw={"caption": "میسلار واتر گارنیر ۴۰۰ میل قیمت 450 هزار تومان"},
            )
            r2 = RawItem(
                page_id=page.id,
                kind="reel",
                ig_id="post_m1_2",
                raw={"caption": "شارژ مجدد میسلار واتر گارنیر قیمت جدید 490 هزار تومان"},
            )
            session.add_all([r1, r2])
            await session.flush()

            pipe = ExtractionPipeline(session, ai=None)
            s1 = await pipe.process_raw_item(r1, page.id)
            s2 = await pipe.process_raw_item(r2, page.id)
            await session.commit()

            prods = (
                (await session.execute(select(Product).where(Product.page_id == page.id)))
                .scalars()
                .all()
            )
            offers = (await session.execute(select(Offer))).scalars().all()
            evs = (await session.execute(select(Evidence))).scalars().all()

        assert s1["products"] == 1
        assert s2["merged"] == 1 and s2["products"] == 0
        assert len(prods) == 1
        assert len(offers) == 2
        assert {e.source_id for e in evs} == {"post_m1_1", "post_m1_2"}

    asyncio.run(_run())


def test_path_b_stock_lock_payment_return_and_agency(isolated_db) -> None:
    async def _run() -> None:
        await db_mod.ensure_schema()
        factory = db_mod.get_session_factory()
        async with factory() as session:
            session.add(Page(username="shop_one", account_id="acc-101", admin_owner="admin-reza"))
            await session.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as cli:
            # ۱) مسیر B اعلام‌محور فروشنده با موجودی دقیق on_hand=2
            ing = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 1,
                    "items_text": "سرم ویتامین سی گارنیر قیمت ۵۰۰ هزار تومان\nبادی اسپلش ویکتوریا سکرت قیمت ۴۰۰ هزار تومان",
                    "default_on_hand": 2,
                    "auto_confirm": True,
                },
            )
            assert ing.status_code == 200
            d_ing = ing.json()
            assert d_ing["created"] == 2
            first_item = d_ing["items"][0]
            assert first_item["on_hand"] == 2
            assert first_item["status"] == "confirmed"
            vid = first_item["variant_id"]
            pid = first_item["product_id"]

            # ۲) جلوگیری از بیش‌فروشی: رزرو ۳ عدد وقتی on_hand=2 باید شکست بخورد
            bad_rsv = await cli.post(
                "/api/v1/reservations",
                json={"variant_id": vid, "quantity": 3, "buyer_ref": "u1"},
            )
            assert bad_rsv.status_code == 400
            assert bad_rsv.json()["detail"]["code"] == "insufficient_stock"

            # ۳) رزرو ۱ عدد، ثبت سفارش، سپس تلاش رزرو ۲ عدد دیگر (موجودی مانده ۱ است → رد)
            ok_rsv = await cli.post(
                "/api/v1/reservations",
                json={
                    "variant_id": vid,
                    "quantity": 1,
                    "buyer_ref": "u2",
                    "idempotency_key": "r-ok",
                },
            )
            assert ok_rsv.status_code == 200
            rsv_id = ok_rsv.json()["reservation"]["id"]

            ord_res = await cli.post(
                "/api/v1/checkout",
                json={
                    "reservation_id": rsv_id,
                    "buyer_id": "u2",
                    "buyer_city": "تهران",
                    "channel": "mcp",
                    "agent_id": "chatgpt-shop",
                    "idempotency_key": "ord-ok",
                },
            )
            assert ord_res.status_code == 200
            order = ord_res.json()["order"]
            order_no = order["order_no"]

            rsv_too_many = await cli.post(
                "/api/v1/reservations",
                json={"variant_id": vid, "quantity": 2, "buyer_ref": "u3"},
            )
            assert rsv_too_many.status_code == 400

            # ۴) درگاه IPG امضاشده (Intent + Callback Verification)
            pi_res = await cli.post(
                f"/api/v1/orders/{order_no}/payment-intent", json={"sandbox": True}
            )
            assert pi_res.status_code == 200
            intent = pi_res.json()["intent"]
            assert intent["amount_toman"] == order["total_toman"]

            # امضای دست‌کاری‌شده رد می‌شود
            bad_cb = await cli.post(
                "/api/v1/payments/callback",
                json={
                    "order_no": order_no,
                    "authority": intent["authority"],
                    "status": "OK",
                    "signature": "forged",
                },
            )
            assert bad_cb.status_code == 400

            ok_cb = await cli.post(
                "/api/v1/payments/callback",
                json={
                    "order_no": order_no,
                    "authority": intent["authority"],
                    "status": "OK",
                    "signature": intent["signature"],
                },
            )
            assert ok_cb.status_code == 200
            assert ok_cb.json()["order"]["status"] == "paid"

            # ۵) ارسال و مرجوعی از طریق MCP `request_return`
            tr_ship = await cli.post(
                f"/api/v1/orders/{order_no}/transition",
                json={"to_status": "shipped", "tracking_code": "POST-9988"},
            )
            assert tr_ship.status_code == 200

            mcp_ret = await cli.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 44,
                    "method": "tools/call",
                    "params": {
                        "name": "request_return",
                        "arguments": {
                            "order_no": order_no,
                            "reason": "پمپ محصول آسیب دیده",
                            "evidence": ["photo_1.jpg"],
                        },
                    },
                },
            )
            assert mcp_ret.status_code == 200
            assert mcp_ret.json()["result"]["structuredContent"]["status"] == "returned"

            # ۶) قیمت per-agent در get_offer
            offer_res = await cli.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 45,
                    "method": "tools/call",
                    "params": {
                        "name": "get_offer",
                        "arguments": {"product_id": pid, "agent_discount_pct": 10.0},
                    },
                },
            )
            assert offer_res.status_code == 200
            sc = offer_res.json()["result"]["structuredContent"]
            assert sc["availability"]["on_hand"] == 1
            # سقف کریدور تخفیف پیش‌فرض ۵٪ است؛ تخفیف ۱۰٪ ایجنت خودکار به ۵٪ محدود می‌شود
            assert sc["price"]["agent_discount_pct"] == 5.0
            assert sc["price"]["amount_toman"] == 475_000

            # ۷) دفترکل مالی M7، خروجی کامل داده (No Lock-in) و کنسول آژانس M8
            fin = await cli.get("/api/seller/finance?page_id=1")
            assert fin.status_code == 200
            assert fin.json()["refunded_or_disputed_toman"] == order["total_toman"]

            exp = await cli.get("/api/seller/export?page_id=1")
            assert exp.status_code == 200
            exp_json = exp.json()
            assert exp_json["schema_version"] == "peyja-export-v1"
            assert len(exp_json["products"]) == 2
            assert len(exp_json["audits"]) >= 2

            replay_ref = exp_json["audits"][0]["replay_ref"]
            rep = await cli.get(f"/api/seller/audit/{replay_ref}")
            assert rep.status_code == 200
            assert rep.json()["replay_ref"] == replay_ref

            ag = await cli.get("/api/agency/overview?admin_owner=admin-reza")
            assert ag.status_code == 200
            assert ag.json()["managed_pages"] == 1

    asyncio.run(_run())

    # بررسی CLIهای مسیر B و دفترکل مالی
    runner = CliRunner()
    c1 = runner.invoke(
        cli_app,
        ["ingest-declared", "--text", "ضدآفتاب لاروش پوزای قیمت ۷۵۰ هزار تومان", "--auto-confirm"],
    )
    assert c1.exit_code == 0, c1.output
    c2 = runner.invoke(cli_app, ["finance", "--page-id", "1"])
    assert c2.exit_code == 0, c2.output


def test_pii_redaction_intent_router_handoff_and_expired_sweep(isolated_db) -> None:
    masked, n = redact_pii("شماره من 09123456789 کارت 6037-9971-1234-5678 و ایمیل a@b.ir است")
    assert n == 3
    assert "09123456789" not in masked
    assert "6037" not in masked

    assert route_intent("سفارش عمده و کارتنی می‌خوام")["intent"] == "escalation"
    assert route_intent("بسته‌ام شکسته و مرجوع می‌خوام")["intent"] == "return_complaint"
    assert route_intent("کد رهگیری سفارشم PJ-ABCD1234 چیه")["intent"] == "order_status"

    # طبقه‌بندی Meta Business Agent Handoff
    evs = classify_events(
        {
            "event_type": "business_agent.handoff",
            "account_id": "acc-meta-1",
            "data": {"sender": {"id": "buyer-77"}, "summary": "درخواست تکمیل خرید"},
        }
    )
    assert len(evs) == 1 and evs[0].kind == "handoff"

    async def _run() -> None:
        await db_mod.ensure_schema()
        factory = db_mod.get_session_factory()
        async with factory() as session:
            pg = Page(username="h_shop", account_id="acc-meta-1")
            session.add(pg)
            await session.flush()

            # تست ارجاع ساختاری از build_catalog_auto_reply برای درخواست مرجوعی
            ev_ret = classify_events(
                {
                    "event_type": "messaging",
                    "account_id": "acc-meta-1",
                    "data": {
                        "messaging": [
                            {
                                "sender": {"id": "buyer-88"},
                                "message": {"text": "کالا خراب رسیده مرجوع"},
                            }
                        ]
                    },
                }
            )[0]
            rep, _ = await build_catalog_auto_reply(
                session, ev_ret, fallback_text="", use_catalog=True
            )
            assert rep is not None
            assert rep.rule_id == "handoff_return_complaint"

            # تست آزادسازی رزرو منقضی‌شده
            p = Product(page_id=pg.id, title_fa="تست", status="confirmed")
            session.add(p)
            await session.flush()
            v = Variant(product_id=p.id, on_hand=5)
            session.add(v)
            await session.flush()
            session.add(
                InventoryReservation(
                    variant_id=v.id,
                    quantity=2,
                    buyer_ref="x",
                    channel="mcp",
                    idempotency_key="exp-1",
                    status="active",
                    expires_at=utcnow() - dt.timedelta(minutes=5),
                )
            )
            await session.flush()
            swept = await release_expired_reservations(session)
            assert swept == 1

            items = await query_catalog(session, page_id=pg.id)
            html_out = render_storefront_html(items)
            assert "buyModal" in html_out
            view = build_product_machine_view(
                {"id": 1, "price_toman": 100_000, "stock_state": "in_stock"}
            )
            assert "on_hand" in view["availability"]

    asyncio.run(_run())


def test_storefront_html_checkout_js_served(isolated_db) -> None:
    cli = TestClient(app)
    r = cli.get("/catalog")
    assert r.status_code == 200
    assert "/api/v1/reservations" in r.text
