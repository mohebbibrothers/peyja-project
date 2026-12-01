"""ارزیابی extraction روی gold-100 — «عدد سرنوشت» (قلب Phase 1).

منطق نمره‌دهی + اعتبارسنجی مجموعه‌داده‌ی طلایی + برگه‌ی تأیید انسانی.
CLIها (evals/score.py ، peyja gold-score/gold-sheet) فقط لایه‌ی نازک‌اند؛
منطق واقعی اینجاست تا تست‌پذیر و قابل‌استفاده‌ی مجدد باشد.

تصمیمات طراحی نمره‌دهی (و چرایی‌شان):
- قیمت: «تساوی دقیق» + «خطای ≤۲٪» — ۲٪ تحملِ تفاوت‌های واقعی بازار (تخفیف لحظه‌ای/سایز).
  null==null قبول است: «قیمت ندارد» درست تشخیص دادن هم مهارت است (ضدِ حدس‌زدن).
- دسته: تطبیق دقیق رشته — واژگان بسته است پس exact-match منصفانه است.
- ویژگی (رنگ+سایز): همپوشانی ≥۵۰٪ = قبول (کپشن‌های چندویژگی). نمونه‌های بدون
  ویژگیِ طلایی در مخرج «دقت ویژگی» نمی‌آیند (فقط coverage جداگانه گزارش می‌شود).
- گیت‌های Phase 1: قیمت (≤۲٪) ≥ ۸۵٪ | دسته ≥ ۷۵٪ | ویژگی ≥ ۷۵٪.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CATEGORY_VOCAB = {
    "skincare",
    "makeup",
    "perfume",
    "haircare",
    "hygiene",
    "deo_fragrance",
    "other",
}
STOCK_VOCAB = {"in_stock", "out_of_stock", "on_request", "unknown"}
SPLIT_VOCAB = {"dev", "test"}  # قانون ۵: داده‌ی tuning (dev) ≠ داده‌ی ارزیابیِ نهایی (test)

# خانواده‌های معناییِ محصول — سپرِ «خطای انسانی»: همه‌ی اعضا باید یک دسته داشته باشند.
# (همین سازوکار، خطایِ تأییدِ «بادی اسپلش = بهداشتی» را پیش از تصحیحِ شما فریاد می‌زد.)
FAMILY_TERMS: dict[str, list[str]] = {
    "deo_fragrance": [
        "بادی اسپلش",
        "دئودورانت",
        "ضد تعریق",
        "ضدتعریق",
        "مام قارچی",
        "مام",
        "لوسیون بدن",
        "خوشبو کننده",
        "خوشبوکننده",
    ],
    "perfume": ["ادوپرفیوم", "ادکلن", "عطر"],
}
GATE_PRICE = 0.85
GATE_CATEGORY = 0.75
GATE_ATTRIBUTE = 0.75


def price_exact_match(gold_price: int | None, pred_price: int | None) -> bool:
    if gold_price is None and pred_price is None:
        return True
    return gold_price == pred_price


def price_within_tolerance(
    gold_price: int | None, pred_price: int | None, tol: float = 0.02
) -> bool:
    """خطای کمتر از ۲٪ = قابل‌قبول تجاری (اختلاف تخفیف/سایز)."""
    if gold_price is None or pred_price is None:
        return gold_price == pred_price
    return abs(gold_price - pred_price) / max(gold_price, 1) <= tol


def _score_subset(items: list[dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    n = len(items)
    price_em = price_tol = cat_ok = attr_ok = 0
    n_attr = 0
    errors: list[dict[str, Any]] = []

    for sample in items:
        key = sample["id"]
        pred = preds.get(key, {})
        g_price = sample.get("price_toman")
        p_price = pred.get("price_toman")
        if price_exact_match(g_price, p_price):
            price_em += 1
        if price_within_tolerance(g_price, p_price):
            price_tol += 1
        else:
            errors.append({"id": key, "type": "price", "gold": g_price, "pred": p_price})

        # دسته: تک‌دسته = تساوی؛ چنددسته («اسکین‌کر، آرایش») = عضویت در فهرستِ طلایی
        gold_cats = sample.get("categories") or (
            [sample["category"]] if sample.get("category") else []
        )
        p_cat = pred.get("category") or None
        cat_match = (p_cat in gold_cats) if gold_cats else (p_cat is None)
        if cat_match:
            cat_ok += 1
        else:
            errors.append(
                {
                    "id": key,
                    "type": "category",
                    "gold": gold_cats or None,
                    "pred": pred.get("category"),
                }
            )

        g_attrs = set(
            map(str, sample.get("colors", []) + sample.get("sizes", []) + sample.get("shades", []))
        )
        p_attrs = set(
            map(str, pred.get("colors", []) + pred.get("sizes", []) + pred.get("shades", []))
        )
        if g_attrs:
            n_attr += 1
            if len(g_attrs & p_attrs) / len(g_attrs) >= 0.5:
                attr_ok += 1
            else:
                errors.append(
                    {
                        "id": key,
                        "type": "attribute",
                        "gold": sorted(g_attrs),
                        "pred": sorted(p_attrs),
                    }
                )

    stock_items = [
        s for s in items if s.get("stock_state") in {"in_stock", "on_request", "out_of_stock"}
    ]
    stock_ok = sum(
        1
        for s in stock_items
        if (preds.get(s["id"]) or {}).get("stock_state") == s.get("stock_state")
    )

    return {
        "n": n,
        "price_exact_match": round(price_em / n, 4) if n else 0,
        "price_within_2pct": round(price_tol / n, 4) if n else 0,
        "category_accuracy": round(cat_ok / n, 4) if n else 0,
        "attribute_accuracy": round(attr_ok / n_attr, 4) if n_attr else 0,
        "attribute_labeled": n_attr,
        "stock_labeled": len(stock_items),
        "stock_accuracy": round(stock_ok / len(stock_items), 4) if stock_items else 0,
        "gate_price_pass": (price_tol / n >= GATE_PRICE) if n else False,
        "gate_category_pass": (cat_ok / n >= GATE_CATEGORY) if n else False,
        "gate_attribute_pass": (attr_ok / n_attr >= GATE_ATTRIBUTE) if n_attr else True,
        "errors": errors[:50],
    }


def _tokens(text: str | None) -> set[str]:
    """توکن‌های نرمال‌شده برای مقایسه‌ی نام‌ها (بدون حرفِ ربط و با نرمال‌سازی آ/ي/ك)."""
    from peyja.extract.catalog import fold

    stop = {"و", "با", "یا", "در", "برای", "از"}
    return {w for w in fold(text or "").split() if w and w not in stop}


_GENERIC_PRODUCT_HEADS = frozenset(
    {
        "عطر",
        "ادکلن",
        "ادوپرفیوم",
        "رژ",
        "رژ لب",
        "رژلب",
        "کرم",
        "سرم",
        "شامپو",
        "برس",
        "ضد افتاب",
        "ضدافتاب",
        "بالم",
        "تینت",
        "پرفیوم",
    }
)


def _product_match(g: dict[str, Any], p: dict[str, Any], *, strict_multi: bool = False) -> bool:
    """محصولِ طلایی «پیدا شد» اگر: نام‌ها هم‌پوشانی معنادار داشته باشند یا (در تک‌محصوله) برند یکی باشد."""
    from peyja.extract.catalog import canonical_brand, fold

    def _comp(s: Any) -> str:
        return "".join(fold(str(s or "")).split()).casefold()

    raw_name = g.get("name")
    g_names: list[Any] = list(raw_name) if isinstance(raw_name, list) else [raw_name]
    pn_raw = p.get("product_name") or p.get("name_fa") or ""
    p_toks = _tokens(pn_raw)

    # برند یکسان فقط وقتی کافی است که در حالت چندمحصوله‌ی هم‌برند، مدل/نام هم به چیزِ دیگری نخورد
    if g.get("brand") and p.get("brand") and not strict_multi:
        gb = _comp(canonical_brand(str(g["brand"])) or g["brand"])
        pb = _comp(canonical_brand(str(p["brand"])) or p["brand"])
        if gb and pb and (gb == pb or gb in pb or pb in gb):
            return True

    for one in g_names:
        gn = _tokens(one)
        gc, pc = _comp(one), _comp(pn_raw)
        if not gn or not p_toks:
            continue
        # اگر طلایی نام اختصاصی/مدل دارد (مثل «عطر RUBRA» یا «برس فلکسی»)،
        # پیش‌بینیِ صرفاً عمومیِ ۱کلمه‌ای («عطر» یا «رژ لب») نباید رایگان قبول شود
        if strict_multi and len(gn) >= 2 and fold(pn_raw).strip() in _GENERIC_PRODUCT_HEADS:
            continue
        if len(gn & p_toks) / len(gn) >= 0.5:
            return True
        if gc and pc and (gc in pc or (pc in gc and (not strict_multi or len(pc) >= 4))):
            return True

    if strict_multi and g.get("brand") and p.get("brand"):
        # هم‌برند بدون هم‌پوشانی نام فقط وقتی طلایی خودش نام اختصاصی متمایز ندارد
        gb = _comp(canonical_brand(str(g["brand"])) or g["brand"])
        pb = _comp(canonical_brand(str(p["brand"])) or p["brand"])
        if gb and pb and gb == pb and not any(g_names):
            return True
    return False


def score_products(items: list[dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """نکته‌ی ۱ و ۲: بازیابیِ ۱-به-۱ محصولاتِ چندمحصوله + دقتِ نام/برندِ تک‌محصوله‌ها.

    product_recall = سهمِ محصولاتِ طلایی که موتور پیدا کرد (هر پیش‌بینی حداکثر ۱ محصول طلایی را پوشش می‌دهد).
    product_precision = سهمِ تکه‌هایِ پیش‌بینی که واقعاً محصول بودند (تکه‌ی زائد = آفتِ کاتالوگ).
    """
    multi = [s for s in items if s.get("products")]
    found = total = 0
    matched_pred = pred_total = 0
    for s in multi:
        p_prods = (preds.get(s["id"]) or {}).get("products") or []
        g_prods = s["products"]
        # اگر همه‌ی محصولات یک برند دارند (مثل کلکسیون Anteros)، تطابق صریحِ نام الزامی است
        distinct_brands = {
            str(g.get("brand") or "").strip().lower() for g in g_prods if g.get("brand")
        }
        same_brand_pack = len(distinct_brands) <= 1 and len(g_prods) >= 2
        used_p: set[int] = set()
        used_g: set[int] = set()
        for gi, g in enumerate(g_prods):
            total += 1
            for pi, p in enumerate(p_prods):
                if pi in used_p:
                    continue
                if _product_match(g, p, strict_multi=same_brand_pack):
                    found += 1
                    used_p.add(pi)
                    used_g.add(gi)
                    break
        pred_total += len(p_prods)
        matched_pred += len(used_p)

    named = [s for s in items if s.get("product_name")]
    name_hits = sum(
        1
        for s in named
        if _product_match({"name": s["product_name"], "brand": None}, preds.get(s["id"]) or {})
    )
    branded = [s for s in items if s.get("brand")]
    brand_hits = sum(
        1
        for s in branded
        if _product_match({"name": None, "brand": s["brand"]}, preds.get(s["id"]) or {})
    )
    return {
        "product_labeled": total,
        "product_recall": round(found / total, 4) if total else 0,
        "product_precision": round(matched_pred / pred_total, 4) if pred_total else 0,
        "name_labeled": len(named),
        "name_accuracy": round(name_hits / len(named), 4) if named else 0,
        "brand_labeled": len(branded),
        "brand_accuracy": round(brand_hits / len(branded), 4) if branded else 0,
    }


def consistency_report(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """سپرِ «خطای انسانیِ» برچسب‌زنی — تضادهای متقاطع را بدونِ رحم پیدا می‌کند.

    سه سطح:
    1. تضادِ واژه‌ای: یک واژه‌ی محصول در دو نمونه دسته‌های متفاوت گرفته.
    2. تضادِ خانوادگی: اعضای یک خانواده (دئو/عطر …) دسته‌های متناقض دارند —
       دقیقاً همان چیزی که «بادی اسپلش=بهداشتی» را لو می‌داد.
    3. هشدار: واژه‌ی محصول هست ولی دسته‌ی null — «شاید محصولی هست که برچسب نخورده».
    """
    from peyja.extract.catalog import matched_terms

    term_cats: dict[str, set[str]] = {}
    fam_cats: dict[str, set[str]] = {}
    null_with_term: list[str] = []
    for s in samples:
        sid = str(s.get("id") or "?")
        prods = s.get("products") or []
        # برای پست‌های چندمحصوله‌ای که هر زیرمحصول دسته‌ی خودش را دارد، هر محصول جدا بررسی می‌شود
        if prods and (
            s.get("categories") or len({p.get("category") for p in prods if p.get("category")}) > 1
        ):
            for p in prods:
                pcat = p.get("category")
                ptext = str(p.get("name") or "")
                for fam, terms in FAMILY_TERMS.items():
                    hits = matched_terms(ptext, terms)
                    if hits and pcat:
                        fam_cats.setdefault(fam, set()).add(str(pcat))
                        for h in hits:
                            term_cats.setdefault(h, set()).add(str(pcat))
            continue

        text = (s.get("caption") or "") + " " + " ".join(str(p.get("name") or "") for p in prods)
        gold_cats = set(s.get("categories") or [])
        if s.get("category"):
            gold_cats.add(str(s["category"]))
        for p in prods:
            if p.get("category"):
                gold_cats.add(str(p["category"]))
        fam_hits = {fam: matched_terms(text, terms) for fam, terms in FAMILY_TERMS.items()}
        for fam, hits in fam_hits.items():
            if not hits:
                continue
            if gold_cats:
                fam_cats.setdefault(fam, set()).update(gold_cats)
            else:
                null_with_term.append(f"{sid}: واژه‌های {hits} از خانواده‌ی {fam} ولی دسته null")
            for h in hits:
                if gold_cats:
                    term_cats.setdefault(h, set()).update(gold_cats)

    term_conflicts = [
        f"تضادِ واژه‌ای «{t}»: دسته‌های {sorted(c)}" for t, c in term_cats.items() if len(c) > 1
    ]
    family_conflicts = [
        f"تضادِ خانواده‌ی {fam}: دسته‌های {sorted(c)}" for fam, c in fam_cats.items() if len(c) > 1
    ]
    return {
        "term_conflicts": sorted(term_conflicts),
        "family_conflicts": sorted(family_conflicts),
        "null_with_term": sorted(null_with_term),
        "families": {fam: sorted(c) for fam, c in fam_cats.items()},
    }


def calibration_report(
    gold: list[dict[str, Any]], preds: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """کالیبراسیونِ اعتماد با ECE (Expected Calibration Error) و Brier Score."""
    bins: dict[str, list[tuple[float, bool]]] = {"<۰.۴": [], "۰.۴–۰.۷": [], "≥۰.۷": []}
    all_pairs: list[tuple[float, bool]] = []
    for s in gold:
        gold_cats = s.get("categories") or ([s["category"]] if s.get("category") else [])
        if not gold_cats:
            continue
        p = preds.get(s["id"]) or {}
        c = max(0.0, min(1.0, float(p.get("confidence") or 0.0)))
        ok = p.get("category") in gold_cats
        key = "≥۰.۷" if c >= 0.7 else ("۰.۴–۰.۷" if c >= 0.4 else "<۰.۴")
        bins[key].append((c, ok))
        all_pairs.append((c, ok))

    total = len(all_pairs)
    ece = (
        sum(
            (len(v) / total)
            * abs((sum(1 for _, ok in v if ok) / len(v)) - (sum(c for c, _ in v) / len(v)))
            for v in bins.values()
            if v
        )
        if total
        else 0.0
    )
    brier = sum((c - (1.0 if ok else 0.0)) ** 2 for c, ok in all_pairs) / total if total else 0.0
    out: dict[str, Any] = {
        k: {
            "n": len(v),
            "accuracy": round(sum(1 for _, ok in v if ok) / len(v), 3) if v else None,
            "mean_conf": round(sum(c for c, _ in v) / len(v), 3) if v else None,
        }
        for k, v in bins.items()
    }
    out["ece"] = round(ece, 4)
    out["brier_score"] = round(brier, 4)
    return out


def lexicon_audit(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """ضدِ بیش‌برازش (قانون ۵): کلیدهایِ مرده/تک‌نمونه‌ایِ واژگانِ دسته را افشا می‌کند."""
    from peyja.extract.pipeline import CATEGORY_MAP, _fold_fa, _key_hits

    counts: dict[str, int] = {}
    for key in CATEGORY_MAP:
        n = 0
        for s in samples:
            text = (s.get("caption") or "").replace("\u200c", " ")
            if _key_hits(_fold_fa(text), _fold_fa(key)):
                n += 1
        counts[key] = n
    return {
        "dead_keys": sorted(k for k, n in counts.items() if n == 0),
        "single_sample_keys": sorted(k for k, n in counts.items() if n == 1),
        "counts": counts,
    }


def score(gold: list[dict[str, Any]], preds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """نمره‌ی کل + تفکیک‌ها: مصنوعی/واقعی و — قانون ۵ — dev/test.

    نمونه‌های `split=test` هرگز در tuning موتور دیده نمی‌شوند؛ نمره‌شان «عددِ رسمی»
    است و dev_only همان نمره‌ی خوش‌بینانه‌ی tuning است (گزارشِ صادقانه).
    """
    result = _score_subset(gold, preds)
    result.update(score_products(gold, preds))
    synthetic = [s for s in gold if s.get("synthetic")]
    real = [s for s in gold if not s.get("synthetic")]
    if synthetic and real:
        result["real_only"] = _score_subset(real, preds)
        result["synthetic_only"] = _score_subset(synthetic, preds)
    dev = [s for s in gold if s.get("split", "dev") == "dev"]
    test = [s for s in gold if s.get("split") == "test"]
    if test:
        result["dev_only"] = {**_score_subset(dev, preds), **score_products(dev, preds)}
        result["test_only"] = {**_score_subset(test, preds), **score_products(test, preds)}
    return result


def bench_offline_latency(
    samples: list[dict[str, Any]],
    extractor: Any,
) -> dict[str, float]:
    """بنچمارک تأخیر موتور آفلاین (میلی‌ثانیه در هر پست) — گیت ضد ReDoS و گلوگاه CPU."""
    import time

    lat_ms: list[float] = []
    for s in samples:
        cap = str(s.get("caption") or "")
        t0 = time.perf_counter()
        extractor(cap)
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
    if not lat_ms:
        return {"n": 0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    lat_ms.sort()
    n = len(lat_ms)
    return {
        "n": float(n),
        "p50_ms": round(lat_ms[int(0.5 * (n - 1))], 3),
        "p95_ms": round(lat_ms[min(n - 1, int(0.95 * n))], 3),
        "max_ms": round(lat_ms[-1], 3),
    }


def validate_gold(samples: list[dict[str, Any]]) -> list[str]:
    """اعتبارسنجی خودِ مجموعه‌ی طلایی — پیش از هر نمره‌ای باید سالم باشد."""
    issues: list[str] = []
    seen: set[str] = set()
    for s in samples:
        sid = str(s.get("id") or "?")
        if not s.get("id"):
            issues.append("نمونه‌ای بدون id وجود دارد")
            continue
        if sid in seen:
            issues.append(f"{sid}: id تکراری")
        seen.add(sid)
        if not (s.get("caption") or "").strip():
            issues.append(f"{sid}: کپشن خالی")
        for f in ("price_toman", "old_price_toman"):
            v = s.get(f)
            if v is not None and (not isinstance(v, int) or not (1_000 <= v <= 5_000_000_000)):
                issues.append(f"{sid}: {f}={v} خارج از بازه‌ی معقول")
        if (
            s.get("price_toman") is not None
            and s.get("old_price_toman") is not None
            and s["old_price_toman"] < s["price_toman"]
        ):
            issues.append(f"{sid}: قیمت قدیم کمتر از قیمت فعلی است")
        cat = s.get("category")
        if cat is not None and cat not in CATEGORY_VOCAB:
            issues.append(f"{sid}: دسته‌ی ناشناخته «{cat}»")
        for c in s.get("categories") or []:
            if c not in CATEGORY_VOCAB:
                issues.append(f"{sid}: دسته‌ی چندگانه‌ی ناشناخته «{c}»")
        seen_sub: set[tuple[str, str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = set()
        for p in s.get("products") or []:
            pc = p.get("category")
            if pc is not None and pc not in CATEGORY_VOCAB:
                issues.append(f"{sid}: دسته‌ی محصولِ چندمحصوله ناشناخته «{pc}»")
            pn = p.get("name") or p.get("product_name")
            pn_key = " ".join(str(pn).split()).casefold() if isinstance(pn, str) else str(pn or "")
            pb_key = str(p.get("brand") or "").strip().casefold()
            p_colors = tuple(sorted(str(c).strip().casefold() for c in (p.get("colors") or [])))
            p_shades = tuple(sorted(str(sh).strip().casefold() for sh in (p.get("shades") or [])))
            p_sizes = tuple(sorted(str(sz).strip().casefold() for sz in (p.get("sizes") or [])))
            if pn_key:
                sig = (pn_key, pb_key, p_colors, p_shades, p_sizes)
                if sig in seen_sub:
                    issues.append(f"{sid}: محصول تکراری در فهرست چندمحصوله «{pn}»")
                seen_sub.add(sig)
        st = s.get("stock_state")
        if st is not None and st not in STOCK_VOCAB:
            issues.append(f"{sid}: وضعیت موجودی ناشناخته «{st}»")
        if s.get("split", "dev") not in SPLIT_VOCAB:
            issues.append(f"{sid}: split ناشناخته «{s.get('split')}»")
    # سپرِ خطای انسانی: تضادهای برچسبی باید پیش از نمره‌دهی لو بروند (قانون ۵)
    rep = consistency_report(samples)
    issues.extend(rep["term_conflicts"])
    issues.extend(rep["family_conflicts"])
    return issues


def render_verification_sheet(samples: list[dict[str, Any]]) -> str:
    """برگه‌ی تأیید انسانیِ متنی (Markdown) — کپشن کامل، برای ثبت در مخزن."""
    lines = [
        "# برگه‌ی تأیید انسانی gold-100",
        "",
        "> هر ردیف را با کپشن اصلی مقایسه کنید؛ اگر برچسب درست است ☑ بزنید،",
        "> اگر غلط است همان‌جا اصلاح کنید (طبق قاعده: «هر ایرانی چطور می‌خواند»).",
        "> نسخه‌ی تعاملی (تیک‌خور + خروجی اصلاحات): `verification.html` را در مرورگر باز کنید.",
        "",
        "> ستونِ **موجودی تأییدنشده** است (نکته‌ی ۳ بررس): in_stock=«موجود» · "
        "on_request=«استعلام در دایرکت/کامنت» · unknown=«نامشخص».",
        "",
        "| # | کپشن (کامل) | نام محصول | قیمت (تومان) | دسته | برند | رنگ/سایز/شید | موجودی | تأیید |",
        "|---|------------|----------|--------------|------|------|------------|--------|------|",
    ]
    for s in samples:
        cap = (s.get("caption") or "").replace("\n", " ").replace("|", "/")
        attrs = (
            "،".join(
                list(s.get("colors", [])) + list(s.get("sizes", [])) + list(s.get("shades", []))
            )
            or "—"
        )
        syn = " *(synthetic)*" if s.get("synthetic") else ""
        lines.append(
            f"| {s['id']}{syn} | {cap} | {s.get('product_name') or '—'} | "
            f"{s.get('price_toman') or '—'} | "
            f"{s.get('category') or '/'.join(s.get('categories', [])) or '—'} | "
            f"{s.get('brand') or '—'} | {attrs} | "
            f"{s.get('stock_state') or '—'} | ☐ |"
        )
    lines.append("")
    return "\n".join(lines)


def _thumb_data_uri(image_path: str | None, max_px: int = 1024, quality: int = 84) -> str | None:
    """تبدیل تصویر محلی محصول به data URI باوضوح‌بالا برای خوانایی کامل متن و قیمت در برگه‌ی تأیید."""
    if not image_path:
        return None
    from pathlib import Path

    p = Path(image_path)
    if not p.is_file():
        return None
    import base64
    import io

    try:
        from PIL import Image

        with Image.open(p) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((max_px, max_px))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        raw = p.read_bytes()
        if len(raw) > 850_000:
            return None
        ext = p.suffix.lower().lstrip(".") or "jpeg"
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _audio_data_uri(audio_path: str | None) -> str | None:
    """تبدیل فایل صوتی استخراج‌شده (MP3 سبک در صورت وجود، وگرنه WAV) به data URI."""
    if not audio_path:
        return None
    from pathlib import Path

    p = Path(audio_path)
    if p.suffix.lower() == ".wav" and p.with_suffix(".mp3").is_file():
        p = p.with_suffix(".mp3")
    if not p.is_file() or p.stat().st_size > 2_500_000:
        return None
    import base64

    ext = p.suffix.lower().lstrip(".") or "wav"
    mime = {"wav": "audio/wav", "mp3": "audio/mpeg", "ogg": "audio/ogg"}.get(ext, f"audio/{ext}")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode("ascii")


def render_verification_html(samples: list[dict[str, Any]]) -> str:
    """برگه‌ی تأییدِ تعاملی (HTML) — تصویر محصول، تیک‌خور، کپشن کامل، دکمه‌ی «خروجیِ اصلاحات».

    مشکلات نسخه‌ی قبلی اینجا حل شد: کپشن خلاصه نمی‌شود، ☐ واقعاً تیک می‌خورد،
    تصویر واقعی محصول کنار کپشن نمایش داده می‌شود، و اصلاحات به‌صورت JSON قابل کپی و بازگردانی است.
    """
    import html
    import json as _json

    cats = ("", "skincare", "makeup", "perfume", "haircare", "deo_fragrance", "hygiene", "other")
    rows = []
    for s in samples:
        syn = " 🧪synthetic" if s.get("synthetic") else ""
        seller = str(s.get("source_username") or s.get("seller") or "")
        seller_badge = f' <span class="seller">@{html.escape(seller)}</span>' if seller else ""
        mt = s.get("media_type")
        slide_paths: list[str] = [
            str(p) for p in (s.get("image_paths") or s.get("keyframes") or []) if p
        ]
        if not slide_paths and s.get("image_path"):
            slide_paths = [str(s["image_path"])]
        if mt in (2, "video"):
            media_badge = (
                f' <span class="mbadge vid">🎬 ویدئو ({len(slide_paths)} فریم)</span>'
                if len(slide_paths) > 1
                else ' <span class="mbadge vid">🎬 ویدئو (فقط کاور)</span>'
            )
        elif len(slide_paths) > 1 or mt in (8, "carousel"):
            media_badge = f' <span class="mbadge car">🖼 آلبوم ({len(slide_paths)} اسلاید)</span>'
        else:
            media_badge = ""

        cap = html.escape(s.get("caption") or "")
        thumbs: list[str] = []
        for idx_s, sp in enumerate(slide_paths, 1):
            uri = _thumb_data_uri(sp, max_px=1024, quality=84)
            if uri:
                lbl = (
                    f'<span class="snum">{idx_s}/{len(slide_paths)}</span>'
                    if len(slide_paths) > 1
                    else ""
                )
                thumbs.append(
                    f'<div class="slide">{lbl}<img class="thumb" src="{uri}" '
                    f'alt="{html.escape(str(s["id"]))} - {idx_s}/{len(slide_paths)}" '
                    f'onclick="openZoom(this)" title="کلیک برای بزرگ‌نمایی وضوح کامل"></div>'
                )
        audio_uri = _audio_data_uri(s.get("audio_path"))
        audio_html = (
            f'<div class="media-extra"><audio controls preload="none" src="{audio_uri}"></audio></div>'
            if audio_uri
            else ""
        )
        transcript_txt = str(s.get("video_transcript") or "").strip()
        transcript_html = (
            f'<div class="vscript">🎙 گفتار ویدیو: {html.escape(transcript_txt)}</div>'
            if transcript_txt
            else ""
        )
        thumb_html = (
            f'<div class="media-col"><div class="gallery">{"".join(thumbs)}</div>{audio_html}</div>'
            if thumbs
            else '<div class="thumb empty">بدون تصویر</div>'
        )
        prods_list = s.get("products") or []
        multi_pill = ""
        prods_json_str = _json.dumps(prods_list, ensure_ascii=False) if prods_list else ""
        if prods_list:
            items_html = "".join(
                f"<li><b>{html.escape(str(p.get('name') or p.get('product_name') or '?'))}</b>"
                + (f" — {html.escape(str(p['brand']))}" if p.get("brand") else "")
                + (f" [{html.escape(str(p['category']))}]" if p.get("category") else "")
                + (f" · {int(p['price_toman']):,}ت" if p.get("price_toman") is not None else "")
                + (
                    f" · قبلی: {int(p['old_price_toman']):,}ت"
                    if p.get("old_price_toman") is not None
                    else ""
                )
                + (f" · {p['volume_ml']}ml" if p.get("volume_ml") else "")
                + (f" · SPF{p['spf']}" if p.get("spf") else "")
                + "</li>"
                for p in prods_list
            )
            multi_pill = (
                f'<details class="mprods" open><summary>📦 {len(prods_list)} محصول شناسایی‌شده</summary>'
                f'<ol style="margin:.3rem 0 .2rem;padding-right:1.3rem">{items_html}</ol></details>'
            )
        notes_txt = str(s.get("notes") or "").strip()
        notes_html = (
            f'<div class="note-line">📝 {html.escape(notes_txt)}</div>' if notes_txt else ""
        )
        vals: dict[str, str] = {
            "product_name": str(s.get("product_name") or ""),
            "price_toman": str(s.get("price_toman") if s.get("price_toman") is not None else ""),
            "old_price_toman": str(
                s.get("old_price_toman") if s.get("old_price_toman") is not None else ""
            ),
            "category": str(s.get("category") or ""),
            "brand": str(s.get("brand") or ""),
            "volume_ml": str(s.get("volume_ml") if s.get("volume_ml") is not None else ""),
            "spf": str(s.get("spf") if s.get("spf") is not None else ""),
            "shades": "،".join(map(str, s.get("shades", []))),
            "colors": "،".join(map(str, s.get("colors", []))),
            "sizes": "،".join(map(str, s.get("sizes", []))),
            "stock_state": str(s.get("stock_state") or "unknown"),
            "products_json": prods_json_str,
            "notes": notes_txt,
        }
        original = _json.dumps(vals, ensure_ascii=False)
        cat_opts = "".join(
            f'<option value="{html.escape(c)}"{" selected" if c == vals["category"] else ""}>'
            f"{c or '— دسته / غیرمحصول —'}</option>"
            for c in cats
        )
        if vals["category"] not in cats:
            cat_opts += f'<option value="{html.escape(vals["category"])}" selected>{html.escape(vals["category"])}</option>'
        fields = (
            f'<input data-f="product_name" value="{html.escape(vals["product_name"])}" data-orig="{html.escape(vals["product_name"])}" style="width:11rem" placeholder="نام محصول (یا خالی)">'
            f'<input data-f="price_toman" value="{vals["price_toman"]}" data-orig="{vals["price_toman"]}" style="width:8rem" placeholder="قیمت (تومان)">'
            f'<input data-f="old_price_toman" value="{vals["old_price_toman"]}" data-orig="{vals["old_price_toman"]}" style="width:7.5rem" placeholder="قیمت قبلی">'
            f'<select data-f="category" data-orig="{html.escape(vals["category"])}">{cat_opts}</select>'
            f'<input data-f="brand" value="{html.escape(vals["brand"])}" data-orig="{html.escape(vals["brand"])}" style="width:6.5rem" placeholder="برند">'
            f'<input data-f="volume_ml" value="{vals["volume_ml"]}" data-orig="{vals["volume_ml"]}" style="width:4.2rem" placeholder="حجم ml">'
            f'<input data-f="spf" value="{vals["spf"]}" data-orig="{vals["spf"]}" style="width:3.8rem" placeholder="SPF">'
            f'<input data-f="shades" value="{html.escape(vals["shades"])}" data-orig="{html.escape(vals["shades"])}" style="width:5.5rem" placeholder="شیدها">'
            f'<input data-f="colors" value="{html.escape(vals["colors"])}" data-orig="{html.escape(vals["colors"])}" style="width:7rem" placeholder="رنگ‌ها">'
            f'<input data-f="sizes" value="{html.escape(vals["sizes"])}" data-orig="{html.escape(vals["sizes"])}" style="width:5.5rem" placeholder="سایز/وزن">'
            f'<select data-f="stock_state" data-orig="{vals["stock_state"]}">'
            + "".join(
                f"<option{' selected' if v == vals['stock_state'] else ''}>{v}</option>"
                for v in ("in_stock", "out_of_stock", "on_request", "unknown")
            )
            + "</select>"
            + f'<input data-f="notes" value="{html.escape(vals["notes"])}" data-orig="{html.escape(vals["notes"])}" style="width:100%" placeholder="توضیح/یادداشت بررسی">'
            + (
                f'<textarea data-f="products_json" style="width:100%;height:4.2rem;font-size:.74rem" placeholder="JSON چندمحصولی">{html.escape(vals["products_json"])}</textarea>'
                if prods_list
                else f'<input type="hidden" data-f="products_json" value="{html.escape(vals["products_json"])}">'
            )
        )
        rows.append(
            f'<div class="row" data-id="{s["id"]}" data-original=\'{html.escape(original)}\'>'
            f'<label class="ok"><input type="checkbox" class="verify"> تأیید</label>'
            f"{thumb_html}"
            f'<div class="meta"><b>{s["id"]}{syn}</b>{seller_badge}{media_badge}{multi_pill}'
            f"{transcript_html}{notes_html}"
            f'<div class="cap">{cap}</div></div>'
            f'<div class="fields">{fields}</div></div>'
        )
    body = "\n".join(rows)
    template = """<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<title>برگه‌ی تأیید gold-100 (وضوح کامل + اسلاید + ویدیو)</title>
<style>
 body{font-family:Vazirmatn,Tahoma,sans-serif;background:#111827;color:#e5e7eb;margin:0;padding:1rem}
 h1{font-size:1.2rem} .bar{position:sticky;top:0;background:#111827;padding:.6rem 0;z-index:5;border-bottom:1px solid #1f2937}
 .row{display:flex;gap:.9rem;align-items:flex-start;background:#1f2937;border-radius:.6rem;padding:.8rem;margin:.6rem 0;flex-wrap:wrap}
 .ok{display:flex;align-items:center;gap:.35rem;white-space:nowrap;padding-top:.3rem}
 .media-col{display:flex;flex-direction:column;gap:.4rem;max-width:34rem;flex-shrink:0}
 .gallery{display:flex;gap:.45rem;max-width:34rem;overflow-x:auto;padding-bottom:.3rem}
 .media-extra audio{width:100%;max-width:22rem;height:32px}
 .slide{position:relative;flex-shrink:0;cursor:zoom-in}
 .snum{position:absolute;top:4px;right:4px;background:rgba(17,24,39,.88);color:#f9fafb;font-size:.72rem;padding:.05rem .35rem;border-radius:.25rem;z-index:2}
 .thumb{width:185px;height:185px;object-fit:contain;border-radius:.5rem;border:1px solid #374151;flex-shrink:0;background:#0b1220;transition:transform .15s}
 .thumb:hover{border-color:#60a5fa}
 .thumb.empty{display:flex;align-items:center;justify-content:center;font-size:.75rem;color:#6b7280}
 .mbadge{font-size:.7rem;border-radius:.3rem;padding:.1rem .4rem;margin-right:.35rem}
 .mbadge.car{background:#1e40af;color:#dbeafe} .mbadge.vid{background:#6d28d9;color:#ede9fe}
 .mprods{font-size:.75rem;color:#fcd34d;margin-top:.2rem}
 .vscript{font-size:.76rem;color:#a7f3d0;background:#064e3b;border-radius:.35rem;padding:.25rem .45rem;margin-top:.25rem}
 .note-line{font-size:.74rem;color:#bfdbfe;background:#172554;border-radius:.35rem;padding:.2rem .45rem;margin-top:.25rem}
 .seller{font-size:.75rem;color:#93c5fd;margin-right:.4rem;direction:ltr;display:inline-block}
 .meta{flex:1;min-width:16rem} .cap{white-space:pre-wrap;font-size:.82rem;color:#d1d5db;max-height:11rem;overflow:auto;margin-top:.3rem;line-height:1.55}
 .fields{display:flex;flex-wrap:wrap;gap:.35rem;max-width:34rem}
 input,select{background:#374151;color:#f9fafb;border:.5px solid #4b5563;border-radius:.35rem;padding:.3rem .45rem;font-size:.82rem}
 button{background:#2563eb;color:#fff;border:0;border-radius:.5rem;padding:.55rem 1rem;font-size:.95rem;cursor:pointer;margin-left:.5rem}
 textarea{width:97%;height:10rem;background:#0b1220;color:#a7f3d0;border-radius:.5rem;padding:.6rem;font-size:.8rem}
 .row.done{opacity:.55} .tag{font-size:.75rem;background:#065f46;border-radius:.4rem;padding:.15rem .5rem}
 #zoomModal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:99;align-items:center;justify-content:center;flex-direction:column;gap:.6rem;padding:1rem}
 #zoomModal.open{display:flex}
 #zoomImg{max-width:94vw;max-height:82vh;object-fit:contain;border-radius:.5rem;border:1px solid #4b5563}
 #zoomCap{color:#e5e7eb;font-size:.9rem}
 .zbtn{background:#374151;padding:.35rem .9rem;font-size:.9rem}
</style></head><body>
<h1>☑ برگه‌ی تأیید انسانی gold-100 — «وضوح کامل + اسلایدها + فریم/صوت ویدیو»</h1>
<div class="bar">
 <span class="tag" id="progress">0 / 0 تأیید شده</span>
 <button onclick="verifyAll()">تأیید همه</button>
 <button onclick="makeReport()">ساختِ خروجیِ اصلاحات</button>
 <button onclick="document.getElementById('out').select();document.execCommand('copy')">کپیِ خروجی</button>
</div>
<p style="font-size:.85rem;color:#9ca3af">روی هر تصویر یا فریم ویدیو <b>کلیک کنید</b> تا با وضوح کامل (۱۰۲۴px) و دکمه‌ی اسلاید بعدی/قبلی بزرگ‌نمایی شود. کپشن‌ها کامل‌اند. برای هر ردیف: اگر درست است ☑ بزنید؛
اگر غلط است (یا غیرمحصول است) فیلدها را اصلاح کنید و ☐ را باز بگذارید.
برای پست غیرمحصول، <code>category</code> را روی «— دسته / غیرمحصول —» و قیمت را خالی بگذارید.
در پایان «ساختِ خروجیِ اصلاحات» را بزنید و متن JSON را برای پیجا بفرستید.<br>
راهنمای موجودی: <b>in_stock</b>=«موجود» · <b>on_request</b>=«قیمت/موجودی با استعلام در دایرکت/کامنت» · <b>unknown</b>=«نامشخص».</p>
__ROWS__
<h2 style="font-size:1rem">خروجیِ اصلاحات (JSON)</h2>
<textarea id="out" readonly></textarea>
<div id="zoomModal" onclick="if(event.target===this)closeZoom()">
 <img id="zoomImg" src="" alt="">
 <div id="zoomCap"></div>
 <div>
  <button class="zbtn" onclick="stepZoom(-1)">◀ اسلاید قبلی</button>
  <button class="zbtn" onclick="stepZoom(1)">اسلاید بعدی ▶</button>
  <button class="zbtn" onclick="closeZoom()">بستن (Esc)</button>
 </div>
</div>
<script>
let zoomSlides=[], zoomIdx=0;
function openZoom(imgEl){
 const gal=imgEl.closest('.gallery');
 zoomSlides=gal?Array.from(gal.querySelectorAll('img.thumb')):[imgEl];
 zoomIdx=Math.max(0,zoomSlides.indexOf(imgEl));
 showZoom();
}
function showZoom(){
 if(!zoomSlides.length)return;
 const cur=zoomSlides[zoomIdx];
 document.getElementById('zoomImg').src=cur.src;
 document.getElementById('zoomCap').textContent=(cur.alt||'')+' ('+(zoomIdx+1)+' از '+zoomSlides.length+')';
 document.getElementById('zoomModal').classList.add('open');
}
function stepZoom(d){
 if(!zoomSlides.length)return;
 zoomIdx=(zoomIdx+d+zoomSlides.length)%zoomSlides.length;
 showZoom();
}
function closeZoom(){document.getElementById('zoomModal').classList.remove('open');}
document.addEventListener('keydown',e=>{
 if(!document.getElementById('zoomModal').classList.contains('open'))return;
 if(e.key==='Escape')closeZoom();
 else if(e.key==='ArrowLeft')stepZoom(1);
 else if(e.key==='ArrowRight')stepZoom(-1);
});
function refresh(){
 let all=document.querySelectorAll('.row'),d=0;
 all.forEach(r=>{if(r.querySelector('.verify').checked){r.classList.add('done');d++}else r.classList.remove('done')});
 document.getElementById('progress').textContent=d+' / '+all.length+' تأیید شده';
}
document.addEventListener('change',refresh);
function verifyAll(){document.querySelectorAll('.verify').forEach(c=>c.checked=true);refresh()}
function makeReport(){
 const report=[];
 document.querySelectorAll('.row').forEach(r=>{
  const orig=JSON.parse(r.dataset.original),cur={};
  r.querySelectorAll('[data-f]').forEach(el=>cur[el.dataset.f]=el.value);
  const changed={};
  for(const k in orig){if(String(cur[k])!==String(orig[k]))changed[k]={old:orig[k],new:cur[k]}}
  const checked=r.querySelector('.verify').checked;
  if(!checked||Object.keys(changed).length>0){
   report.push({id:r.dataset.id,verified:checked,changes:changed});
  }
 });
    document.getElementById('out').value=JSON.stringify(report,null,1);
}
refresh();
</script></body></html>"""
    return template.replace("__ROWS__", body)


def note5_hygiene_audit(samples: list[dict[str, Any]]) -> list[str]:
    """ممیزی نکته‌ی ۵: هیچ نام محصول یا زیرمحصولی نباید برند یا کد شیدِ مجزا را تکرار کند."""
    issues: list[str] = []
    for s in samples:
        sid = str(s.get("id") or "?")
        b = str(s.get("brand") or "").strip()
        pn = str(s.get("product_name") or "")
        if b and pn and b.replace(" ", "").casefold() in pn.replace(" ", "").casefold():
            issues.append(f"{sid}: برند «{b}» داخل product_name=«{pn}» تکرار شده است")
        for idx, p in enumerate(s.get("products") or []):
            pb = str(p.get("brand") or "").strip()
            ppn = str(p.get("name") or p.get("name_fa") or "")
            if pb and ppn and pb.replace(" ", "").casefold() in ppn.replace(" ", "").casefold():
                issues.append(f"{sid}[{idx}]: برند «{pb}» داخل نام زیرمحصول=«{ppn}» تکرار شده است")
            for sh in p.get("shades") or []:
                sh_s = str(sh or "").strip()
                if sh_s and sh_s in ppn:
                    issues.append(
                        f"{sid}[{idx}]: شید «{sh_s}» داخل نام زیرمحصول=«{ppn}» تکرار شده است"
                    )
    return issues


def evaluate_law5_splits(
    dev_items: list[dict[str, Any]],
    test_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """ارزیابی صادقانه‌ی قانون ۵ روی دو دسته‌ی ایزوله‌ی dev و test بدون هیچ‌گونه tuning روی test."""
    from peyja.extract.pipeline import ExtractionPipeline

    combined = list(dev_items) + list(test_items)
    preds: dict[str, dict[str, Any]] = {}
    for s in combined:
        cap = str(s.get("caption") or "")
        pred = ExtractionPipeline.extract_signals_fa(cap)
        pred["products"] = ExtractionPipeline.extract_multi_fa(cap)
        preds[str(s["id"])] = pred

    scores = score(combined, preds)
    dev_preds = {str(s["id"]): preds[str(s["id"])] for s in dev_items}
    adv_path = Path(__file__).resolve().parents[2] / "evals" / "gold-100" / "adversarial.json"
    adv_items: list[dict[str, Any]] = (
        json.loads(adv_path.read_text(encoding="utf-8")) if adv_path.is_file() else []
    )
    law5_4 = lexicon_audit(list(dev_items) + adv_items)
    return {
        "dev": scores.get("dev_only") or scores,
        "test": scores.get("test_only"),
        "dev_validation": validate_gold(dev_items),
        "test_validation": validate_gold(test_items) if test_items else [],
        "test_hygiene_note5": note5_hygiene_audit(test_items) if test_items else [],
        "cross_consistency": consistency_report(combined),
        "calibration_dev": calibration_report(dev_items, dev_preds),
        "lexicon_audit_dev": lexicon_audit(dev_items),
        "lexicon_audit_law5_4": {
            "dead_keys": law5_4["dead_keys"],
            "single_sample_count": len(law5_4["single_sample_keys"]),
            "total_keys": len(law5_4["counts"]),
        },
    }
