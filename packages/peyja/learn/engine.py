"""حلقه‌ی خودیادگیریِ بسته‌حلقه (Grounded Continual Learning — ضد Model Collapse و وفادار به قانون ۵).

چرا خودیادگیریِ خام (تولید برچسب توسط مدل روی خروجی خودش بدون مرسای بیرونی) رد می‌شود؟
  چون به فروپاشی مدل (Model Collapse) و نقض قانون ۵ منجر می‌شود.
در عوض این ماژول چهار حلقه‌ی واقعی و علمی را پیاده‌سازی می‌کند:
  ۱. کشف خودکارِ واژگانِ جدید (Open-Set OOV Brand/Term Discovery) از الگوهای نحوی و هشتگ‌ها.
  ۲. انتخاب فعالِ هوشمند (Active Uncertainty & Dual-Path Disagreement Sampling) —
     فقط ~۵–۱۰٪ موارد مبهم یا دارای برند ناشناخته به صف بازبینی کوتاه می‌روند، نه کل کرال.
  ۳. جذب خودکارِ تجربه از چت فروشنده (`seller_echo` → `experience_samples` فقط در `split=dev`).
  ۴. بازیابیِ چندنمونه‌ایِ پویا (`retrieve_few_shot_examples`) برای VLM بدون دست‌زدن به `split=test`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from peyja.extract.caption import COLOR_WORDS, LATIN_TONES
from peyja.extract.catalog import (
    BENEFIT_TERMS,
    BRAND_ALIASES,
    BRANDS,
    PRODUCT_TERMS,
    canonical_brand,
    find_brand,
    find_product_name,
    fold,
)
from peyja.extract.pipeline import ExtractionPipeline

_STOPWORDS_FA: set[str] = {
    "و",
    "با",
    "یا",
    "در",
    "به",
    "از",
    "برای",
    "این",
    "اینجا",
    "اینا",
    "آن",
    "هم",
    "که",
    "رو",
    "را",
    "تا",
    "بی",
    "فقط",
    "همه",
    "های",
    "ها",
    "هایش",
    "موجود",
    "دایرکت",
    "سفارش",
    "قیمت",
    "محصول",
    "محصولات",
    "فروش",
    "فروشگاه",
    "خرید",
    "ارسال",
    "رایگان",
    "تخفیف",
    "ویژه",
    "بلک",
    "فرایدی",
    "اصل",
    "اورجینال",
    "اوریجینال",
    "باکیفیت",
    "کیفیت",
    "عالی",
    "فوق",
    "جذاب",
    "خوشگل",
    "خاص",
    "زیبا",
    "مناسب",
    "تومان",
    "تومن",
    "میل",
    "گرم",
    "شماره",
    "مدل",
    "جدید",
    "پرفروش",
    "مات",
    "براق",
    "مایع",
    "جامد",
    "زنانه",
    "مردانه",
    "پوست",
    "صورت",
    "بدن",
    "مو",
    "چشم",
    "لب",
    "مراقبت",
    "ارایشی",
    "آرایشی",
    "بهداشتی",
    "لوازم",
    "اکسپلور",
    "ریلز",
    "ترند",
    "پینترست",
    "لایک",
    "فالو",
    "کامنت",
    "استوری",
    "آنلاین",
    "انلاین",
    "شاپ",
    "ایران",
    "تهران",
    "دخترونه",
    "پسرونه",
    "میکاپ",
    "روتین",
    "اسکین",
    "کر",
    "جایزه",
    "قرعه",
    "کشی",
    "مسابقه",
    "کد",
    "اسنپ",
    "ترب",
    "پی",
    "سفیر",
    "روژا",
    "روژیا",
    "ارایش",
    "آرایش",
    "زیبایی",
    "فرفری",
    "مراقبتی",
    "بهداشت",
    "موهای",
    "تخفیفات",
    "حراج",
    "دخترانه",
    "خشک",
    "چرب",
    "نرم",
    "بلند",
    "کوتاه",
    "تقویت",
    "ترمیم",
    "ضد",
    "لک",
    "جوش",
    "ماسک",
    "بالم",
    "ارگان",
    "سیاجمعه",
    "جمعه",
    "دیزاین",
    "ولوم",
    "اکستنشن",
    "ابرسان",
    "داره",
    "دارد",
    "مجموعه",
    "مجموعه‌ای",
    "ای",
    "شما",
    "تضمینی",
    "ضداب",
    "ضدآب",
    "عروسکی",
    "پودر",
    "فرفریا",
    "safirstores",
    "blackfriday",
    "black",
    "friday",
    "reel",
    "reels",
    "explore",
    "makeup",
    "skincare",
    "beauty",
    "original",
    "collection",
    "spf",
    "pov",
    "shop",
}

_KNOWN_LOWER: set[str] = {
    *{fold(b).strip() for b in BRANDS},
    *{fold(k).strip() for k in BRAND_ALIASES},
    *{fold(v).strip() for v in BRAND_ALIASES.values()},
    *{fold(p).strip() for p in PRODUCT_TERMS},
    *{fold(c).strip() for c in COLOR_WORDS},
    *{fold(c).strip() for c in LATIN_TONES},
    *{fold(b).strip() for b in BENEFIT_TERMS},
}

_BRAND_SLOT_RE = re.compile(
    r"(?:برند(?:\s+معروف|\s+لوکس|\s+اصل)?|مارک)\s+"
    r"([A-Za-z\u0600-\u06ff][A-Za-z0-9\u0600-\u06ff\u200c\-']{1,24}"
    r"(?:[ \t]+[A-Za-z0-9\u0600-\u06ff\u200c\-']{2,18})?)"
)
_HOUSE_SLOT_RE = re.compile(r"\b([A-Za-z][A-Za-zÉÈÊÔ0-9'\-]{2,22})\s+یک\s+خانه\s+(?:عطر|مد|زیبایی)")
_LATIN_BRAND_AFTER_PRODUCT_RE = re.compile(
    r"(?:ضد\s*آفتاب|سرم|کرم|شامپو|رژ\s*لب|پرفیوم|ادکلن|برق\s*لب|تینت|ریمل|پنکیک)\s+"
    r"([A-Z][A-Za-z0-9'\-]{2,18}(?:[ \t]+[A-Z][A-Za-z0-9'\-]{2,16})?)"
)


@dataclass
class DiscoveredCandidate:
    """کاندید برند/واژه‌ی جدید خارج از واژگان فعلی."""

    kind: str  # brand | product_term
    term: str
    normalized: str
    support_count: int
    seller_count: int
    contexts: list[str] = field(default_factory=list)


@dataclass
class ActiveItem:
    """آیتم انتخاب‌شده توسط Active Learning برای بازبینی سریع (به‌جای برچسب‌زنی کل کرال)."""

    id: str
    caption: str
    uncertainty_score: float
    reasons: list[str]
    offline_pred: dict[str, Any]
    vlm_pred: dict[str, Any] | None = None
    seller: str | None = None


def _item_caption(item: dict[str, Any] | str) -> str:
    if isinstance(item, str):
        return item
    cap = item.get("caption")
    if isinstance(cap, dict):
        return str(cap.get("text") or "")
    return str(cap or item.get("caption_text") or "")


def _item_seller(item: dict[str, Any] | str, fallback: str) -> str:
    if isinstance(item, str):
        return fallback
    u = item.get("user")
    if isinstance(u, dict) and u.get("username"):
        return str(u["username"])
    return str(item.get("seller") or item.get("owner_username") or fallback)


def _item_slide_count(item: dict[str, Any]) -> int:
    if item.get("carousel_count"):
        return int(item["carousel_count"])
    cm = item.get("carousel_media") or item.get("image_paths") or []
    return len(cm) if isinstance(cm, list) and cm else 1


_KNOWN_SPACELESS: set[str] = {k.replace(" ", "") for k in _KNOWN_LOWER}
_KNOWN_SPACELESS |= {s.replace(" ", "") for s in _STOPWORDS_FA}


def _clean_candidate_phrase(raw: str) -> str | None:
    s = raw.replace("\\n", " ").replace("\\r", " ")
    s = re.sub(r"[\u200c_]+", " ", s).strip(" \t\n.,:;!؟«»\"'()[]{}")
    s = re.sub(r"\s+", " ", s)
    if len(s) < 3 or len(s) > 36:
        return None
    if re.search(r"\d{3,}", s):
        return None
    raw_parts = s.split()
    tokens = [fold(p).strip() for p in raw_parts]
    while tokens and (tokens[0] in _STOPWORDS_FA or tokens[0] in _KNOWN_LOWER):
        tokens.pop(0)
        raw_parts.pop(0)
    while tokens and (tokens[-1] in _STOPWORDS_FA or tokens[-1] in _KNOWN_LOWER):
        tokens.pop()
        raw_parts.pop()
    s = " ".join(raw_parts)
    if not s or len(s) < 3:
        return None
    if all(t in _STOPWORDS_FA or t in _KNOWN_LOWER for t in tokens):
        return None
    norm = fold(s).strip()
    if norm in _KNOWN_LOWER or norm in _STOPWORDS_FA or norm.replace(" ", "") in _KNOWN_SPACELESS:
        return None
    # اگر برند یا واژه‌ی فعلیِ شناخته شده دقیقاً همین است، رد کن
    if canonical_brand(s) != s or find_brand(s) is not None:
        return None
    return s


def discover_lexicon_candidates(
    items: Sequence[dict[str, Any] | str],
    *,
    min_support: int = 2,
    allow_explicit_slot_single: bool = True,
) -> list[DiscoveredCandidate]:
    """کشف خودکارِ برندهای جدید (OOV) از میان پست‌های خام بدون نیاز به آنالیزور دستی.

    - اسلات‌های صریح (`برند <X>`, `<X> یک خانه عطر`, `<PRODUCT> <LatinProper>`) با اطمینان بالا
      حتی در `support=1` هم ثبت می‌شوند (وقتی `allow_explicit_slot_single=True`).
    - هشتگ‌های تکرارشونده‌ی هم‌بسته با نام محصول در `>= min_support` پست به‌عنوان کاندیدِ
      کم‌پشتیبانی پیشنهاد می‌شوند.
    """
    hits_by_norm: dict[str, dict[str, Any]] = {}

    def _add(norm_key: str, surface: str, seller: str, ctx: str, *, explicit: bool) -> None:
        bucket = hits_by_norm.setdefault(
            norm_key,
            {
                "surfaces": defaultdict(int),
                "sellers": set(),
                "contexts": [],
                "explicit": False,
                "n": 0,
            },
        )
        bucket["surfaces"][surface] += 1
        bucket["sellers"].add(seller)
        bucket["n"] += 1
        if explicit:
            bucket["explicit"] = True
        if len(bucket["contexts"]) < 3:
            bucket["contexts"].append(ctx[:140])

    for idx, item in enumerate(items):
        cap = _item_caption(item)
        seller = _item_seller(item, f"post-{idx}")
        if not cap.strip():
            continue
        has_prod = bool(find_product_name(cap))

        for pat in (_BRAND_SLOT_RE, _HOUSE_SLOT_RE, _LATIN_BRAND_AFTER_PRODUCT_RE):
            for m in pat.finditer(cap):
                cand = _clean_candidate_phrase(m.group(1))
                if cand:
                    _add(fold(cand), cand, seller, m.group(0), explicit=True)

        if has_prod:
            for tag in re.findall(r"#([^\s#]+)", cap):
                cand = _clean_candidate_phrase(tag.replace("_", " "))
                if not cand:
                    continue
                # نام فروشگاهِ روی پست معمولاً برند نیست مگر نام دیگر تکرار شود
                if seller and fold(cand).replace(" ", "") in fold(seller):
                    continue
                _add(fold(cand), cand, seller, f"#{tag}", explicit=False)

    out: list[DiscoveredCandidate] = []
    for norm, b in hits_by_norm.items():
        if not (b["n"] >= min_support or (allow_explicit_slot_single and b["explicit"])):
            continue
        best_surface = max(b["surfaces"].items(), key=lambda kv: kv[1])[0]
        out.append(
            DiscoveredCandidate(
                kind="brand",
                term=best_surface,
                normalized=norm,
                support_count=b["n"],
                seller_count=len(b["sellers"]),
                contexts=b["contexts"],
            )
        )
    out.sort(key=lambda c: (-c.seller_count, -c.support_count, c.normalized))
    return out


def select_active_learning_queue(
    items: list[dict[str, Any]],
    *,
    vlm_preds: dict[str, dict[str, Any]] | None = None,
    max_items: int = 10,
) -> list[ActiveItem]:
    """نمونه‌برداری فعال (Active Learning) — انتخاب فقط ~۵–۱۰٪ موارد پرارزش برای بازبینی.

    معیارهای اولویت‌دهی:
      ۱. اختلاف بین آفلاین و VLM (دسته، قیمت > ۲٪، یا برند دیده‌شده در تصویر ولی غایب در متن)
      ۲. کشف کاندید برند/واژه‌ی ناشناخته (OOV) در کپشن
      ۳. ابهام یا اعتماد پایینِ استخراج بدون قیمت در پست فروشگاهی
      ۴. چندمحصوله‌ی پیچیده یا کاروسل چنداسلایده (>۲ اسلاید) بدون لیست کامل
    """
    vlm_map = vlm_preds or {}
    scored: list[ActiveItem] = []
    for idx, it in enumerate(items):
        sid = str(it.get("id") or it.get("code") or f"item-{idx}")
        cap = _item_caption(it)
        seller = _item_seller(it, "") or None
        off = ExtractionPipeline.extract_signals_fa(cap)
        multi = ExtractionPipeline.extract_multi_fa(cap)
        vlm = vlm_map.get(sid)
        reasons: list[str] = []
        u = 0.0

        # ۱. اختلاف بین مسیر آفلاین و VLM
        if vlm and not vlm.get("failed"):
            if vlm.get("category") != off.get("category"):
                u += 0.45
                reasons.append(f"disagree_cat:{off.get('category')}!={vlm.get('category')}")
            op, vp = off.get("price_toman"), vlm.get("price_toman")
            if op != vp and (op is None or vp is None or abs(op - vp) / max(op or 1, 1) > 0.02):
                u += 0.45
                reasons.append(f"disagree_price:{op}!={vp}")
            if vlm.get("brand") and not off.get("brand"):
                u += 0.35
                reasons.append(f"visual_or_oov_brand:{vlm.get('brand')}")

        # ۲. کشف کاندید برند ناشناخته در کپشن
        oov = discover_lexicon_candidates([cap], min_support=1, allow_explicit_slot_single=True)
        if oov:
            u += 0.35
            reasons.append(f"oov_candidate:{oov[0].term}")

        # ۳. محصول بی‌برند یا اعتماد پایین در پست دارای دسته‌ی فروش
        if off.get("category") and not off.get("brand"):
            u += 0.20
            reasons.append("missing_brand")
        if (
            off.get("category")
            and off.get("price_toman") is None
            and off.get("stock_state") == "unknown"
        ):
            u += 0.15
            reasons.append("ambiguous_price_stock")

        # ۴. کاروسل چنداسلایده یا ویدیو که هنوز استخراج چندمحصوله ندارد
        n_slides = _item_slide_count(it)
        if n_slides >= 3 and len(multi) <= 1 and off.get("category"):
            u += 0.30
            reasons.append(f"multislide_single_extract:{n_slides}")

        if u > 0:
            scored.append(
                ActiveItem(
                    id=sid,
                    caption=cap,
                    uncertainty_score=round(min(u, 1.0), 3),
                    reasons=reasons,
                    offline_pred={**off, "products": multi},
                    vlm_pred=vlm,
                    seller=seller,
                )
            )

    scored.sort(key=lambda a: (-a.uncertainty_score, a.id))
    return scored[:max_items]


def retrieve_few_shot_examples(
    caption: str,
    experiences: list[dict[str, Any]],
    *,
    k: int = 2,
) -> list[dict[str, Any]]:
    """بازیابی پویا (Dynamic k-NN Few-Shot) از تجربه‌های تأییدشده‌ی `split=dev` — بدون `test`."""
    pool = [e for e in experiences if e.get("split", "dev") != "test" and e.get("caption_text")]
    if not pool or k <= 0:
        return []
    q_toks = set(fold(caption).split())
    q_cat = ExtractionPipeline.extract_signals_fa(caption).get("category")
    ranked: list[tuple[float, dict[str, Any]]] = []
    for e in pool:
        e_toks = set(fold(str(e["caption_text"])).split())
        if not q_toks or not e_toks:
            continue
        jaccard = len(q_toks & e_toks) / max(len(q_toks | e_toks), 1)
        cat_bonus = 0.25 if (q_cat and e.get("category") == q_cat) else 0.0
        score_sim = jaccard + cat_bonus
        if score_sim > 0.05:
            ranked.append((score_sim, e))
    ranked.sort(key=lambda x: -x[0])
    return [e for _, e in ranked[:k]]


async def record_echo_experience(
    session: Any,
    *,
    account_id: str | None,
    product_id: int,
    caption_text: str,
    category: str | None,
    brand: str | None,
    product_name: str | None,
    price_toman: int,
) -> None:
    """ذخیره‌ی خودکار تجربه‌ی واقعیِ تأییدشده توسط فروشنده در دایرکت (`split=dev` — هرگز `test`)."""
    if not caption_text.strip():
        return
    from peyja.models import ExperienceSample

    session.add(
        ExperienceSample(
            source="seller_echo",
            split="dev",
            account_id=account_id,
            product_id=product_id,
            caption_text=caption_text,
            category=category,
            truth={
                "category": category,
                "brand": brand,
                "product_name": product_name,
                "price_toman": price_toman,
                "stock_state": "in_stock",
            },
            confidence=0.95,
        )
    )


@dataclass
class PromotionReport:
    """نتیجه‌ی گیتِ رگرسیون پیش از ارتقای کاندید خودکشف‌شده به واژگان اصلی (قانون ۵)."""

    term: str
    safe_to_promote: bool
    dev_hits: int
    adv_hits: int
    brand_collisions: list[str]
    issues: list[str]


def verify_candidate_promotion(
    term: str,
    dev_samples: list[dict[str, Any]],
    adversarial_samples: list[dict[str, Any]],
) -> PromotionReport:
    """آزمایش رگرسیون پیش از ارتقای واژه/برند OOV — صرفاً روی `split=dev` + `adversarial`.

    قانون ۵: هیچ نمونه‌ی `split=test` لمس نمی‌شود؛ اگر واژه کلید مرده بسازد یا
    روی کپشن‌های dev با برند موجود تعارض پیدا کند، ارتقا رد می‌شود.
    """
    from peyja.extract.catalog import matched_terms

    dev_pool = [s for s in dev_samples if s.get("split", "dev") != "test"]
    clean = _clean_candidate_phrase(term) or term.strip()
    issues: list[str] = []
    if not clean or len(clean) < 3:
        issues.append("واژه‌ی کاندید نامعتبر یا بیش از حد کوتاه است")

    dev_hits = 0
    brand_collisions: list[str] = []
    for s in dev_pool:
        cap = str(s.get("caption") or "")
        if matched_terms(cap, [clean]):
            dev_hits += 1
            existing_b = s.get("brand")
            if existing_b and fold(str(existing_b)) != fold(clean):
                brand_collisions.append(f"{s.get('id')}:{existing_b}")

    adv_hits = sum(
        1 for a in adversarial_samples if matched_terms(str(a.get("caption") or ""), [clean])
    )
    if dev_hits + adv_hits == 0:
        issues.append("کلید مرده (dead_key): در هیچ نمونه‌ی dev یا adversarial دیده نشد")
    if brand_collisions:
        issues.append(f"تعارض با برند تأییدشده در dev: {', '.join(brand_collisions[:5])}")

    return PromotionReport(
        term=clean,
        safe_to_promote=len(issues) == 0,
        dev_hits=dev_hits,
        adv_hits=adv_hits,
        brand_collisions=brand_collisions[:10],
        issues=issues,
    )


def render_active_learning_html(
    active_items: list[ActiveItem],
    *,
    image_lookup: dict[str, list[str]] | None = None,
) -> str:
    """تولید برگه‌ی بازبینیِ سریع و فشرده فقط برای ۵–۱۰٪ مواردِ مبهم (به‌جای برچسب‌زنی کل کرال)."""
    import html
    import json as _json

    from peyja.evals import _thumb_data_uri

    lookup = image_lookup or {}
    cards: list[str] = []
    for item in active_items:
        off = item.offline_pred or {}
        vlm = item.vlm_pred or {}
        pre = {
            "product_name": vlm.get("product_name") or off.get("product_name") or "",
            "brand": vlm.get("brand") or off.get("brand") or "",
            "category": vlm.get("category") or off.get("category") or "",
            "price_toman": (
                str(vlm["price_toman"])
                if vlm.get("price_toman") is not None
                else (str(off["price_toman"]) if off.get("price_toman") is not None else "")
            ),
            "stock_state": vlm.get("stock_state") or off.get("stock_state") or "unknown",
        }
        thumbs = [
            f'<img class="th" src="{uri}" alt="{html.escape(item.id)}">'
            for p in lookup.get(item.id, [])[:6]
            if (uri := _thumb_data_uri(p, max_px=130))
        ]
        reasons_html = " ".join(f'<span class="rsn">{html.escape(r)}</span>' for r in item.reasons)
        cards.append(
            f'<div class="card" data-id="{html.escape(item.id)}" data-cap="{html.escape(item.caption[:400])}">'
            f'<div class="hd"><b>{html.escape(item.id)}</b> '
            f'<span class="u">عدم‌قطعیت: {item.uncertainty_score:.0%}</span>'
            f'<span class="sl">{html.escape(item.seller or "")}</span></div>'
            f'<div class="rsns">{reasons_html}</div>'
            f'<div class="gal">{"".join(thumbs)}</div>'
            f'<div class="cap">{html.escape(item.caption)}</div>'
            f'<div class="frm">'
            f'<input data-f="product_name" value="{html.escape(pre["product_name"])}" placeholder="نام محصول">'
            f'<input data-f="brand" value="{html.escape(pre["brand"])}" placeholder="برند">'
            f'<input data-f="category" value="{html.escape(pre["category"])}" placeholder="دسته">'
            f'<input data-f="price_toman" value="{html.escape(pre["price_toman"])}" placeholder="قیمت تومان">'
            f'<input data-f="stock_state" value="{html.escape(pre["stock_state"])}" placeholder="موجودی">'
            f"</div></div>"
        )
    body = "\n".join(cards) or "<p>هیچ مورد مبهمی در این بچ یافت نشد ✅</p>"
    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8">
<title>صف بازبینی فعال پیجا (Active Learning)</title>
<style>
body{{font-family:Tahoma,sans-serif;background:#0f172a;color:#e2e8f0;margin:0;padding:1rem}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:.7rem;padding:.85rem;margin:.6rem 0}}
.hd{{display:flex;gap:.6rem;align-items:center;font-size:.88rem}}
.u{{background:#7c2d12;color:#fed7aa;padding:.1rem .45rem;border-radius:.35rem;font-size:.75rem}}
.sl{{color:#93c5fd;font-size:.78rem;direction:ltr}}
.rsns{{display:flex;flex-wrap:wrap;gap:.3rem;margin:.35rem 0}}
.rsn{{background:#334155;color:#fde68a;padding:.12rem .4rem;border-radius:.3rem;font-size:.72rem}}
.gal{{display:flex;gap:.35rem;overflow-x:auto;margin:.35rem 0}}
.th{{width:84px;height:84px;object-fit:cover;border-radius:.4rem;border:1px solid #475569}}
.cap{{white-space:pre-wrap;font-size:.8rem;color:#cbd5e1;max-height:6.5rem;overflow:auto;margin:.35rem 0}}
.frm{{display:flex;flex-wrap:wrap;gap:.35rem;margin-top:.4rem}}
input{{background:#0f172a;color:#f8fafc;border:1px solid #475569;border-radius:.35rem;padding:.3rem .45rem;font-size:.8rem}}
button{{background:#2563eb;color:#fff;border:0;border-radius:.45rem;padding:.5rem 1rem;cursor:pointer}}
textarea{{width:98%;height:8rem;background:#020617;color:#86efac;border-radius:.5rem;padding:.5rem;margin-top:.6rem}}
</style></head><body>
<h1>🎯 صف بازبینی هوشمند پیجا ({len(active_items)} مورد پرابهام)</h1>
<button onclick="exp()">خروجی Experience JSON</button>
{body}
<textarea id="out" readonly></textarea>
<script>
function exp(){{
 const res=[];
 document.querySelectorAll('.card').forEach(c=>{{
  const row={{id:c.dataset.id,split:'dev',source:'active_verified',caption_text:c.dataset.cap,truth:{{}}}};
  c.querySelectorAll('[data-f]').forEach(el=>{{
   row.truth[el.dataset.f]=el.dataset.f==='price_toman'&&el.value?parseInt(el.value,10):(el.value||null);
  }});
  res.push(row);
 }});
 document.getElementById('out').value={_json.dumps("", ensure_ascii=False)}+JSON.stringify(res,null,2);
}}
</script></body></html>"""
