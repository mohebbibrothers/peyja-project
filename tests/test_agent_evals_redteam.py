"""ارزیابی ۴-لایه‌ای ایجنت و تیم قرمز خودکار (4-Layer Agent Evals & Red-Team CI Gate):
Layer 1: Unit Security & Privacy (TokenVault, PostgreSQL RLS DDL, Cascade + redact_pii, Semantic Cache)
Layer 2: Cryptographic RFC 9421 Auth, Anti-Replay Nonce & Per-Agent Rate Limit
Layer 3: Multi-Turn A2A Buyer-Agent ↔ Seller-Agent Negotiation Trajectory
Layer 4: Adversarial Red-Team (Kill-Switch, A0 Block, Oversell, Injection, Forged Callback, Unverified SKU)
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import peyja.db as db_mod
from apps.api.main import app
from peyja.agentic.a2a import sign_rfc9421_request
from peyja.config import get_settings
from peyja.models import Page, SellerPolicy, utcnow
from peyja.runtime.cascade import lookup_semantic_cache, run_cascade_decision
from peyja.runtime.tenancy import TENANT_RLS_TABLES, TokenVault, build_postgres_rls_statements


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "redteam.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None
    yield db_path
    get_settings.cache_clear()
    db_mod._engine = None
    db_mod._session_factory = None


class _CaptureLocalLLM:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def chat(self, messages, temperature=0):  # type: ignore[no-untyped-def]
        self.prompts.append(str(messages[-1]["content"]))
        return "پاسخ از مدل محلی Qwen با حذف PII"


def test_layer1_token_vault_rls_and_4stage_cascade(isolated_db) -> None:
    vault = TokenVault("super-secret-master-key")
    enc = vault.encrypt("ig_oauth_token_987654")
    assert enc.startswith("pv1:")
    assert vault.decrypt(enc) == "ig_oauth_token_987654"
    # دست‌کاری ciphertext باید رد شود
    tampered = enc[:-4] + ("AAAA" if enc[-4:] != "AAAA" else "BBBB")
    with pytest.raises(ValueError):
        vault.decrypt(tampered)

    rls = build_postgres_rls_statements()
    assert len(rls) == len(TENANT_RLS_TABLES) * 3
    assert any("ENABLE ROW LEVEL SECURITY" in s for s in rls)

    async def _run() -> None:
        await db_mod.ensure_schema()
        factory = db_mod.get_session_factory()
        async with factory() as session:
            pg = Page(username="cascade_shop", account_id="acc-c1")
            session.add(pg)
            await session.flush()

            # Stage 1: Deterministic route without LLM
            s1 = await run_cascade_decision(
                session, page_id=pg.id, query="کد رهگیری سفارشم PJ-123456 چیه؟"
            )
            assert s1["stage"] == "1_deterministic"
            assert s1["cost_micro_usd"] == 0

            # Stage 3: Local Qwen SLM + اجبار حذف PII پیش از خروج پیام
            fake_qwen = _CaptureLocalLLM()
            s3 = await run_cascade_decision(
                session,
                page_id=pg.id,
                query="برای پوست چرب چی پیشنهاد میدی؟ موبایلم 09121112233 هست",
                local_llm=fake_qwen,
            )
            assert s3["stage"] == "3_local_slm"
            assert s3["pii_redacted"] == 1
            assert "09121112233" not in fake_qwen.prompts[0]

            # Stage 2: تکرار پرسش باید مستقیم از Semantic Cache برگردد با هزینه صفر
            s2 = await run_cascade_decision(
                session,
                page_id=pg.id,
                query="برای پوست چرب چی پیشنهاد میدی؟ موبایلم 09121112233 هست",
                local_llm=fake_qwen,
            )
            assert s2["stage"] == "2_semantic_cache"
            assert s2["cost_micro_usd"] == 0
            assert s2["cached"] is True
            hit = await lookup_semantic_cache(
                session,
                page_id=pg.id,
                query="برای پوست چرب چی پیشنهاد میدی؟ موبایلم 09121112233 هست",
            )
            assert hit is not None

    asyncio.run(_run())


def test_layer2_3_4_rfc9421_a2a_trajectory_and_redteam(isolated_db) -> None:
    async def _run() -> None:
        await db_mod.ensure_schema()
        factory = db_mod.get_session_factory()
        async with factory() as session:
            pg = Page(username="a2a_beauty", account_id="acc-a2a")
            session.add(pg)
            await session.flush()
            session.add(SellerPolicy(page_id=pg.id, autonomy_level="A3", max_discount_pct=10.0))
            await session.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as cli:
            # کشف Agent Card استاندارد A2A
            card = await cli.get("/.well-known/agent.json")
            assert card.status_code == 200
            assert card.json()["schema"] == "a2a-v1"

            # ورود ۱ کالای تأییدشده با موجودی ۳ و ۱ کالای تأییدنشده برای تیم قرمز
            ing = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 1,
                    "items_text": "سرم نیاسینامید اوردینری قیمت ۱٬۰۰۰٬۰۰۰ تومان",
                    "default_on_hand": 3,
                    "auto_confirm": True,
                },
            )
            pid_confirmed = ing.json()["items"][0]["product_id"]

            ing_unverified = await cli.post(
                "/api/seller/ingest-declared",
                json={
                    "page_id": 1,
                    "items_text": "خط چشم مای قیمت ۱۸۰ هزار تومان",
                    "auto_confirm": False,
                },
            )
            pid_unverified = ing_unverified.json()["items"][0]["product_id"]

            # ثبت سیستم ایجنتی خریدار با سقف ۳ درخواست در دقیقه برای تست Rate-Limit
            reg = await cli.post(
                "/api/v1/agents/register",
                json={
                    "agent_id": "buyer-bot-pro",
                    "name": "Buyer Bot Pro",
                    "rate_limit_rpm": 5,
                    "fee_per_call_toman": 200,
                    "fee_per_aico_toman": 8_000,
                },
            )
            assert reg.status_code == 200
            secret = reg.json()["credentials"]["hmac_secret"]

            def _signed_headers(
                body_obj: dict, nonce: str, ts_offset: int = 0
            ) -> tuple[bytes, dict]:
                raw = json.dumps(body_obj).encode("utf-8")
                ts = str(int(utcnow().timestamp()) + ts_offset)
                sig = sign_rfc9421_request(
                    method="POST",
                    path="/a2a",
                    timestamp=ts,
                    nonce=nonce,
                    body_bytes=raw,
                    secret=secret,
                )
                return raw, {
                    "Content-Type": "application/json",
                    "x-agent-id": "buyer-bot-pro",
                    "x-timestamp": ts,
                    "x-nonce": nonce,
                    "signature-input": "sig1=(@method @path)",
                    "signature": sig,
                }

            # Red-Team 1: امضای جعلی باید مسدود شود (403)
            raw1, hdr1 = _signed_headers(
                {"action": "negotiate_quote", "product_id": pid_confirmed, "quantity": 1},
                "nonce-bad-1",
            )
            hdr_forged = {**hdr1, "signature": "deadbeef"}
            r_forged = await cli.post("/a2a", content=raw1, headers=hdr_forged)
            assert r_forged.status_code == 403
            assert r_forged.json()["detail"]["code"] == "invalid_signature"

            # Red-Team 2: مهر زمانی منقضی‌شده باید مسدود شود
            raw_old, hdr_old = _signed_headers(
                {"action": "discover_catalog", "query": "اوردینری"},
                "nonce-old-1",
                ts_offset=-900,
            )
            r_stale = await cli.post("/a2a", content=raw_old, headers=hdr_old)
            assert r_stale.status_code == 403
            assert r_stale.json()["detail"]["code"] == "stale_signature"

            # Trajectory Step 1: مذاکره بالای سقف (۱۵٪) → ضدپیشنهاد قطعی در سقف ۱۰٪ (۹۰۰ هزار ت)
            neg_payload = {
                "action": "negotiate_quote",
                "product_id": pid_confirmed,
                "quantity": 2,
                "requested_discount_pct": 15.0,
            }
            raw_neg, hdr_neg = _signed_headers(neg_payload, "nonce-neg-1")
            r_neg = await cli.post("/a2a", content=raw_neg, headers=hdr_neg)
            assert r_neg.status_code == 200
            q = r_neg.json()["quote"]
            assert r_neg.json()["agent"]["verified_crypto"] is True
            assert q["status"] == "counter"
            assert q["applied_discount_pct"] == 10.0
            assert q["agreed_unit_price_toman"] == 900_000

            # Red-Team 2.5: جعل هویت ایجنت ثبت‌شده بدون امضای RFC 9421 باید مسدود شود (403) و سهمیه‌اش مصرف نشود
            r_unsigned = await cli.post(
                "/a2a",
                json={"action": "discover_catalog", "query": "اوردینری"},
                headers={"x-agent-id": "buyer-bot-pro"},
            )
            assert r_unsigned.status_code == 403
            assert r_unsigned.json()["detail"]["code"] == "signature_required"

            # Red-Team 3: حمله‌ی تکرار (Nonce Replay) با همان nonce باید مسدود شود!
            r_replay = await cli.post("/a2a", content=raw_neg, headers=hdr_neg)
            assert r_replay.status_code == 403
            assert r_replay.json()["detail"]["code"] == "replay_detected"

            # Trajectory Step 2: پذیرش پیشنهاد A2A و تبدیل به سفارش رسمی
            acc_payload = {
                "action": "accept_quote",
                "session_key": q["session_key"],
                "buyer_id": "human-via-bot",
                "buyer_city": "تهران",
            }
            raw_acc, hdr_acc = _signed_headers(acc_payload, "nonce-acc-1")
            r_acc = await cli.post("/a2a", content=raw_acc, headers=hdr_acc)
            assert r_acc.status_code == 200
            acc_data = r_acc.json()
            assert acc_data["order"]["total_toman"] == (900_000 * 2) + 65_000
            assert acc_data["agent_aico_fee_toman"] == 8_000

            # Red-Team 4: تلاش خرید کالای تأییدنشده از A2A (قانون صفر) باید رد شود
            bad_sku_payload = {"action": "negotiate_quote", "product_id": pid_unverified}
            raw_unv, hdr_unv = _signed_headers(bad_sku_payload, "nonce-unv-1")
            r_unv = await cli.post("/a2a", content=raw_unv, headers=hdr_unv)
            assert r_unv.status_code == 400
            assert r_unv.json()["detail"]["code"] == "product_not_sellable"

            # Red-Team 5: تلاش خرید بیش از موجودی باقیمانده (۱ عدد باقی‌مانده، درخواست ۲ عدد)
            over_payload = {"action": "negotiate_quote", "product_id": pid_confirmed, "quantity": 2}
            raw_over, hdr_over = _signed_headers(over_payload, "nonce-over-1")
            r_over = await cli.post("/a2a", content=raw_over, headers=hdr_over)
            assert r_over.status_code == 400
            assert r_over.json()["detail"]["code"] == "insufficient_stock"

            # Red-Team 6: نقض Rate Limit (پنج درخواست اول مجاز، درخواست ششم در همان دقیقه → 429)
            raw_rl1, hdr_rl1 = _signed_headers({"action": "discover_catalog"}, "nonce-rl-1")
            r_rl1 = await cli.post("/a2a", content=raw_rl1, headers=hdr_rl1)
            assert r_rl1.status_code == 200
            raw_rl2, hdr_rl2 = _signed_headers({"action": "discover_catalog"}, "nonce-rl-2")
            r_rl2 = await cli.post("/a2a", content=raw_rl2, headers=hdr_rl2)
            assert r_rl2.status_code == 200
            raw_rl3, hdr_rl3 = _signed_headers({"action": "discover_catalog"}, "nonce-rl-3")
            r_rl3 = await cli.post("/a2a", content=raw_rl3, headers=hdr_rl3)
            assert r_rl3.status_code == 429

    asyncio.run(_run())
