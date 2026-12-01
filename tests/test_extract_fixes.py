"""رگرسیون اصلاح‌های چرخه‌ی gold-100 (بچ ۱) — درس‌های «عدد سرنوشت».

خطاهای baseline که این تست‌ها قفلشان می‌کنند:
1. «حجم ۲۵۰ mil» / «حجم ۴۰۰» به‌جای قیمت خوانده می‌شدند (false positive).
2. «قیمت توافقی» با حدسِ بدون واحد باخته بود.
3. املای «ابرسان/ضد افتاب» از «آبرسان/ضد آفتاب» جدا بود (دسته‌یابی).
4. «پوست سر» بر «سرم» باخته بود (haircare vs skincare).
5. «اسپری بدن» عطر حساب می‌شد؛ «bb کرم» skincare؛ «میکاپ/لیپ‌گلاس» ناشناخته.
6. سایز/حجم فقط با پیشوند «سایز» درمی‌آمد («شماره ۱۲»، «۹۰ میل» گم می‌شد).
"""

from pathlib import Path

from peyja.extract.caption import analyze_caption
from peyja.extract.pipeline import ExtractionPipeline, _guess_category
from peyja.extract.price_parser import parse_price_fa


def test_volume_is_not_price() -> None:
    s = analyze_caption("امپول کلاژن فارم استی ابرسان چند کاره با حجم250mil")
    assert s.prices.current is None  # «250mil» حجم است نه قیمت
    assert "250" in s.sizes


def test_size_words_are_not_price() -> None:
    r = ExtractionPipeline.extract_signals_fa("شامپو بدون سولفات حجم ۴۰۰ | قیمت توافقی")
    assert r["price_toman"] is None
    assert r["stock_state"] == "on_request"
    assert "400" in r["sizes"]


def test_on_request_beats_bare_guess() -> None:
    r = ExtractionPipeline.extract_signals_fa("کرم پودر ۴۸۰ | قیمت توافقی")
    # «۴۸۰» بدون واحد حدس است؛ «توافقی» مقدم
    assert r["price_toman"] is None
    assert r["method"] == "on_request"


def test_real_price_still_wins() -> None:
    r = ExtractionPipeline.extract_signals_fa("ریمل اسنس موجود شد ۵۵۰💸")
    assert r["price_toman"] == 550_000


def test_folded_category_matching() -> None:
    assert _guess_category("ضد افتاب ایزیدین و ابرسان") == "skincare"  # بدون آ
    assert _guess_category("محصولات مراقبتی و پوستی") == "skincare"
    assert _guess_category("با میکاپ صورتی لطیف") == "makeup"
    assert _guess_category("اسکین کر حرفه‌ای") == "skincare"


def test_longest_key_wins() -> None:
    assert _guess_category("سرم ضدریزش و تقویت کننده پوست سر") == "haircare"
    assert _guess_category("BB کرم بگیری یا CC کرم؟") == "makeup"
    assert _guess_category("کرم پودر مات") == "makeup"  # «کرم پودر» بر «کرم»


def test_body_spray_is_deo_not_perfume() -> None:
    # «خوشبو کننده» = دسته‌ی دقیق‌ترِ کاربر (نکته‌ی ۴) — نه بهداشتیِ خام، نه عطر
    assert _guess_category("اسپری داو ضدتعریق") == "deo_fragrance"
    assert _guess_category("مام قارچی و لوسیون بدن") == "deo_fragrance"
    assert _guess_category("ادوپرفیوم ۹۰ میل") == "perfume"  # عطر واقعی هنوز perfume
    assert (
        _guess_category("بادی اسپلش بث اند بادی") == "deo_fragrance"
    )  # تصحیحِ بازبینی (خطای تأییدِ دور ۱)


def test_short_keys_need_word_boundary() -> None:
    # «مداومه» حاوی «داو» نیست؛ «علاقه» حاوی «لاک» نیست؛ «سرمایه» حاوی «سرم» نیست
    assert _guess_category("مراقبت درست و مداومه برای پوست زیبا") == "skincare"
    assert _guess_category("علاقه‌مند به یادگیری روتین پوستی") == "skincare"
    assert _guess_category("سرمایه‌گذاری روی پوستت") == "skincare"
    assert _guess_category("داو مام قارچی") == "deo_fragrance"  # مرزِ واژه ✓
    assert _guess_category("کرمهای ضد آفتاب") == "skincare"  # پسوند «های» مجاز


def test_size_and_color_extraction_broadened() -> None:
    s = analyze_caption("رژلب شماره ۱۲ | پالت در تناژ صورتی و نود و burgundy")
    assert "12" in s.shades  # «شماره ۱۲» = شید — نه رنگ، نه سایز
    assert "12" not in s.sizes
    assert "صورتی" in s.colors
    assert "نود" in s.colors
    assert "burgundy" in s.colors
    s2 = analyze_caption("ادوپرفیوم ۹۰ میل")
    assert "90" in s2.sizes


def test_shade_is_first_class_not_color_not_size() -> None:
    s = analyze_caption("لیپ گلاس 44کیکو پرطرفدارترین رنگشه")
    assert "44" in s.shades
    s2 = analyze_caption("کیکو ۱۷")
    assert "17" in s2.shades
    # دام‌ها: این‌ها شید نیستند
    assert analyze_caption("ماندگاری ۲۴ ساعت").shades == []
    assert analyze_caption("پالت ۱۲ رنگ سایه").shades == []
    s3 = analyze_caption("ادوپرفیوم ۹۰ میل")
    assert "90" not in s3.shades
    # بدون لنگرِ آرایشی، عددِ برهنه شید نیست
    assert analyze_caption("کرم ضد آفتاب SPF50 مناسب پوست چرب ۲۵").shades == []


def test_real_ig_batch2_non_holdout_fixes() -> None:
    """تضمین رفع باگ‌های کشف‌شده روی پست‌های واقعی غیرholdout: رنگ/جایزه/واحد t/برند/چندمحصوله."""
    from peyja.extract.catalog import find_brand
    from peyja.extract.pipeline import ExtractionPipeline

    # ۱) تله‌ی رنگ: «مشتریان» ≠ شتری، «کرم مو / بی بی کرم» ≠ کرم، «Midnight Rose» ≠ rose
    assert "شتری" not in analyze_caption("باشگاه مشتریان بلک فرایدی").colors
    assert "کرم" not in analyze_caption("کرم مو پنتن و بی بی کرم گارنیر و رژلب کرمی").colors
    assert "rose" not in analyze_caption("عطر Trésor Midnight Rose زنانه").colors

    # ۲) تله‌ی جایزه و واحد قیمت کوتاه (t)
    giveaway = ExtractionPipeline.extract_signals_fa(
        "جایزه این پست: گیفت کارت ۱ میلیون تومانی سفیر برای ۳ نفر"
    )
    assert giveaway["price_toman"] is None
    p_t = ExtractionPipeline.extract_signals_fa("قیمت رژلب فلورمار: 32t و ریمل اسنس: 98t")
    assert p_t["price_toman"] == 32000

    # ۳) برندهای واقعی جدید و املای جایگزین
    assert find_brand("بی بی کرم گارنیر") == "گارنیه"
    assert find_brand("کرم مو پنتن") == "پنتن"
    assert find_brand("رژلب کرمی تاپفیس") == "تاپ فیس"
    assert find_brand("پودر فیکس فلور مار") == "فلورمار"

    # ۴) تجمیع درست چندمحصوله (۳ محصول قیمت‌دار ← ۳ خروجی، نه ۶ خروجی تکراری)
    multi = ExtractionPipeline.extract_multi_fa(
        "بی بی کرم گارنیر عالیه\nریمل اسنس صورتی\nرژ لب فلورمار مات\n"
        "---\nقیمت بی بی کرم گارنیر:115t\nقیمت ریمل اسنس صورتی:98t\nقیمت رژلب فلورمار:32t"
    )
    assert len(multi) == 3
    assert [m["price_toman"] for m in multi] == [115000, 98000, 32000]
    assert [m["category"] for m in multi] == ["makeup", "makeup", "makeup"]

    # ۵) دوزبانه/نقطه‌گذاریِ فارسی، «۸ تومنه»، تجمیع تک‌محصولِ هم‌ریشه و برگه‌ی تأیید با تصویر
    price_cand = parse_price_fa("قیمتش فقط 8 تومنه 🤩").current
    assert price_cand is not None and price_cand.value_toman == 8000
    assert set(analyze_caption("رنگ خاص،صورتی و طوسی، سبز یا آبی؟ حتی طلاییش").colors) >= {
        "صورتی",
        "طوسی",
        "سبز",
        "آبی",
        "طلایی",
    }
    single_multi = ExtractionPipeline.extract_multi_fa(
        "رژ لب کرمی تاپفیس\n---\nتقویت کننده و ترمیم کننده لب\n---\nرژ لب سبک با برند تاپ فیس"
    )
    assert len(single_multi) == 1
    assert single_multi[0]["product_name"] == "رژ لب کرمی"
    assert single_multi[0]["brand"] == "تاپ فیس"


def test_verification_sheet_embeds_thumbnail_and_fields(tmp_path: Path) -> None:
    from peyja.evals import render_verification_html

    img = tmp_path / "item.png"
    # 1x1 PNG معتبر
    import base64

    img.write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
        )
    )
    html_out = render_verification_html(
        [
            {
                "id": "gold-999",
                "source_username": "rozhia.shop",
                "caption": "کرم آبرسان تست",
                "product_name": "کرم آبرسان",
                "price_toman": 420000,
                "old_price_toman": 510000,
                "category": "skincare",
                "brand": "لورآل",
                "image_path": str(img),
            }
        ]
    )
    assert "data:image/" in html_out
    assert "@rozhia.shop" in html_out
    assert 'data-f="product_name"' in html_out
    assert 'data-f="old_price_toman"' in html_out


def test_day2_wholesale_shades_stock_lipcare_and_obfuscated_brands() -> None:
    """قفل کردن خطاهای کشف‌شده در صفحات واقعی روز دوم (بدون دست‌زدن به test)."""
    from peyja.extract.catalog import find_brand
    from peyja.extract.pipeline import hybrid_fuse_dict

    # ۱) شمارش بسته/جین/قیمت عمده و تک نباید وارد shades شود + قیمت تک بر عمده اولویت دارد
    r_pack = ExtractionPipeline.extract_signals_fa(
        "پد قارچی فانتزی 😍 قیمت بسته ۲۴ عددی ۱.۴۳۰.۰۰۰\nحداقل خرید ۱۲ عدد\nقیمت عمده ۹۲\nقیمت تک ۳۷"
    )
    assert r_pack["shades"] == []
    assert r_pack["price_toman"] == 37_000
    assert r_pack["category"] == "makeup"

    # ۲) اتمام موجودی صریح حتی کنار قیمت نباید in_stock شود؛ و در hybrid_fuse_dict محفوظ می‌ماند
    r_oos = ExtractionPipeline.extract_signals_fa(
        "برق لب پاپیونی حرارتی 🌸 ❌اتمام موجودی❌\nقیمت عمده ۸۸\nقیمت تک ۶۰"
    )
    assert r_oos["stock_state"] == "out_of_stock"
    assert r_oos["shades"] == []
    assert r_oos["category"] == "makeup"
    fused_oos = hybrid_fuse_dict(
        "برق لب ❌اتمام موجودی❌ قیمت تک ۶۰",
        {**r_oos, "confidence": 0.92, "products": []},
        {
            "price_toman": 60_000,
            "stock_state": "in_stock",
            "category": "makeup",
            "confidence": 0.9,
            "products": [],
        },
    )
    assert fused_oos["stock_state"] == "out_of_stock"

    # ۳) خطای truthiness مقدار "unknown" از VLM نباید stock_state قطعی را بپوشاند
    fused_keep = hybrid_fuse_dict(
        "کرم پودر شارژ شد",
        {
            "price_toman": None,
            "stock_state": "in_stock",
            "category": "makeup",
            "confidence": 0.7,
            "products": [],
        },
        {
            "price_toman": None,
            "stock_state": "unknown",
            "category": "makeup",
            "confidence": 0.85,
            "products": [],
        },
    )
    assert fused_keep["stock_state"] == "in_stock"

    # ۴) «نرم کننده لب» و «لیپ بالم آبرسانی لب» آرایشی‌اند، نه مراقبت مو یا پوست صورت
    r_lip1 = ExtractionPipeline.extract_signals_fa("رژ لب خیس هدی موجی نرم کننده لب قیمت عمده ۶۳")
    assert r_lip1["category"] == "makeup"
    assert r_lip1["brand"] == "هدی موجی"
    assert r_lip1["price_toman"] == 63_000

    r_lip2 = ExtractionPipeline.extract_signals_fa(
        "\u2068لیپ بالم ایوسن لورن\u2069\nرایحه خوبی داره و لباتونو ابرسانی میکنه\nبها:۲/۱۹۸"
    )
    assert r_lip2["category"] == "makeup"
    assert r_lip2["brand"] == "ایوسن لورن"
    assert r_lip2["price_toman"] == 2_198_000

    # ۵) برندهای نقطه‌گذاری ضد سانسور و برندهای رایج روز دوم
    assert find_brand("پالت رژگونه شار.لوت تیلبری") == "شارلوت تیلبری"
    assert find_brand("کوشن د.یور اصلی") == "دیور"
    assert find_brand("پک آرایشی کیکو") == "کیکو میلانو"
    assert find_brand("کانسیلر آرتسکین") == "آرتسکین"
    assert find_brand("سایه دودوگرل") == "دودوگرل"
    assert find_brand("سرم آی پرایم") == "آی پرایم"
    assert find_brand("کرم دور چشم آیسول") == "آیسول"
    assert find_brand("میسلار دیپ سنس") == "دیپ سنس"
