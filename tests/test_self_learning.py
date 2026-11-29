"""تست‌های حلقه‌ی خودیادگیریِ بسته‌حلقه، کشف برند OOV و انتخاب فعال (قانون ۵)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select

from peyja.learn.engine import (
    discover_lexicon_candidates,
    retrieve_few_shot_examples,
    select_active_learning_queue,
)
from peyja.loop.dispatcher import ClassifiedEvent, learn_from_seller_echo
from peyja.models import (
    Base,
    ExperienceSample,
    Page,
    Product,
    Variant,
)
from peyja.vlm_bench import vlm_extract_detailed


def test_discover_lexicon_candidates_finds_oov_brands_without_noise() -> None:
    posts = [
        {
            "seller": "shop_a",
            "caption": "سرم ضدلک از برند نوواکلیر با کیفیت عالی #نوواکلیر #ضد_لک",
        },
        {
            "seller": "shop_b",
            "caption": "کرم آبرسان برند نوواکلیر اصل #نوواکلیر",
        },
        {
            "seller": "shop_c",
            "caption": "سرم ویتامین سی و ضد آفتاب گارنیه موجود شد قیمت ۴۵۰ هزار تومان",
        },
    ]
    cands = discover_lexicon_candidates(posts, min_support=2)
    terms = [c.term for c in cands]
    assert any("نوواکلیر" in t for t in terms)
    # برندهای شناخته‌شده مثل گارنیه یا واژگان عمومی مثل موجود/عالی نباید برگردند
    assert not any(c.normalized == "گارنیه" for c in cands)
    assert not any(c.normalized in {"عالی", "موجود", "اصل"} for c in cands)


def test_active_learning_queue_prioritizes_disagreement_and_oov() -> None:
    items = [
        {
            "id": "easy-1",
            "caption": "رژ لب شیگلم قیمت ۳۵۰ هزار تومان",
            "carousel_count": 1,
        },
        {
            "id": "hard-disagree",
            "caption": "سرم آبرسان برند برندتست قیمت نامشخص در تصویر",
            "carousel_count": 4,
        },
    ]
    vlm_preds = {
        "easy-1": {"category": "makeup", "price_toman": 350000, "brand": "شیگلم"},
        "hard-disagree": {"category": "skincare", "price_toman": 890000, "brand": "برندتست"},
    }
    queue = select_active_learning_queue(items, vlm_preds=vlm_preds, max_items=5)
    assert len(queue) >= 1
    assert queue[0].id == "hard-disagree"
    assert queue[0].uncertainty_score > 0.5
    assert any("disagree_price" in r for r in queue[0].reasons)


def test_retrieve_few_shot_examples_never_leaks_test_split() -> None:
    experiences = [
        {
            "split": "test",
            "caption_text": "تینت هویج کاتینکا قیمت ۵۳ تومن",
            "category": "makeup",
            "truth": {"category": "makeup", "price_toman": 53000},
        },
        {
            "split": "dev",
            "caption_text": "تینت لب شیگلم قیمت ۲۹۰ تومن",
            "category": "makeup",
            "truth": {"category": "makeup", "price_toman": 290000},
        },
    ]
    picked = retrieve_few_shot_examples("تینت هویج جدید کاتینکا", experiences, k=2)
    assert len(picked) == 1
    assert picked[0]["split"] == "dev"


def test_learn_from_seller_echo_records_experience_sample(tmp_path: Path) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    async def _run() -> None:
        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'learn.db'}")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessionLocal = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with SessionLocal() as s:
            pg = Page(account_id="acc_1", username="shop1", source="official")
            s.add(pg)
            await s.flush()
            prod = Product(
                page_id=pg.id,
                title_fa="تینت هویج کاتینکا",
                category="makeup",
                attributes={"brand": "کاتینکا", "product_name": "تینت هویج"},
                status="draft",
            )
            s.add(prod)
            await s.flush()
            s.add(Variant(product_id=prod.id, options=None))
            ev = ClassifiedEvent(
                kind="echo_message",
                account_id="acc_1",
                ig_user_id="buyer_1",
                mid="m_echo_1",
                text="تینت هویج ۵۳۰ تومن موجوده عزیزم",
            )
            await s.flush()

            res = await learn_from_seller_echo(s, ev)
            await s.commit()

            assert res is not None and res["price_toman"] == 530000
            exps = (await s.execute(select(ExperienceSample))).scalars().all()
            assert len(exps) == 1
            assert exps[0].source == "seller_echo"
            assert exps[0].split == "dev"
            assert exps[0].truth["price_toman"] == 530000

        await eng.dispose()

    asyncio.run(_run())


def test_vlm_extract_detailed_injects_few_shot_examples() -> None:
    captured: list[Any] = []

    class _FakeProvider:
        async def chat(self, messages: list[dict[str, Any]], temperature: float = 0) -> str:
            captured.append(messages)
            return json.dumps(
                {
                    "extraction_successful": True,
                    "products": [
                        {
                            "product_name": "تینت هویج",
                            "brand": "کاتینکا",
                            "category": "makeup",
                            "price_toman": 53000,
                            "stock_state": "in_stock",
                        }
                    ],
                    "confidence": 0.95,
                },
                ensure_ascii=False,
            )

    out = asyncio.run(
        vlm_extract_detailed(
            _FakeProvider(),
            "تینت هویج جدید",
            few_shot_examples=[
                {
                    "caption_text": "تینت لب شیگلم قیمت ۲۹۰ تومن",
                    "truth": {"category": "makeup", "price_toman": 290000},
                }
            ],
        )
    )
    assert out.status == "ok"
    assert out.extraction is not None and out.extraction.products[0].brand == "کاتینکا"
    user_text = str(captured[0][1]["content"])
    assert "تینت لب شیگلم" in user_text
