"""مدل‌سازی کپشن و ادغام سیگنال فروشنده (echo)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from peyja.extract.price_parser import PriceParseResult, normalize, parse_price_fa

COLOR_WORDS = [
    "مشکی",
    "سفید",
    "سرمه‌ای",
    "قرمز",
    "آبی",
    "سبز",
    "زرد",
    "نارنجی",
    "صورتی",
    "بنفش",
    "قهوه‌ای",
    "کرم",
    "طوسی",
    "خاکستری",
    "نقره‌ای",
    "طلایی",
    "زیتونی",
    "یاسی",
    "فیروزه‌ای",
    "مشکی مات",
    "شتری",
    "عنابی",
    "سبز یشمی",
    "آبی نفتی",
    "نود",
]
SIZE_PATTERN = re.compile(r"(?:سایز|سایزها|حجم|وزن|س)\s*[:\-]?\s*(\d{1,3}(?:\s*[-–،,]\s*\d{1,3})*)")
VOLUME_SUFFIX_PATTERN = re.compile(r"(?<![\d/.,])(\d{1,4})\s*(?:میل|ml|mil)\b")

# ── شماره‌ی شید (shade): «شماره ۱۲» نه رنگ است نه سایز — فیلدِ مستقل ──────────
SHADE_PATTERN = re.compile(
    r"(?:شماره(?:\s*(?:های|ها|ی))?|شید(?:\s*(?:های|ها|ی))?)\s*[:\-]?\s*(\d{2,3}(?:\s*[-–،,]\s*\d{2,3})*)(?![\d/])"
)
MAKEUP_ANCHORS = (
    "رژلب",
    "رژ لب",
    "لیپ",
    "گلاس",
    "سایه",
    "کیکو",
    "کانسیلر",
    "فوندیشن",
    "ریمل",
    "مداد",
    "لاک",
    "پنکیک",
    "پرایمر",
    "هایلایتر",
    "بالم",
    "میکاپ",
    "bb",
    "cc",
    "شیگلم",
    "اسنس",
    "گلدن رز",
    "کاتینکا",
    "رژ مل",
)
SHADE_BLOCK_SUFFIX = re.compile(
    r"(?:میل|ml|mil|ساعته|ساعت|روزه|گرم|گرمی|میلی|رنگ|تایی|عددی|عدد|بسته|جین|تومان|تومن|تومانی|تومنی|درصد|%|٪|ماه|ماهه|هفته|سال|ساله)(?![\w\u0600-\u06ff])"
)
SHADE_BLOCK_PREFIX = re.compile(
    r"(?:حجم|وزن|ساعت|spf|حداقل\s*خرید|خرید|بسته|جین|تعداد|تخفیف|دارای|شامل|موجود\s*در|طیف|"
    r"قیمت(?:\s*(?:محصول|فروش|تخفیفی|نهایی|قطعی|عمده|تک|تکی|همکار|جین|بسته|مصرف\s*کننده|با\s*تخفیف))?)\s*[:=]?\s*$",
    re.IGNORECASE,
)
LATIN_TONES = [
    "berry",
    "burgundy",
    "nude",
    "rose",
    "peach",
    "coral",
    "mauve",
    "plum",
    "mocha",
    "wine",
]
_COLOR_BOUND_LETTER = r"[a-zA-Z\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u06c0-\u06d3]"
_FA_COLOR_RE = re.compile(
    rf"(?<!{_COLOR_BOUND_LETTER})("
    + "|".join(re.escape(c) for c in sorted(COLOR_WORDS, key=len, reverse=True))
    + rf")(?:های|ها|ش)?(?!{_COLOR_BOUND_LETTER})"
)
_LATIN_TONE_RE = re.compile(
    r"(?<![a-zA-Z])(" + "|".join(re.escape(c) for c in LATIN_TONES) + r")(?![a-zA-Z])",
    re.IGNORECASE,
)
_CREAM_PRODUCT_BEFORE_RE = re.compile(r"(?:بی\s*بی|سی\s*سی|bb|cc)\s*$", re.IGNORECASE)
_CREAM_PRODUCT_AFTER_RE = re.compile(
    r"^\s*(?:پودر|مو|دست|صورت|دور\s*چشم|ابرسان|آبرسان|مرطوب|ضد|ترمیم|پاک|شب|روز|لایه|نرم|گیاهی)"
)
_PROPER_NOUN_AROUND_RE = re.compile(r"(?:^[A-Z][a-z]+\s+$|^\s+[A-Z][a-z]+)")
COLOR_PATTERN = _FA_COLOR_RE
MATERIAL_WORDS = [
    "چرم",
    "جیر",
    "نبوک",
    "پارچه‌ای",
    "کتان",
    "فلزی",
    "استیل",
    "پلاستیکی",
    "ضدآب",
]


@dataclass
class CaptionSignals:
    prices: PriceParseResult
    colors: list[str]
    sizes: list[str]
    materials: list[str]
    hashtags: list[str]
    shades: list[str] = field(default_factory=list)  # شماره‌ی شید — نه رنگ، نه سایز


def _extract_shades(t: str) -> list[str]:
    """شماره‌ی شید: «شماره ۱۲» صریح یا عددِ ۲رقمیِ چسبیده به محصول آرایشی.

    نگهبان‌ها: «۲۴ ساعت»، «۱۲ رنگ»، «۹۰ میل» شید نیستند؛ و بدون لنگرِ آرایشی
    هیچ عددِ برهنه‌ای شید تلقی نمی‌شود (ضدِ‌توهم).
    """
    tn = normalize(t)
    shades: list[str] = []

    def _add(v: str) -> None:
        for part in re.split(r"[-–،,]", v):
            p = part.strip()
            if p and p not in shades:
                shades.append(p)

    for m in SHADE_PATTERN.finditer(tn):
        _add(normalize(m.group(1)))
    tn_no_handles = re.sub(r"[@#][A-Za-z0-9_.\u0600-\u06ff]+", " ", tn)
    has_anchor = any(a in tn_no_handles.lower() for a in MAKEUP_ANCHORS)
    if has_anchor:
        for m in re.finditer(r"(?:ماتیکی|مات|شاین)\s+(\d{2,3})(?![\d/.,%])", tn_no_handles):
            before_m = tn_no_handles[max(0, m.start() - 16) : m.start()]
            if not re.search(r"قیمت\s*[:=]?\s*$", before_m):
                _add(m.group(1))
        for m in re.finditer(r"(?<![\d/.,])(\d{2})(?![\d/.,%])", tn_no_handles):
            raw = m.group(1)
            if any(raw in s for s in shades):
                continue
            after = tn_no_handles[m.end() : m.end() + 10].lstrip()
            before = tn_no_handles[max(0, m.start() - 24) : m.start()]
            if SHADE_BLOCK_SUFFIX.match(after) or SHADE_BLOCK_PREFIX.search(before):
                continue
            _add(raw)
    return shades


def _extract_colors(text: str) -> list[str]:
    """استخراج رنگ با مرزِ واژه — ضد تله‌های «مشتریان»→شتری، «کرم مو»→کرم، «فلفل صورتی»→صورتی و «Midnight Rose»→rose.

    در هشتگ‌های چسبیده (`#اسنسصورتی`) پس از جداسازی برندِ شناخته‌شده، رنگِ انتهایی حفظ می‌شود.
    """
    from peyja.extract.catalog import BRANDS, PRODUCT_TERMS

    found: set[str] = set()
    clean_text = text.replace("_", " ")
    for m in _FA_COLOR_RE.finditer(clean_text):
        word = m.group(1)
        before = clean_text[max(0, m.start() - 16) : m.start()]
        if word == "کرم":
            after = clean_text[m.end() : min(len(clean_text), m.end() + 18)]
            if _CREAM_PRODUCT_BEFORE_RE.search(before) or _CREAM_PRODUCT_AFTER_RE.match(after):
                continue
        if word == "صورتی" and re.search(r"(?:فلفل|گریپ\s*فروت|پیاز|نمک)\s+$", before):
            continue
        found.add(word.lower())

    # هشتگ‌های چسبیده‌ی فروشگاهی مثل #اسنسصورتی (فقط وقتی پیشوندِ برند/محصول داشته باشند)
    prefixes = sorted({*BRANDS, *PRODUCT_TERMS}, key=len, reverse=True)
    for tag in re.findall(r"#([^\s#]+)", text):
        t_clean = tag.replace("_", " ")
        for pref in prefixes:
            if pref in t_clean and len(pref) >= 3:
                rest = t_clean.replace(pref, " ")
                for m in _FA_COLOR_RE.finditer(rest):
                    if m.group(1) != "کرم":
                        found.add(m.group(1).lower())
                break

    for m in _LATIN_TONE_RE.finditer(text):
        raw = m.group(1)
        before = text[max(0, m.start() - 16) : m.start()]
        after = text[m.end() : min(len(text), m.end() + 16)]
        # اگر در نامِ سری یا اسم خاص لاتینِ با حرف بزرگ آمده (مثل Midnight Rose / Rose Done)، رنگ نیست
        if raw[0].isupper() and (
            re.search(r"[A-Z][a-z]{2,}\s+$", before) or re.match(r"^\s+[A-Z][a-z]{2,}", after)
        ):
            continue
        found.add(raw.lower())
    return sorted(found)


def analyze_caption(text: str | None) -> CaptionSignals:
    t = text or ""
    size_m = SIZE_PATTERN.search(t)
    sizes: list[str] = []
    if size_m:
        norm = normalize(size_m.group(1))
        sizes = [s.strip() for s in re.split(r"[-–،,]", norm) if s.strip()]
    # حجم با پسوند واحد: «۹۰ میل» «250mil» «۵۰ ml»
    for vm in VOLUME_SUFFIX_PATTERN.finditer(normalize(t)):
        v = vm.group(1)
        if v not in sizes:
            sizes.append(v)
    return CaptionSignals(
        prices=parse_price_fa(t),
        colors=_extract_colors(t),
        sizes=sizes,
        materials=[m for m in MATERIAL_WORDS if m in t],
        hashtags=re.findall(r"#(\w+)", t),
        shades=_extract_shades(t),
    )


def merge_seller_echo(
    current_price: int | None, echoed_price: int | None, echoed_text: str | None
) -> tuple[int | None, str, float]:
    """ادغام قیمت فعلی با قیمت تأییدشده‌ی فروشنده در چت.

    «قیمتی که فروشنده در چت می‌گوید، قیمت نهایی است» — confidence=1.0.
    خروجی: (قیمت نهایی, منبع, اعتماد)
    """
    if echoed_price is not None:
        return echoed_price, "seller_echo", 1.0
    if current_price is not None:
        return current_price, "caption", 0.85
    return None, "none", 0.0
