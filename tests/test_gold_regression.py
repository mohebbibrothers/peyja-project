"""قفلِ کیفیتِ استخراج در CI — «عدد سرنوشت» هرگز نباید پسرفت کند (قانون ۴).

هر اجرای pytest (و هر CI) موتور آفلاین را روی gold-100 می‌دواند و گیت‌ها + کفِ نمره‌ها
را می‌سنجد. اگر قاعده‌ای اضافه/تغییر کرد و نمره ریخت، همین تست سرخ می‌شود.
"""

from __future__ import annotations

import json
from pathlib import Path

from peyja.evals import bench_offline_latency, score
from peyja.extract.pipeline import ExtractionPipeline

GOLD_PATH = Path(__file__).resolve().parents[1] / "evals" / "gold-100" / "samples.json"


def _run_gold() -> dict:
    samples = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    preds = {}
    for s in samples:
        cap = s.get("caption") or ""
        r = ExtractionPipeline.extract_signals_fa(cap)
        r["products"] = ExtractionPipeline.extract_multi_fa(cap)  # نکته‌ی ۱
        preds[s["id"]] = r
    return score(samples, preds)


def test_gold_gates_pass() -> None:
    r = _run_gold()
    assert r["gate_price_pass"], f"گیت قیمت افت کرد: {r['price_within_2pct']}"
    assert r["gate_category_pass"], f"گیت دسته افت کرد: {r['category_accuracy']}"
    assert r["gate_attribute_pass"], f"گیت ویژگی افت کرد: {r['attribute_accuracy']}"


def test_gold_score_floors_locked() -> None:
    """کفِ سخت‌تر از گیت — اعدادِ ثبت‌شده‌ی بچ ۱ (دور ۲ تأیید انسانی)؛ پسرفتِ بی‌صدا ممنوع."""
    r = _run_gold()
    assert r["price_within_2pct"] >= 0.99, f"قیمت: {r['price_within_2pct']}"
    assert r["category_accuracy"] >= 0.98, f"دسته: {r['category_accuracy']}"
    assert r["attribute_accuracy"] >= 0.85, f"ویژگی: {r['attribute_accuracy']}"
    # نکته‌ی ۱ و ۲ کاربر: بازیابیِ محصولاتِ چندمحصوله + نام/برند — قفلِ کیفیت
    assert r["product_recall"] >= 0.95, f"بازیابی محصول: {r['product_recall']}"
    assert r["product_precision"] >= 0.85, f"دقتِ تکه‌های محصول: {r['product_precision']}"
    assert r["name_accuracy"] >= 0.90, f"نام محصول: {r['name_accuracy']}"
    assert r["brand_accuracy"] >= 0.95, f"برند: {r['brand_accuracy']}"
    assert r["stock_accuracy"] >= 0.90, f"موجودی: {r['stock_accuracy']}"


def test_offline_latency_p95_gate() -> None:
    """گیت تأخیرِ آفلاین (قانون ۱ و نقد الگوریتم ب-۳): p95 باید زیر ۲۵ میلی‌ثانیه بماند."""
    samples = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    bench = bench_offline_latency(samples, ExtractionPipeline.extract_signals_fa)
    assert bench["p95_ms"] < 25.0, f"افت سرعت استخراج آفلاین: {bench}"


def test_gold_test_split_gates_when_holdout_exists() -> None:
    """قانون ۵: اگر نمونه‌ی holdout (split=test) باشد، گیت‌ها روی آن هم باید پاس شوند."""
    r = _run_gold()
    t = r.get("test_only")
    if not t:
        return  # هنوز holdout جمع‌نشده (بچ ۲) — تا آن زمان این گیت آماده‌به‌کار است
    assert t["gate_price_pass"], f"گیت قیمتِ holdout: {t['price_within_2pct']}"
    assert t["gate_category_pass"], f"گیت دسته‌ی holdout: {t['category_accuracy']}"
    assert t["gate_attribute_pass"], f"گیت ویژگیِ holdout: {t['attribute_accuracy']}"


def test_gold_dataset_is_valid() -> None:
    from peyja.evals import calibration_report, consistency_report, validate_gold

    samples = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    b2_path = GOLD_PATH.with_name("batch2-multimodal-gold.json")
    b2 = json.loads(b2_path.read_text(encoding="utf-8")) if b2_path.is_file() else []
    assert validate_gold(samples) == []
    assert validate_gold(b2) == []
    assert len(samples) >= 60
    # یکتاسازی IDهای هم‌پوشان بین samples و batch2 پیش از بررسی سازگاری متقاطع (قانون خطای انسانی)
    merged = list({str(x["id"]): x for x in (b2 + samples)}.values())
    cons = consistency_report(merged)
    assert cons["term_conflicts"] == [], f"تضاد واژه: {cons['term_conflicts']}"
    assert cons["family_conflicts"] == [], f"تضاد خانواده: {cons['family_conflicts']}"

    # قفل کالیبراسیون اعتماد (قانون ۵ و نقد C5): Brier <= 0.05 و ECE <= 0.15
    preds = {}
    for s in samples:
        cap = s.get("caption") or ""
        r = ExtractionPipeline.extract_signals_fa(cap)
        r["products"] = ExtractionPipeline.extract_multi_fa(cap)
        preds[s["id"]] = r
    cal = calibration_report(samples, preds)
    assert cal["brier_score"] <= 0.05, f"افت کالیبراسیون Brier: {cal['brier_score']}"
    assert cal["ece"] <= 0.15, f"افت کالیبراسیون ECE: {cal['ece']}"


def test_batch3_holdout_strict_law5_zero_leakage() -> None:
    """قانون ۵: نمونه‌های batch3-candidates باید کور (`split=test`، بدون برچسب موتور و ۰٪ هم‌پوشانی با dev) باشند."""
    b3_path = GOLD_PATH.with_name("batch3-candidates.json")
    if not b3_path.is_file():
        return
    samples = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    b2_path = GOLD_PATH.with_name("batch2-multimodal-gold.json")
    b2 = json.loads(b2_path.read_text(encoding="utf-8")) if b2_path.is_file() else []
    dev_caps = {str(x.get("caption") or "").strip() for x in (samples + b2)}
    dev_ids = {str(x.get("id")) for x in (samples + b2)}

    b3 = json.loads(b3_path.read_text(encoding="utf-8"))
    assert len(b3) == 20
    sellers = {str(x.get("source_username")) for x in b3}
    assert len(sellers) >= 6
    assert "farmashop_aras" not in sellers
    for item in b3:
        assert item["split"] == "test"
        assert str(item["id"]) not in dev_ids
        assert str(item.get("caption") or "").strip() not in dev_caps
        assert item.get("price_toman") is None
        assert item.get("category") is None
        assert item.get("brand") is None
        assert item.get("products") == []


def test_batch3_gold_integrity_and_note5_hygiene() -> None:
    """قانون ۵ و نکته‌های ۵ و ۶: batch3-gold باید سالم، بدون تضاد متقاطع و عاری از نشت برند/شید در نام باشد."""
    from peyja.evals import (
        consistency_report,
        evaluate_law5_splits,
        note5_hygiene_audit,
        validate_gold,
    )

    b3_gold_path = GOLD_PATH.with_name("batch3-gold.json")
    if not b3_gold_path.is_file():
        return
    samples = json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    b2_path = GOLD_PATH.with_name("batch2-multimodal-gold.json")
    b2 = json.loads(b2_path.read_text(encoding="utf-8")) if b2_path.is_file() else []
    b3 = json.loads(b3_gold_path.read_text(encoding="utf-8"))

    assert len(b3) == 20
    assert all(x.get("split") == "test" for x in b3)
    assert validate_gold(b3) == []
    assert note5_hygiene_audit(b3) == []

    dev_caps = {str(x.get("caption") or "").strip() for x in (samples + b2)}
    dev_mids = {str(x.get("ig_media_id")) for x in (samples + b2) if x.get("ig_media_id")}
    for item in b3:
        assert str(item.get("caption") or "").strip() not in dev_caps
        assert str(item.get("ig_media_id") or "") not in dev_mids

    merged_dev = list({str(s["id"]): s for s in (b2 + samples)}.values())
    cons = consistency_report(merged_dev + b3)
    assert cons["term_conflicts"] == []
    assert cons["family_conflicts"] == []

    rep = evaluate_law5_splits(samples, b3)
    assert rep["test"] is not None
    assert rep["test"]["n"] == 20
