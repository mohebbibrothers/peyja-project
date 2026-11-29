"""فازینگِ سبک (قانون ۵ — منتقدِ بی‌رحم): موتور نباید روی هیچ ورودیِ غیرمنتظره‌ای بلرزد.

ورودی‌های تصادفیِ قطعی (seed ثابت) از واژه‌ها/ایموجی/ارقام/جداکننده‌ها ساخته می‌شوند؛
هرگونه استثنا = شکست. خروجی باید همیشه در قراردادِ schema بماند.
"""

from __future__ import annotations

import random

from peyja.extract.pipeline import ExtractionPipeline

_WORDS = [
    "کرم",
    "ضد",
    "افتاب",
    "آبرسان",
    "مام",
    "اسپری",
    "داو",
    "قیمت",
    "تومان",
    "موجود",
    "دایرکت",
    "شماره",
    "میل",
    "ریمل",
    "اسنس",
    "شیگلم",
    "پالت",
    "سایه",
    "بادی",
    "اسپلش",
    "خوشبو",
    "کننده",
    "قبل",
    "تخفیف",
    "توافقی",
    "۴/۸۰",
    "550",
    "۲,۵۰۰,۰۰۰",
    "کیکو",
    "Lilyeve",
    "bb",
    "کد",
    "؟",
    "…",
    "|",
    "؛",
    "•",
    "۱.",
    "2)",
    "\n",
    "\u200c",
]
_EMOJI = ["💸", "🩵", "🤍", "🍄", "🌸", "✅", "🎀", "😂", "🫧", "🛍️", "✨", "🎁"]
_BIDI_CTRL = ["\u200c", "\u200e", "\u200f", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e"]


def test_fuzz_extraction_never_crashes() -> None:
    rng = random.Random(20261201)  # قطعی و تکرارپذیر
    for i in range(650):
        parts = []
        for _ in range(rng.randint(1, 28)):
            parts.append(rng.choice(_WORDS + _EMOJI + _BIDI_CTRL))
            if rng.random() < 0.35:
                parts.append(rng.choice([" ", "\n", " | ", " — "]))
        caption = "".join(parts)
        r = ExtractionPipeline.extract_signals_fa(caption)
        # قراردادِ خروجی نباید بشکند
        assert r["category"] in (
            "skincare",
            "makeup",
            "perfume",
            "haircare",
            "hygiene",
            "deo_fragrance",
            "other",
            None,
        ), f"#{i} category={r['category']!r}"
        assert r["price_toman"] is None or 1_000 <= r["price_toman"] <= 5_000_000_000
        assert r["old_price_toman"] is None or r["old_price_toman"] >= 1_000
        assert 0.0 <= r["confidence"] <= 1.0
        assert r["stock_state"] in ("in_stock", "out_of_stock", "on_request", "unknown")
        # چندمحصوله هم نباید بلرزد
        multi = ExtractionPipeline.extract_multi_fa(caption)
        assert isinstance(multi, list)
        for p in multi:
            assert p["category"] in (
                "skincare",
                "makeup",
                "perfume",
                "haircare",
                "hygiene",
                "deo_fragrance",
                "other",
                None,
            )
        assert ExtractionPipeline.is_multi_caption(caption) in (True, False)


def test_redos_long_noisy_caption_stays_fast() -> None:
    """مقاومت در برابر کپشن طولانی و پرهشتگ (ضد گلوگاه regex در تولید)."""
    import time

    spam = ("کرم مرطوب کننده عالی با تخفیف ویژه #محصولات_مراقبتی #اسکین_کر " * 60) + "\nقیمت: ۴۸۰ ت"
    t0 = time.perf_counter()
    res = ExtractionPipeline.extract_signals_fa(spam)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res["price_toman"] == 480_000
    assert elapsed_ms < 200.0
