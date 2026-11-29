"""تست‌های یکپارچه‌ی پلتفرم ۴-سویه، حافظه ۴-لایه، Outbox مقاوم قطعی اینترنت و کارگر زمان‌بند:
- سمت ۱: خدمات به فروشنده (کاتالوگ و سیاست)
- سمت ۲: غرفه‌سازی M5 در باسلام و ترب + درآمد شریک پلتفرمی
- سمت ۳: بازارچه چندفروشگاهی خریداران پیجا (/marketplace) + کارمزد حفاظت خریدار
- سمت ۴: مصرف و صورتحساب سیستم‌های ایجنتی (/api/v1/agents/usage)
- تاب‌آوری: Offline-First Outbox backoff + Worker Cycle + 4-Layer Agent Memory
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from typer.testing import CliRunner

import peyja.db as db_mod
from apps.api.main import app
from apps.cli.main import app as cli_app
from peyja.config import get_settings
from peyja.models import Page, SellerPolicy
from peyja.runtime.memory import load_agent_memory, upsert_agent_memory
from peyja.runtime.queue import OutboxMessage, enqueue_outbox, flush_outbox


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "four_sided.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None
    yield db_path
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None


def test_four_sided_revenue_flywheel_memory_and_outbox(isolated_db) -> None:
    async def _run() -> None:
        await db_mod.ensure_schema()
        factory = db_mod.get_session_factory()
        async with factory() as session:
            p1 = Page(username="beauty_star", account_id="acc-s1", admin_owner="agency-1")
            p2 = Page(username="glow_club", account_id="acc-s2", admin_owner="agency-1")
            session.add_all([p1, p2])
            await session.flush()
            session.add(
                SellerPolicy(
                    page_id=p1.id,
                    autonomy_level="A3",
                    channel_fees={"basalam": 0.08, "torob": 0.03},
                    escrow_enabled=True,
                )
            )
            await session.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as cli:
            # سمت ۱: ورود محصول توسط فروشنده‌های ۱ و ۲
            i1 = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 1,
                    "items_text": "کرم پودر استی لادر قیمت ۲٬۰۰۰٬۰۰۰ تومان",
                    "default_on_hand": 10,
                    "auto_confirm": True,
                },
            )
            i2 = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 2,
                    "items_text": "رژ لب مک قیمت ۹۰۰ هزار تومان",
                    "default_on_hand": 5,
                    "auto_confirm": True,
                },
            )
            assert i1.status_code == 200 and i2.status_code == 200
            vid1 = i1.json()["items"][0]["variant_id"]
            pid1 = i1.json()["items"][0]["product_id"]

            # سمت ۲: غرفه‌سازی روی باسلام و ترب + همگام‌سازی قیمت کانال‌آگاه + گزارش درآمد پلتفرم‌ها
            b_bas = await cli.post(
                "/api/syndication/booths",
                json={"page_id": 1, "platform": "basalam", "booth_handle": "beautystar-shop"},
            )
            b_tor = await cli.post(
                "/api/syndication/booths",
                json={"page_id": 1, "platform": "torob", "booth_handle": "beautystar-torob"},
            )
            assert b_bas.status_code == 200 and b_tor.status_code == 200
            bid1 = b_bas.json()["booth"]["id"]
            bid2 = b_tor.json()["booth"]["id"]

            s1 = await cli.post(f"/api/syndication/booths/{bid1}/sync")
            s2 = await cli.post(f"/api/syndication/booths/{bid2}/sync")
            assert s1.status_code == 200 and s2.status_code == 200
            assert s1.json()["synced_skus_count"] == 1
            # قیمت باسلام با کارمزد ۸٪: round(2_000_000 / 0.92 / 1000) * 1000 = 2_174_000
            assert s1.json()["skus"][0]["price_toman"] == 2_174_000

            rep = await cli.get("/api/syndication/partner-report")
            assert rep.status_code == 200
            assert rep.json()["total_booths"] == 2
            # ۲۵۰ هزار باسلام + ۱۸۰ هزار ترب = ۴۳۰ هزار تومان درآمد سمت ۲
            assert rep.json()["total_partner_revenue_toman"] == 430_000

            # سمت ۳: بازارچه‌ی چندفروشگاهی خریداران پیجا + کارمزد حفاظت خریدار ۱.۵٪
            mp_json = await cli.get("/api/marketplace/search")
            assert mp_json.status_code == 200
            assert mp_json.json()["matched_shops"] == 2
            assert mp_json.json()["count"] == 2

            mp_html = await cli.get("/marketplace")
            assert mp_html.status_code == 200
            assert "بازارچه‌ی لوازم آرایشی پیجا" in mp_html.text

            chk = await cli.post(
                "/api/v1/checkout",
                json={
                    "variant_id": vid1,
                    "quantity": 1,
                    "buyer_id": "buyer-web-1",
                    "buyer_city": "تهران",
                    "channel": "marketplace",
                    "agent_initiated": False,
                    "buyer_fee_pct": 1.5,
                },
            )
            assert chk.status_code == 200
            ord_obj = chk.json()["order"]
            assert ord_obj["buyer_fee_toman"] == 30_000
            assert ord_obj["total_toman"] == 2_000_000 + 65_000 + 30_000

            # پرداخت سفارش و بررسی دفترکل مالی M7
            pi = await cli.post(f"/api/v1/orders/{ord_obj['order_no']}/payment-intent", json={})
            sig = pi.json()["intent"]["signature"]
            auth = pi.json()["intent"]["authority"]
            await cli.post(
                "/api/v1/payments/callback",
                json={
                    "order_no": ord_obj["order_no"],
                    "authority": auth,
                    "status": "OK",
                    "signature": sig,
                },
            )
            fin = await cli.get("/api/seller/finance?page_id=1")
            assert fin.json()["buyer_protection_fees_toman"] == 30_000

            # سمت ۴: ثبت ایجنت خریدار و اجرای چرخه‌ی MCP + گزارش درآمد سیستم‌های ایجنتی
            await cli.post(
                "/api/v1/agents/register",
                json={
                    "agent_id": "external-shop-gpt",
                    "name": "ShopGPT",
                    "fee_per_call_toman": 300,
                },
            )
            mcp_call = await cli.post(
                "/mcp",
                headers={"x-agent-id": "external-shop-gpt"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "get_offer", "arguments": {"product_id": pid1}},
                },
            )
            assert mcp_call.status_code == 200
            usage = await cli.get("/api/v1/agents/usage")
            assert usage.status_code == 200
            assert usage.json()["total_agent_revenue_toman"] >= 300

            # چرخه‌ی کامل worker + حافظه‌ی ۴-لایه
            cyc = await cli.post("/api/seller/worker/cycle")
            assert cyc.status_code == 200
            assert len(cyc.json()["scheduled_pages"]) == 2

        # تست مستقل حافظه‌ی ۴-لایه و Outbox مقاوم در قطعی اینترنت
        async with factory() as session:
            await upsert_agent_memory(
                session,
                page_id=1,
                ig_user_id="cust-99",
                working_patch={"intent": "price_stock"},
                summary_fa="خریدار پوست خشک است و دنبال کرم‌پودر سبک می‌گردد.",
                artifact_patch={"last_product_id": 1},
                preference_patch={"skin_type": "dry"},
            )
            mem = await load_agent_memory(session, page_id=1, ig_user_id="cust-99")
            assert mem["buyer_preferences"]["skin_type"] == "dry"
            assert mem["org_policy"]["autonomy_level"] == "A3"

            ob = await enqueue_outbox(
                session,
                page_id=1,
                channel="dm",
                payload={"text": "سلام", "dry_run": False},
            )

            # دور اول: شبیه‌سازی قطعی اینترنت ← failed با backoff
            async def _fail_once(_m: OutboxMessage) -> bool:
                return False

            r_fail = await flush_outbox(session, _fail_once)
            assert r_fail["retried"] == 1 and ob.status == "failed"

            # دور دوم بدون تاخیر: موفقیت وقتی اینترنت وصل شد
            ob.next_attempt_at = ob.created_at

            async def _ok(_m: OutboxMessage) -> bool:
                return True

            r_ok = await flush_outbox(session, _ok)
            assert r_ok["sent"] == 1 and ob.status == "sent"
            await session.commit()

    asyncio.run(_run())

    # تست CLI جدید: vlm-probe, syndicate, partner-report, agent-usage, worker-cycle
    runner = CliRunner()
    assert runner.invoke(cli_app, ["partner-report"]).exit_code == 0
    assert runner.invoke(cli_app, ["agent-usage"]).exit_code == 0
    assert runner.invoke(cli_app, ["worker-cycle"]).exit_code == 0
    assert runner.invoke(cli_app, ["vlm-probe"]).exit_code == 0
