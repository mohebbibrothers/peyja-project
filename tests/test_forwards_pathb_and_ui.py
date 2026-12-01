"""تست‌های جامع مسیر B (گفتاری + تفکیک بسته‌بندی/حجم/قیمت)، فورواردهای دایرکت اینستاگرام و UI ماژولار."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.api.main import app
from peyja.config import get_settings
from peyja.extract.price_parser import parse_price_fa
from peyja.ingest.declared import ingest_seller_declared
from peyja.loop.dispatcher import extract_forwarded_dm_items, ingest_forwarded_dm_events
from peyja.models import Base, Evidence, Page, Product, RawItem


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("یه کارتون ضد آفتاب 220 میل", None),
        ("یه کارتون ضد آفتاب 220 میل دونه ای ۴۵۰ تومن", 450_000),
        ("یه کارتون ضد آفتاب 220 میل دونه ای پونصد", 500_000),
        ("یه کارتون ضد آفتاب 220 میل دونه ای سیصدو پنجاه تومن", 350_000),
        ("یه کارتون ضد آفتاب 220 میل قیمتش یک میلیون و دویست", 1_200_000),
        ("یه کارتون ضد آفتاب 220 میل ۴ میلیون و پانصد تومن", 4_500_000),
        ("یه کارتون ضد آفتاب 220 میل ۵ میلیون", 5_000_000),
        ("یه کارتون ضد آفتاب 220 میل چهارصد و پنجاه و پنج هزار تومن", 455_000),
        ("یه کارتون ضد آفتاب 220 میل هشتاد و پنج هزار تومن", 85_000),
        ("یه کارتون ضد آفتاب 220 میل قیمتش ۴۸۰ تومنی", 480_000),
        ("با دیجی‌پی در ۴ قسط ۴۲۰ تومنی", None),
        ("جایزه: گیفت کارت ۱ میلیون تومانی برای ۳ نفر", None),
    ],
)
def test_path_b_spoken_and_contextual_prices(text: str, expected: int | None) -> None:
    res = parse_price_fa(text)
    got = res.current.value_toman if res.current else None
    assert got == expected


def test_path_b_declared_clean_title_and_pack_specs(tmp_path, monkeypatch) -> None:
    db_file = tmp_path / "pathb.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("QWEN_BASE_URL", "")
    get_settings.cache_clear()

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as cli:
            r_no_price = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 1,
                    "items_text": "یه کارتون ضد آفتاب 220 میل",
                    "auto_confirm": True,
                },
            )
            assert r_no_price.status_code == 200
            d1 = r_no_price.json()
            assert d1["created"] == 1
            it1 = d1["items"][0]
            assert it1["title_fa"] == "ضد آفتاب"
            assert "کارتون" not in it1["title_fa"]
            assert "220" not in it1["title_fa"]
            assert it1["pack_unit"] == "کارتن"
            assert it1["volume_ml"] == 220
            assert it1["price_toman"] is None
            assert it1["needs_price"] is True
            assert it1["status"] == "candidate"  # قانون صفر

            r_priced = await cli.post(
                "/api/seller/ingest-voice",
                json={
                    "page_id": 2,
                    "items_text": "یه کارتون ضد آفتاب 220 میل ۴ میلیون و پانصد تومن",
                    "auto_confirm": True,
                    "use_llm": False,
                },
            )
            assert r_priced.status_code == 200
            it2 = r_priced.json()["items"][0]
            assert it2["title_fa"] == "ضد آفتاب"
            assert "میلیون" not in it2["title_fa"]
            assert "کارتون" not in it2["title_fa"]
            assert it2["price_toman"] == 4_500_000
            assert it2["volume_ml"] == 220
            assert it2["pack_unit"] == "کارتن"
            assert it2["status"] == "confirmed"

    try:
        asyncio.run(_run())
    finally:
        get_settings.cache_clear()


def test_forwarded_dm_and_conversation_ingestion() -> None:
    async def _run() -> None:
        eng = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        fac = async_sessionmaker(eng, expire_on_commit=False)

        conv_payload = {
            "event_type": "action.conversation_conversations",
            "account_id": "acc-zero-posts",
            "data": {
                "username": "mmohebbi111",
                "conversations": [
                    {
                        "id": "conv-1",
                        "messages": {
                            "data": [
                                {
                                    "id": "m-fwd-1",
                                    "message": "این رو فوروارد کردم موجودی ۱۰ تا قیمت ۵۹۰ تومن",
                                    "attachments": {
                                        "data": [
                                            {
                                                "type": "ig_reel",
                                                "payload": {
                                                    "title": "کرم آبرسان نوتروژینا ۵۰ میل اصل",
                                                    "url": "https://www.instagram.com/reel/FwdReel777/",
                                                    "reel_video_id": "181234567890",
                                                },
                                            }
                                        ]
                                    },
                                },
                                {
                                    "id": "m-fwd-link",
                                    "message": "شامپو ضد ریزش پنتن ۴۰۰ میل https://www.instagram.com/p/C_Shampoo99/ قیمت ۳۴۰ هزار تومان",
                                },
                            ]
                        },
                    }
                ],
            },
        }
        extracted = extract_forwarded_dm_items(conv_payload)
        assert len(extracted) == 2

        async with fac() as s:
            s.add(
                Page(
                    id=1,
                    username="mmohebbi111",
                    account_id="acc-zero-posts",
                    source="official",
                )
            )
            await s.flush()
            res1 = await ingest_forwarded_dm_events(s, conv_payload, enrich_data_api=False)
            assert res1 is not None
            assert res1["forwarded"] == 2
            assert res1["products"] >= 2

            # بازپخش دوباره باید idempotent باشد (تکرار RawItem نسازد)
            res2 = await ingest_forwarded_dm_events(s, conv_payload, enrich_data_api=False)
            assert res2 is not None
            raws = (
                (await s.execute(select(RawItem).where(RawItem.kind == "dm_forward")))
                .scalars()
                .all()
            )
            assert len(raws) == 2
            evs = (
                (await s.execute(select(Evidence).where(Evidence.source_type == "dm_forward")))
                .scalars()
                .all()
            )
            assert len(evs) >= 2
            prods = (await s.execute(select(Product).where(Product.page_id == 1))).scalars().all()
            assert len(prods) >= 2
            assert any(
                p.attributes.get("source_channel") == "dm_forward" for p in prods if p.attributes
            )

            # اطمینان از پاک‌بودن خروجی extract_multi_fa در declared.py روی عنوان
            dec = await ingest_seller_declared(
                s, 1, items_text="یه کارتون ضد آفتاب 220 میل قیمتش یک میلیون و دویست"
            )
            assert dec["items"][0]["price_toman"] == 1_200_000
            assert dec["items"][0]["title_fa"] == "ضد آفتاب"
        await eng.dispose()

    asyncio.run(_run())


def test_webhook_and_sync_forwards_and_modular_ui(tmp_path, monkeypatch) -> None:
    db_file = tmp_path / "ui_fwd.db"
    secret = "test_secret_12345"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("BOXAPI_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("CATALOG_AUTO_REPLY", "false")
    monkeypatch.setenv("QWEN_BASE_URL", "")
    get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            payload = {
                "event_id": "evt-fwd-mmo-1",
                "event_type": "message_echoes",
                "account_id": "01a1f2e8-ef75-72e6-8c43-5e68c1e7db3f",
                "data": {
                    "username": "mmohebbi111",
                    "messaging": [
                        {
                            "sender": {"id": "17841429538161969"},
                            "recipient": {"id": "7770001"},
                            "timestamp": 1760000001000,
                            "message": {
                                "mid": "mid-fwd-echo-1",
                                "is_echo": True,
                                "text": "قیمت ۶۸۰ تومن",
                                "attachments": [
                                    {
                                        "type": "ig_post",
                                        "payload": {
                                            "title": "کرم ضد آفتاب لاروش پوزای ۵۰ میل",
                                            "url": "https://www.instagram.com/p/C_LrpTest50/",
                                            "ig_post_id": "18888888888",
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                },
            }
            raw_body = json.dumps(payload).encode("utf-8")
            ts = str(int(time.time()))
            sig = (
                "sha256="
                + hmac.new(
                    secret.encode("utf-8"), f"{ts}.".encode() + raw_body, hashlib.sha256
                ).hexdigest()
            )
            r_wh = client.post(
                "/webhooks/boxapi",
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    "X-BoxApi-Signature": sig,
                    "X-BoxApi-Timestamp": ts,
                    "X-BoxApi-Event-Id": "evt-fwd-mmo-1",
                },
            )
            assert r_wh.status_code == 200

            r_sync = client.post("/api/seller/sync-official-forwards", json={"page_id": 1})
            assert r_sync.status_code == 200
            assert r_sync.json()["replayed_forwards"] >= 1

            # صفحات HTML و محتوای ماژولار UI
            r_home_html = client.get("/", headers={"Accept": "text/html"})
            assert r_home_html.status_code == 200
            assert 'dir="rtl"' in r_home_html.text
            assert "پیجا" in r_home_html.text

            r_home_json = client.get("/", headers={"Accept": "application/json"})
            assert r_home_json.status_code == 200
            assert r_home_json.json()["service"] == "peyja"

            r_cat = client.get("/catalog")
            assert r_cat.status_code == 200
            assert "فوروارد دایرکت" in r_cat.text
            assert "buyModal" in r_cat.text
            assert "application/ld+json" in r_cat.text

            r_mp = client.get("/marketplace")
            assert r_mp.status_code == 200
            assert "بازارچه‌ی لوازم آرایشی پیجا" in r_mp.text

            r_dash = client.get("/dashboard", params={"page_id": 1})
            assert r_dash.status_code == 200
            assert "همگام‌سازی فورواردهای اینستاگرام" in r_dash.text
            assert "رادار قیمت و بازیابی فروش" in r_dash.text
            assert 'id="dec-audio"' in r_dash.text

            r_trust = client.get("/trust/1")
            assert r_trust.status_code == 200
            assert "پاسپورت اعتماد" in r_trust.text
    finally:
        get_settings.cache_clear()
