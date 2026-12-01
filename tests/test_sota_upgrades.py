"""تست‌های ارتقای قله‌ی فناوری (قوانین ۱ تا ۵): قیمت گفتاری/ریالی، جستجوی فازی/گفتگویی، پایپ‌لاین چندوجهی تولید، ECE و گیت ارتقای واژگان."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from peyja.catalog_query import answer_product_query, query_catalog
from peyja.evals import calibration_report, score
from peyja.extract.pipeline import ExtractionPipeline
from peyja.extract.price_parser import parse_price_fa
from peyja.learn.engine import (
    ActiveItem,
    render_active_learning_html,
    verify_candidate_promotion,
)
from peyja.models import (
    Base,
    Evidence,
    ExperienceSample,
    MediaFile,
    Offer,
    Page,
    Product,
    RawItem,
    Variant,
)


def test_spoken_and_rial_prices_with_non_price_guards() -> None:
    assert parse_price_fa("قیمت: ۲٬۱۵۰٬۰۰۰ ریال").current.value_toman == 215_000  # type: ignore[union-attr]
    assert parse_price_fa("530000 IRR").current.value_toman == 53_000  # type: ignore[union-attr]
    assert parse_price_fa("پونصد تومن موجوده").current.value_toman == 500_000  # type: ignore[union-attr]
    assert parse_price_fa("دویست و پنجاه هزار تومان").current.value_toman == 250_000  # type: ignore[union-attr]
    assert parse_price_fa("شیش و نیم میلیون").current.value_toman == 6_500_000  # type: ignore[union-attr]
    assert parse_price_fa("قیمت: سه و هشتصد تومن").current.value_toman == 3_800_000  # type: ignore[union-attr]
    # دام‌های غیرقیمتی گفتاری نباید قیمت تولید کنند
    assert parse_price_fa("صد درصد اورجینال").current is None
    assert parse_price_fa("بسته هشتصد گرم اقتصادی").current is None


def test_c1_engagement_and_joke_abstention_without_false_positive() -> None:
    cap_52 = (
        "شاید همین کامنت کوچیک تو باعث بشه این ویدیو به آدم‌های بیشتری برسه.\n"
        "شاید همین حمایت کوچیک، دلیل دیده شدن یه پیج کوچیک باشه.\n"
        "#اکسپلور #حمایت #لوازمآرایشی"
    )
    cap_57 = "پَیازای خیانت کار همیشه باید زشت و بد بو بمونن😂🧅\n#ترند #آرایش #ریلز"
    for cap in (cap_52, cap_57):
        sig = ExtractionPipeline.extract_signals_fa(cap)
        assert sig["category"] is None and sig["product_name"] is None


def test_conversational_fuzzy_and_brand_catalog_query(tmp_path: Path) -> None:
    async def _run() -> None:
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cat.db'}")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessionLocal = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with SessionLocal() as s:
            pg = Page(username="shop_test", source="data")
            s.add(pg)
            await s.flush()

            async def _add_prod(title: str, cat: str, brand: str, pname: str, price: int) -> None:
                pr = Product(
                    page_id=pg.id,
                    title_fa=title,
                    category=cat,
                    attributes={"brand": brand, "product_name": pname},
                    status="confirmed",
                )
                s.add(pr)
                await s.flush()
                vr = Variant(product_id=pr.id, options=None)
                s.add(vr)
                await s.flush()
                of = Offer(
                    variant_id=vr.id,
                    price_minor=price,
                    stock_state="in_stock",
                    stale=False,
                )
                s.add(of)
                await s.flush()
                s.add(
                    Evidence(
                        offer_id=of.id,
                        product_id=pr.id,
                        source_type="seller_echo",
                        source_id="ev1",
                        method="human_review",
                        confidence=1.0,
                    )
                )

            await _add_prod("ضد افتاب گارنیه", "skincare", "گارنیه", "ضد افتاب", 420_000)
            await _add_prod("تینت هویج کاتینکا", "makeup", "کاتینکا", "تینت هویج", 53_000)
            await _add_prod("تینت لب کاتینکا", "makeup", "کاتینکا", "تینت لب", 69_000)
            await s.commit()

            # ۱) جمله‌ی گفتگویی + هم‌ارز برند («ضدافتاب گارنیر» → «ضد افتاب گارنیه»)
            hits_garnier = await query_catalog(s, q="سلام قیمت ضدافتاب گارنیر چنده؟")
            assert hits_garnier and hits_garnier[0]["brand"] == "گارنیه"

            # ۲) غلط املایی فاصله-۱ («کتینکا» ← «کاتینکا») + پاسخ چندگزینه‌ای
            ans = await answer_product_query(s, "تینت کتینکا دارید؟")
            assert ans["matched"] is True
            assert ans["reply_text"] is not None
            assert "53,000" in ans["reply_text"]
            assert "گزینه‌های مشابه موجود" in ans["reply_text"]

        await eng.dispose()

    asyncio.run(_run())


def test_production_pipeline_multislide_fewshot_and_dual_consensus(tmp_path: Path) -> None:
    captured_msgs: list[Any] = []

    class _FakeAi:
        async def health(self) -> dict[str, Any]:
            return {"ok": True}

        async def chat(self, messages: list[dict[str, Any]], temperature: float = 0) -> str:
            captured_msgs.append(messages)
            return json.dumps(
                {
                    "extraction_successful": True,
                    "product_name": "تینت هویج",
                    "brand": "کاتینکا",
                    "category": "makeup",
                    "price_toman": 53_000,
                    "stock_state": "in_stock",
                    "confidence": 0.94,
                    "products": [
                        {
                            "name_fa": "تینت هویج",
                            "brand": "کاتینکا",
                            "category": "makeup",
                            "price_toman": 53_000,
                            "stock_state": "in_stock",
                        }
                    ],
                },
                ensure_ascii=False,
            )

    async def _run() -> None:
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pipe.db'}")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessionLocal = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with SessionLocal() as s:
            pg = Page(username="catinka_shop", source="data")
            s.add(pg)
            await s.flush()

            # فقط تجربه‌ی split=dev باید تزریق شود؛ split=test باید نادیده گرفته شود
            s.add(
                ExperienceSample(
                    source="seller_echo",
                    split="test",
                    caption_text="تینت هویج کاتینکا رمز مخفی تست",
                    category="makeup",
                    truth={"price_toman": 99_999},
                )
            )
            s.add(
                ExperienceSample(
                    source="seller_echo",
                    split="dev",
                    caption_text="تینت لب کاتینکا قیمت ۶۹ تومن",
                    category="makeup",
                    truth={"category": "makeup", "price_toman": 69_000},
                )
            )

            raw = RawItem(
                page_id=pg.id,
                kind="media",
                ig_id="post_multi_10",
                raw={"caption": "تینت هویج کاتینکا\nقیمت: ۵۳ تومان"},
            )
            s.add(raw)
            await s.flush()

            # ۱۸ اسلاید واقعی کاروسل ← پایپ‌لاین تا سقف ۱۶ اسلاید را یکنواخت نمونه‌برداری می‌کند (پشتیبانی کامل از آلبوم‌های ۱۲+ اسلایده)
            for idx in range(18):
                p = tmp_path / f"sl_{idx}.jpg"
                Image.new("RGB", (600, 600), color=(idx * 12, 40, 90)).save(p, format="JPEG")
                s.add(
                    MediaFile(
                        raw_item_id=raw.id,
                        url_original=f"https://cdn/{idx}.jpg",
                        local_path=str(p),
                        sha256=f"sha-{idx}",
                    )
                )
            await s.flush()

            pipe = ExtractionPipeline(s, ai=_FakeAi())  # type: ignore[arg-type]
            stats = await pipe.run_for_page(pg.id)
            await s.commit()

            assert stats["vlm_calls"] == 1
            assert len(captured_msgs) == 1
            parts = captured_msgs[0][1]["content"]
            assert isinstance(parts, list)
            img_parts = [pt for pt in parts if pt.get("type") == "image_url"]
            txt_part = parts[0]["text"]
            assert len(img_parts) == 16
            assert "تینت لب کاتینکا" in txt_part
            assert "رمز مخفی تست" not in txt_part

            exps = (
                (
                    await s.execute(
                        select(ExperienceSample).where(ExperienceSample.source == "dual_consensus")
                    )
                )
                .scalars()
                .all()
            )
            assert len(exps) == 1
            assert exps[0].split == "dev"
            assert exps[0].truth["price_toman"] == 53_000

        await eng.dispose()

    asyncio.run(_run())


def test_evals_ece_brier_stock_and_learn_promotion_gate() -> None:
    gold = [
        {
            "id": "g1",
            "caption": "کرم ضد افتاب قیمت ۳۵۰",
            "category": "skincare",
            "price_toman": 350_000,
            "stock_state": "in_stock",
            "split": "dev",
            "brand": "گارنیه",
        },
        {
            "id": "g2",
            "caption": "پلت سایه برند نوواکلیر قیمت دایرکت",
            "category": "makeup",
            "price_toman": None,
            "stock_state": "on_request",
            "split": "dev",
        },
        {
            "id": "g3-test",
            "caption": "محصول تست قفل‌شده برند مخفی",
            "category": "makeup",
            "price_toman": 100_000,
            "stock_state": "in_stock",
            "split": "test",
        },
    ]
    preds = {
        "g1": {
            "category": "skincare",
            "price_toman": 350_000,
            "stock_state": "in_stock",
            "confidence": 0.9,
        },
        "g2": {
            "category": "makeup",
            "price_toman": None,
            "stock_state": "on_request",
            "confidence": 0.6,
        },
        "g3-test": {
            "category": "makeup",
            "price_toman": 100_000,
            "stock_state": "in_stock",
            "confidence": 0.9,
        },
    }
    res = score(gold, preds)
    assert res["stock_labeled"] == 3 and res["stock_accuracy"] == 1.0
    cal = calibration_report(gold, preds)
    assert "ece" in cal and "brier_score" in cal
    assert 0.0 <= cal["ece"] <= 0.3

    ok_rep = verify_candidate_promotion("نوواکلیر", gold, [])
    assert ok_rep.safe_to_promote is True
    assert ok_rep.dev_hits == 1

    # قانون ۵: کاندید موجود فقط در split=test باید رد شود (کشف کلید مرده در dev)
    leak_rep = verify_candidate_promotion("مخفی", gold, [])
    assert leak_rep.safe_to_promote is False
    assert leak_rep.dev_hits == 0

    html_out = render_active_learning_html(
        [
            ActiveItem(
                id="q1",
                caption="سرم جدید نامشخص",
                uncertainty_score=0.85,
                reasons=["oov_candidate:نوواکلیر"],
                offline_pred={"category": "skincare", "price_toman": None},
            )
        ]
    )
    assert "صف بازبینی هوشمند پیجا" in html_out
    assert "oov_candidate:نوواکلیر" in html_out
