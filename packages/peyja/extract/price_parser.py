"""پارسر قیمت فارسی — «خطرناک‌ترین دام‌های متن فروشندگان ایرانی».

قواعد (تست‌شده روی نمونه‌های واقعی بازار):
  1. «۴/۸۰» / «4/80»  ⇒ 4.8 میلیون تومان = 4,800,000   (فرم «میلیون/هزار»)
  2. «۴/۸۰۰»        ⇒ 4,800,000 تومان                  (سه رقم بعد از ممیز)
  3. «۴۸۰» + تومن/ت   ⇒ 480,000 تومان                   (عدد ۳رقمی بی‌واحد = هزارتایی)
  4. «۴ میلیون و ۸۰۰» ⇒ 4,800,000                        (تفکیک «میلیون و هزار»)
  5. قیمت خط‌خورده (۹۰۰→۸۵۰) ⇒ old vs sale price
  6. «توافقی»/«تماس بگیرید» ⇒ price_on_request (نه null کور!)
  7. اعداد فارسی/عربی/لاتین همه نرمال می‌شوند (۴ ۴ 4)
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# ---------- نرمال‌سازی ارقام ----------
_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_PERSIAN_LATIN_LETTER = r"[A-Za-z\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u06c0-\u06d3]"
_UNIT_WORDS = rf"(?:(?:تومانی|تومنی)|(?:تومان|تومن|توم)ه?(?!{_PERSIAN_LATIN_LETTER})|ریال(?!{_PERSIAN_LATIN_LETTER})|ت(?!{_PERSIAN_LATIN_LETTER})|tmn|toman|IRT|IRR|(?<![A-Za-z])t(?![A-Za-z0-9\-]))"

_SPOKEN_ONES: dict[str, int] = {
    "یک": 1,
    "یه": 1,
    "دو": 2,
    "سه": 3,
    "چهار": 4,
    "چار": 4,
    "پنج": 5,
    "شش": 6,
    "شیش": 6,
    "هفت": 7,
    "هشت": 8,
    "نه": 9,
}
_SPOKEN_HUNDREDS: dict[str, int] = {
    "صد": 100,
    "یکصد": 100,
    "دویست": 200,
    "سیصد": 300,
    "چهارصد": 400,
    "چارصد": 400,
    "پانصد": 500,
    "پونصد": 500,
    "ششصد": 600,
    "شیشصد": 600,
    "هفتصد": 700,
    "هفصد": 700,
    "هشتصد": 800,
    "نهصد": 900,
}
_SPOKEN_TEENS: dict[str, int] = {
    "ده": 10,
    "یازده": 11,
    "یازه": 11,
    "دوازده": 12,
    "سیزده": 13,
    "چهارده": 14,
    "چارده": 14,
    "پانزده": 15,
    "پونزده": 15,
    "شانزده": 16,
    "شونزده": 16,
    "هفده": 17,
    "هیفده": 17,
    "هجده": 18,
    "هیجده": 18,
    "نوزده": 19,
}
_SPOKEN_TENS_ADD: dict[str, int] = {
    "ده": 10,
    "بیست": 20,
    "سی": 30,
    "چهل": 40,
    "پنجاه": 50,
    "شصت": 60,
    "هفتاد": 70,
    "هشتاد": 80,
    "نود": 90,
}


def _normalize_spoken_connectors(text: str) -> str:
    """جداسازی «و» چسبیده گفتاری در اعداد فارسی مثل «پونصدو بیست» ← «پونصد و بیست»."""
    num_heads = "|".join(
        sorted(
            [*_SPOKEN_HUNDREDS, *_SPOKEN_TENS_ADD, "میلیون"],
            key=len,
            reverse=True,
        )
    )
    num_tails = "|".join(
        sorted(
            [*_SPOKEN_HUNDREDS, *_SPOKEN_TENS_ADD, *_SPOKEN_TEENS, *_SPOKEN_ONES, "نیم"],
            key=len,
            reverse=True,
        )
    )
    return re.sub(
        rf"(?<![\w\u0600-\u06ff])({num_heads})و\s*({num_tails})(?![\w\u0600-\u06ff])",
        r"\1 و \2",
        text,
    )


def _parse_spoken_fa_under_1000(phrase: str) -> int | None:
    """تبدیل عدد گفتاری ۱ تا ۹۹۹ به عدد صحیح (مثل «چهارصد و پنجاه و پنج» ← 455)."""
    tokens = [tok for tok in re.split(r"\s+", phrase.strip()) if tok and tok != "و"]
    if not tokens:
        return None
    total = 0
    seen_part = False
    for tok in tokens:
        if tok in _SPOKEN_HUNDREDS:
            total += _SPOKEN_HUNDREDS[tok]
            seen_part = True
        elif tok in _SPOKEN_TEENS:
            total += _SPOKEN_TEENS[tok]
            seen_part = True
        elif tok in _SPOKEN_TENS_ADD:
            total += _SPOKEN_TENS_ADD[tok]
            seen_part = True
        elif tok in _SPOKEN_ONES:
            total += _SPOKEN_ONES[tok]
            seen_part = True
        else:
            return None
    return total if (seen_part and 1 <= total <= 999) else None


_SPEC_UNIT_AFTER_RE = re.compile(
    r"^\s*(?:mil|ml|gr|g|cc|kg|گرم|میل|میلی|لیتر|تایی|عددی|درصد|%|ساعته|ساعت|روزه)\b",
    re.IGNORECASE,
)
_CONTACT_OR_CODE_BEFORE_RE = re.compile(
    r"(?:واتس\s*اپ|واتساپ|تماس|تلفن|موبایل|همراه|پشتیبانی|شماره\s*تماس|کد\s*تخفیف|کد\s*سفارش|کد\s*محصول|کد)(?:\s*[:=])?\s*$",
    re.IGNORECASE,
)
_GIVEAWAY_BEFORE_RE = re.compile(
    r"(?:جایزه|قرعه\s*کشی|گیفت\s*کارت|کارت\s*هدیه|بن\s*(?:تخفیف|خرید))[^0-9]{0,36}$",
    re.IGNORECASE,
)
_BASKET_THRESHOLD_BEFORE_RE = re.compile(
    r"(?:با\s*خرید|حداقل\s*خرید|خرید\s*(?:بالای|بیش\s*از))\s*$",
    re.IGNORECASE,
)
_PROMO_DISCOUNT_AFTER_RE = re.compile(
    r"^\s*(?:تومان|تومن|میلیون|هزار|ت)?\s*(?:تخفیف(?:\s*(?:بگیر|ویژه|اسنپ|ترب))?|هدیه|بن|اعتبار|جایزه|کارت)",
    re.IGNORECASE,
)
_NON_PRICE_PREFIX_RE = re.compile(
    r"(?:حجم|وزن|سایز|شماره(?:\s*(?:های|ها|ی))?|شید(?:\s*(?:های|ها|ی))?|تعداد|ساعت|spf|مدل|رنگ(?:\s*(?:های|ها|ی))?|سال|قسط|هر\s*قسط|حدود|ماتیکی)\s*[:\-]?\s*$",
    re.IGNORECASE,
)
_SHADE_LIST_BEFORE_RE = re.compile(
    r"(?:شماره\s*(?:های|ها|ی)?|شید\s*(?:های|ها|ی)?|رنگ\s*(?:های|ها|ی)?)\s*[:\-]?\s*(?:\d{1,3}\s*[-–،,/]\s*)+$",
    re.IGNORECASE,
)


def _is_non_price_span(
    t: str, start: int, end: int, raw: str, *, has_unit: bool, num_val: int | None = None
) -> bool:
    """تشخیص اعداد غیرقیمتی: تلفن/واتساپ، کد تخفیف، سال، حجم/وزن (۴.۱ گرم / ۱۰۰ میل)، قسط، جایزه، شماره رنگ، حداقل خرید."""
    before_1 = t[start - 1] if start > 0 else " "
    before_48 = t[max(0, start - 48) : start]
    before_32 = t[max(0, start - 32) : start]
    after = t[end : min(len(t), end + 32)]

    # شماره‌های تماس و واتساپ (+971..., 09..., 021...)
    if before_1 == "+" or (raw.startswith(("09", "021")) and len(raw) >= 8):
        return True
    digits_only = re.sub(r"\D", "", raw)
    if not has_unit and len(digits_only) >= 10 and not digits_only.endswith("000"):
        return True
    if _CONTACT_OR_CODE_BEFORE_RE.search(before_32) and not has_unit:
        return True

    # حداقل سبد خرید و مبلغ بن/تخفیف تبلیغاتی («با خرید ۱.۲۰۰.۰۰۰ تومان ۳۰۰.۰۰۰ تومان تخفیف بگیر»)
    if _BASKET_THRESHOLD_BEFORE_RE.search(before_32):
        return True
    if _PROMO_DISCOUNT_AFTER_RE.match(after) and not re.search(r"قیمت\s*(?:[:=])?\s*$", before_32):
        return True

    # جایزه / گیفت‌کارت / قرعه‌کشی («جایزه: گیفت کارت ۱ میلیون تومانی»)
    if _GIVEAWAY_BEFORE_RE.search(before_48) and not re.search(r"قیمت\s*(?:[:=])?\s*$", before_32):
        return True

    # قسط («۴ قسط ۴۲۰ تومنی») یا صفتِ مبلغ در جایزه/خرید («گیفت کارت ۱ میلیون تومانی»)
    if re.search(r"قسط[^0-9]{0,12}$", before_32):
        return True
    if (
        re.match(r"^\s*(?:تومنی|تومانی)(?![A-Za-z\u0600-\u06ff])", after)
        and not re.search(
            r"(?:قیمتش?|دونه\s*ای|هر\s*(?:عدد|دونه)|فقط|باشه|میشه|شد)\s*[:=]?\s*$",
            before_32,
        )
        and re.search(r"(?:قسط|ماهانه|گیفت|هدیه|جایزه|بن|خرید\s*بالای|کارت)", before_48)
    ):
        return True

    # واحدِ مشخصه‌ی غیرقیمتی بعد از عدد («۴.۱ گرم»، «۱۰۰ میل»، «۲۴ ساعته»)
    if not has_unit and _SPEC_UNIT_AFTER_RE.match(after):
        return True

    # پیشوند مشخصه‌ی محصول («حجم ۴.۱»، «مدل ۱۴۷»، «شماره های ۳۱۰-۳۰۱-۳۱۶»، «ماتیکی ۲۱۵»)
    before_24 = t[max(0, start - 24) : start]
    if (
        _NON_PRICE_PREFIX_RE.search(before_24) or _SHADE_LIST_BEFORE_RE.search(before_48)
    ) and not has_unit:
        return True

    # سال‌های رایج میلادی/شمسی بدون واحد قیمتی («سال 2025»، «2026»)
    if (
        not has_unit
        and num_val is not None
        and (1390 <= num_val <= 1415 or 2020 <= num_val <= 2035)
    ):
        return True

    # شماره‌های مدل داخل پرانتز یا بین نام محصول و برند («کرم ۳۴۵ دکتر التیا»، «دفاعی ۱۴۷ دکتر التیا»)
    before_18 = t[max(0, start - 18) : start]
    if not has_unit and (
        (
            re.search(r"\([^)]*$", before_32)
            and re.search(r"^[^)]*\)", after)
            and not re.search(r"قیمت|تخفیف|تومان|تومن", before_32)
        )
        or (
            num_val is not None
            and num_val < 1000
            and re.search(r"(?:کرم|سرم|مدل|دفاعی|ترمیم|شماره)\s*$", before_18)
            and re.match(r"^\s+(?:دکتر|و\b|[A-Za-z])", after)
        )
    ):
        return True

    # کد مدل لاتین مثل «147 Barrier Cream» یا «212 Rose Creme»
    if not has_unit and re.match(r"^\s+[A-Za-z]{2,}", after):
        m_w = re.match(r"^\s+([A-Za-z]+)", after)
        if m_w and m_w.group(1).lower() not in {"tmn", "toman", "irt", "irr"}:
            return True

    return False


PRICE_ON_REQUEST_PATTERNS = [
    re.compile(p)
    for p in (
        r"توافقی",
        r"تماس\s*بگیرید",
        r"تماس\s*بگیر",
        r"پیوی|دایرکت|دایرکت\s*بدید|دایرکت\s*بزنید|پیام\s*بدید",
        r"قیمت\s*در\s*دایرکت",
        r"(?:کلمه|واژه).{0,24}کامنت\s*کن",
        r"(?:قیمت|استعلام|اطلاع).{0,32}کامنت\s*کن(?:ید)?",
        r"خاصیت\s*نداره",
    )
]


@dataclass
class PriceCandidate:
    value_toman: int | None
    raw_text: str
    kind: str  # "current" | "old" | "on_request"
    confidence: float
    notes: list[str] = field(default_factory=list)


@dataclass
class PriceParseResult:
    candidates: list[PriceCandidate]

    @property
    def current(self) -> PriceCandidate | None:
        return next((c for c in self.candidates if c.kind == "current"), None)

    @property
    def old(self) -> PriceCandidate | None:
        return next((c for c in self.candidates if c.kind == "old"), None)

    @property
    def on_request(self) -> bool:
        return any(c.kind == "on_request" for c in self.candidates)


def normalize(text: str) -> str:
    """یکدست‌سازی: NFKC + ارقام فارسی/عربی → لاتین، حذف کاراکترهای مزاحم.

    NFKC شکل‌های ارائه‌ی عربی/یونیکدِ عریض و ارقام تمام‌عرض را هم می‌شکند.
    """
    t = unicodedata.normalize("NFKC", text)
    t = t.translate(_FA_DIGITS)
    t = t.replace("\u200c", " ").replace("\u200f", "").replace("\u200e", "")
    t = re.sub(r"[،٬]", "", t)  # جداکننده‌ی هزارگان فارسی
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)  # جداکننده‌ی هزارگانِ لاتین: «380,000» ← «380000»
    # جداکننده‌ی هزارگان نقطه‌ای چندبخشی («۱.۰۹۲.۰۰۰» ← «1092000») و ۳رقمی+«.000» («300.000» ← «300000»)
    t = re.sub(r"\b\d{1,3}(?:\.\d{3}){2,}\b", lambda m: m.group(0).replace(".", ""), t)
    t = re.sub(r"(?<!\d)(\d{3})\.(000)(?!\d)", r"\1\2", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _to_int(s: str) -> int:
    return int(s.replace(",", "").replace(" ", ""))


def _quick_value(s: str) -> int | None:
    """مقدار تومانی یک زیررشته‌ی عددی — با همان قواعد واحد (۹۰۰ ← ۹۰۰هزار)."""
    sub = parse_price_fa(normalize(s))
    return sub.current.value_toman if sub.current else None


def _overlaps(m: re.Match, spans: list[tuple[int, int]]) -> bool:
    return any(m.start() < e and s < m.end() for s, e in spans)


def _million_pattern() -> re.Pattern:
    """«۴/۸۰» «4/800» «۴.۸ میلیون» «۴ میلیون و ۸۰۰» — فرم‌های میلیونی.

    قاعده‌ی کسر: «X/YY» = X.YY میلیون (کسر ۲رقمی = صدم میلیون)؛ «X/YYY» = X میلیون و YYY هزار.
    نکته: «میل» در بازار آرایشی‌بهداشتی واحد حجم (میلی‌لیتر) است، نه میلیون!
    """
    return re.compile(
        r"(?<![\d/.,])(?P<int>\d{1,3})\s*(?:/|\.)\s*(?P<frac>\d{1,3})"
        r"(?:\s*(?P<unit>میلیون|mln))?"
        r"(?:\s*(?:و|&)\s*(?P<extra_thousand>\d{1,3})\s*(?:هزار|هـ))?"
    )


def _plain_with_unit_pattern() -> re.Pattern:
    """«۴۸۰ هزار تومان» «۲٬۵۰۰٬۰۰۰ تومان» «۴ میلیون تومان».

    نگهبان‌های (?<!...) و (?!...) مانع مسابقه‌ی اشتباه داخل اعشار («۴.۸» ← «۸») می‌شوند.
    """
    return re.compile(
        r"(?<![\d/.,])(?P<num>\d[\d,\s]{0,12}\d|\d)(?![\d/.,])\s*(?P<unit>میلیون|میلیارد|هزار|هـ)?\s*"
        + _UNIT_WORDS
    )


def _bare_pattern() -> re.Pattern:
    """«۴۸۰» بدون واحد — در بازار ایران = هزار تومان (فوق‌العاده مهم).

    نگهبانِ پسوند واحد («250mil»، «100 میل»، «4.1 گرم») مانعِ خواندنِ حجم/وزن به‌جای قیمت می‌شود.
    """
    return re.compile(
        r"(?<![\d/.,])(?P<num>\d{3,12})(?![\d/.,%]|\s*(?:mil|ml|gr|g|cc|kg|گرم|میل|میلی|لیتر|تایی|عددی|درصد|ساعته|ساعت|روزه)\b)"
    )


def parse_price_fa(text: str) -> PriceParseResult:
    """متن کپشن/کامنت → کاندیداهای قیمت (تومان)."""
    if not text:
        return PriceParseResult([])

    t = _normalize_spoken_connectors(normalize(text))
    candidates: list[PriceCandidate] = []
    consumed_spans: list[tuple[int, int]] = []

    # بافتِ «قیمت قبل/قدیم/اصلی» — عددِ بعدی = قیمتِ قدیم (نه قیمتِ فعلی)
    old_ctx_end: int | None = None
    m_old_ctx = re.search(r"(?:قیمت|نرخ)\s*(?:قبلی|قبل|قدیمی|قدیم|اصلی)", t)
    if m_old_ctx:
        old_ctx_end = m_old_ctx.end()

    # قیمت توافقی؟
    for pat in PRICE_ON_REQUEST_PATTERNS:
        m_por = pat.search(t)
        if m_por:
            candidates.append(PriceCandidate(None, m_por.group(0), "on_request", 0.9))
            break

    # --- قیمت خط‌خورده (فرم صریح): «تخفیف از ۹۰۰ به ۸۵۰» یا «۲/۵۳۰ ← ۱/۸۹۸» — اولی قدیم، دومی جدید ---
    discount_spans: list[tuple[int, int]] = []
    m_pair = re.search(
        r"(?:تخفیف|حراج|sale|off)[^0-9۰-۹]{0,8}(?:از)?\s*"
        r"(?P<old>\d[\d,/.\s]{0,12}\d|\d)\s*(?:به|تا|←|->)\s*(?P<new>\d[\d,/.\s]{0,12}\d|\d)",
        t,
    ) or re.search(
        r"(?P<old>\d[\d,/.]{0,12}\d)\s*(?:←|⬅️?|->)\s*(?P<new>\d[\d,/.]{0,12}\d)",
        t,
    )
    explicit_discount = False
    if m_pair:
        old_v = _quick_value(m_pair.group("old"))
        new_v = _quick_value(m_pair.group("new"))
        if old_v and new_v:
            candidates.append(
                PriceCandidate(
                    old_v,
                    m_pair.group("old"),
                    "old",
                    0.92,
                    ["قیمت قبل از تخفیف (فرم صریح «از X به Y»)"],
                )
            )
            candidates.append(
                PriceCandidate(
                    new_v,
                    m_pair.group("new"),
                    "current",
                    0.95,
                    ["قیمت تخفیف‌خورده (فرم صریح)"],
                )
            )
            discount_spans += [
                (m_pair.start("old"), m_pair.end("old")),
                (m_pair.start("new"), m_pair.end("new")),
            ]
            explicit_discount = True
    else:
        m_single = re.search(
            r"(?:تخفیف|حراج|sale|off)[^0-9۰-۹]{0,8}از\s*(?P<old>\d[\d,/.\s]{0,12}\d|\d)",
            t,
        )
        if m_single:
            old_v = _quick_value(m_single.group("old"))
            if old_v:
                candidates.append(
                    PriceCandidate(
                        old_v,
                        m_single.group("old"),
                        "old",
                        0.85,
                        ["قیمت قبل از تخفیف («تخفیف از X»)"],
                    )
                )
                discount_spans.append((m_single.start("old"), m_single.end("old")))
                explicit_discount = True

    # الگو ۴ و فرم گفتاری میلیونی (پیش از الگوی ساده تا «۴ میلیون و پانصد تومن» به ۵۰۰ هزار خراب نشود)
    ones_pat = "|".join(_SPOKEN_ONES)
    hun_pat = "|".join(_SPOKEN_HUNDREDS)
    tens_pat = "|".join(_SPOKEN_TENS_ADD)
    teen_pat = "|".join(_SPOKEN_TEENS)
    spoken_num_part = rf"(?:(?:{hun_pat})(?:\s*و\s*(?:{teen_pat}|(?:{tens_pat})(?:\s*و\s*(?:{ones_pat}))?|{ones_pat}))?|{teen_pat}|(?:{tens_pat})(?:\s*و\s*(?:{ones_pat}))?|{ones_pat})"
    spoken_whole_million = (
        rf"(?:\d{{1,3}}|{teen_pat}|(?:{tens_pat})(?:\s*و\s*(?:{ones_pat}))?|{ones_pat})"
    )

    for m in re.finditer(
        rf"(?<![\w\u0600-\u06ff\d/.,])(?P<int>{spoken_whole_million})\s*میلیون"
        rf"(?:\s*(?:و|&)\s*(?P<part>نیم|\d{{1,3}}|{spoken_num_part})(?:\s*(?:هزار|هـ))?)?"
        rf"(?:\s*(?:تومان|تومن|تومنه|تومنی|تومانی|ت))?(?![\w\u0600-\u06ff])",
        t,
    ):
        if _overlaps(m, discount_spans):
            continue
        if _is_non_price_span(t, m.start(), m.end(), m.group(0), has_unit=True):
            continue
        w_raw = m.group("int")
        whole_v = int(w_raw) if w_raw.isdigit() else _parse_spoken_fa_under_1000(w_raw)
        if not whole_v:
            continue
        part_raw = m.group("part")
        part_v = 0
        if part_raw:
            if part_raw == "نیم":
                part_v = 500_000
            elif part_raw.isdigit():
                pv = _to_int(part_raw)
                part_v = pv * (
                    100_000 if len(part_raw) == 1 else (10_000 if len(part_raw) == 2 else 1_000)
                )
            else:
                pv_spoken = _parse_spoken_fa_under_1000(part_raw)
                if pv_spoken:
                    part_v = pv_spoken * (100_000 if pv_spoken < 10 else 1_000)
        val = whole_v * 1_000_000 + part_v
        candidates.append(
            PriceCandidate(val, m.group(0), "current", 0.95, ["فرم «میلیون و هزار/گفتاری»"])
        )
        consumed_spans.append((m.start(), m.end()))

    # الگوی ممیزی: «۴/۸۰» «۴/۸۰۰» «۴.۸ میلیون»
    for m in _million_pattern().finditer(t):
        if _overlaps(m, discount_spans) or _overlaps(m, consumed_spans):
            continue
        frac_raw = m.group("frac")
        int_part = _to_int(m.group("int"))
        unit = m.group("unit")
        extra = m.group("extra_thousand")

        if _is_non_price_span(t, m.start(), m.end(), m.group(0), has_unit=bool(unit)):
            continue

        if unit or "/" in m.group(0) or "." in m.group(0):
            # کسر، کسرِ میلیون است: ۲ رقم = صدم (۴/۸۰ = ۴.۸M)؛ ۱ رقم = دهم (۴/۸ = ۴.۸M)؛ ۳ رقم = هزارتایی (۴/۸۰۰ = ۴٬۸۰۰٬۰۰۰)
            frac_mult = 10 ** (6 - len(frac_raw))
            val = int_part * 1_000_000 + _to_int(frac_raw) * frac_mult
            note = f"فرم «میلیون/کسر {len(frac_raw)}رقمی»"
            if extra:
                val += _to_int(extra) * 1_000
                note += " + هزار اضافه"
            if not unit and val < 1_000_000:
                # ممیز بدون واحد و مقدار کوچک — احتمالاً اشتباه تایپی؛ اعتماد کم
                candidates.append(
                    PriceCandidate(val, m.group(0), "current", 0.55, [note, "بدون واحد"])
                )
            else:
                candidates.append(PriceCandidate(val, m.group(0), "current", 0.95, [note]))

    # الگوی ساده با واحد: «۴۸۰ هزار تومان» «۲٬۵۰۰٬۰۰۰ تومان» «۴ میلیون تومان» «98t»
    for m in _plain_with_unit_pattern().finditer(t):
        if _overlaps(m, discount_spans) or _overlaps(m, consumed_spans):
            continue
        num = _to_int(m.group("num"))
        if _is_non_price_span(t, m.start(), m.end(), m.group(0), has_unit=True, num_val=num):
            continue
        unit = m.group("unit")
        is_rial = bool(re.search(r"(?:ریال|IRR)\b", m.group(0), re.IGNORECASE))
        if unit in ("میلیون", "میل"):
            val = num * 1_000_000
        elif unit == "میلیارد":
            val = num * 1_000_000_000
        elif unit in ("هزار", "هـ"):
            val = num * 1_000
        elif num >= 100_000:
            val = num  # «۲٬۵۰۰٬۰۰۰ تومان» — عدد بزرگ خودش تومان است
        else:
            val = num * 1_000  # «۴۸۰ تومان» در فارکس فروشندگان = ۴۸۰ هزار
        if is_rial and val >= 10_000:
            val //= 10
        kind = "current"
        note = "تبدیل ریال به تومان (÷۱۰)" if is_rial else "با واحد صریح"
        if old_ctx_end is not None and 0 <= m.start() - old_ctx_end <= 15:
            kind, note = "old", "قیمت قبل/قدیم (بافتِ صریح)"
        candidates.append(PriceCandidate(val, m.group(0), kind, 0.9, [note]))

    # اعداد گفتاری فارسی (C8): «چهارصد و پنجاه و پنج هزار تومن»، «دونه ای پونصد»، «شیش و نیم میلیون»، «نود تومن»
    if not candidates or all(c.kind != "current" for c in candidates):
        # ۱) «یک/دو/شیش/۲ و نیم (میلیون)» یا «سه و هشتصد»
        for m in re.finditer(
            rf"(?<![\w\u0600-\u06ff])(?P<whole>\d{{1,2}}|{ones_pat})\s*و\s*"
            rf"(?P<part>نیم|{hun_pat})(?:\s*(?P<scale>میلیون|تومان|تومن|تومنی))?(?![\w\u0600-\u06ff])",
            t,
        ):
            if _overlaps(m, consumed_spans):
                continue
            before_sp = t[max(0, m.start() - 24) : m.start()]
            has_price_ctx = bool(
                m.group("scale")
                or re.search(
                    r"(?:قیمتش?|دونه\s*ای|هر\s*(?:عدد|دونه)|فقط|شد|حدود|حوالی)\s*[:=]?\s*$",
                    before_sp,
                )
            )
            if not has_price_ctx:
                continue
            w_raw = m.group("whole")
            whole_v = int(w_raw) if w_raw.isdigit() else _SPOKEN_ONES[w_raw]
            part_v = (
                500_000 if m.group("part") == "نیم" else _SPOKEN_HUNDREDS[m.group("part")] * 1_000
            )
            val = whole_v * 1_000_000 + part_v
            candidates.append(
                PriceCandidate(val, m.group(0), "current", 0.88, ["فرم گفتاری میلیونی"])
            )

        # ۲) «چهارصد و پنجاه و پنج هزار تومن»، «دونه ای پونصد»، «هشتاد هزار تومن»
        for m in re.finditer(
            rf"(?<![\w\u0600-\u06ff])(?P<num>{spoken_num_part})"
            rf"(?:\s*(?P<scale>هزار))?(?:\s*(?P<cur>تومان|تومن|تومنه|تومنی|تومانی|ت))?(?![\w\u0600-\u06ff])",
            t,
        ):
            if _overlaps(m, consumed_spans):
                continue
            before_sp = t[max(0, m.start() - 28) : m.start()]
            after_sp = t[m.end() : min(len(t), m.end() + 20)]
            if _SPEC_UNIT_AFTER_RE.match(after_sp) or re.match(
                r"^\s*(?:بار|مرتبه|درصد|%|کارتن|بسته|عدد|عددی|جین)", after_sp
            ):
                continue
            base = _parse_spoken_fa_under_1000(m.group("num"))
            if base is None:
                continue
            has_scale_or_cur = bool(m.group("scale") or m.group("cur"))
            has_ctx = bool(
                re.search(
                    r"(?:قیمتش?|دونه\s*ای|هر\s*(?:عدد|دونه)|تکی|فقط|باشه|میشه|شد)\s*[:=]?\s*$",
                    before_sp,
                )
            )
            # تک‌رقمی‌ها بدون هیچ نشانه قیمت پذیرفته نشوند («یه کارتون»، «دو روز»)
            if base < 10 and not (m.group("scale") == "هزار" and m.group("cur")):
                continue
            # عدد زیر ۱۰۰ (مثل «سی» یا «نود») فقط وقتی واحد یا پیشوند صریح قیمت دارد
            if base < 100 and not has_scale_or_cur and not has_ctx:
                continue
            if not has_scale_or_cur and not has_ctx:
                continue
            if _is_non_price_span(t, m.start(), m.end(), m.group(0), has_unit=has_scale_or_cur):
                continue
            val = base * 1_000
            candidates.append(
                PriceCandidate(val, m.group(0), "current", 0.87, ["فرم گفتاری فارسی"])
            )

    # قیمت با برچسب صریح («قیمت محصول: 53»، «دونه ای ۴۵۰»، «قیمت تک ۱۳۵»، «قیمت عمده ۹۲»)
    covered = {c.raw_text for c in candidates}
    explicit_tagged: list[tuple[bool, PriceCandidate]] = []
    for m in re.finditer(
        r"(?:(?:قیمت\s*(?:محصول|فروش|تخفیفی|نهایی|قطعی|هر\s*عدد|تک|تکی|عمده|همکار)|دونه\s*ای|هر\s*(?:عدد|دونه))\s*[:=]?|(?:قیمت|بها)\s*[:=])\s*"
        r"(?P<num>\d{2,12})(?![\d/.,%]|\s*(?:mil|ml|gr|g|cc|kg|گرم|میل|میلی|لیتر|تایی|عددی|درصد|ساعته|ساعت|روزه)\b)",
        t,
    ):
        if _overlaps(m, discount_spans) or _overlaps(m, consumed_spans):
            continue
        raw = m.group("num")
        if any(raw in c for c in covered):
            continue
        num = _to_int(raw)
        if num < 10 or _is_non_price_span(
            t, m.start("num"), m.end("num"), raw, has_unit=True, num_val=num
        ):
            continue
        val = num if num >= 100_000 else num * 1_000
        matched_head = m.group(0)
        is_retail = bool(
            re.search(r"(?:قیمت\s*(?:تک|تکی|هر\s*عدد)|دونه\s*ای|هر\s*(?:عدد|دونه))", matched_head)
        )
        explicit_tagged.append(
            (
                is_retail,
                PriceCandidate(val, raw, "current", 0.92, ["قیمت با پیشوند صریح «قیمت:»"]),
            )
        )
        covered.add(raw)
    if explicit_tagged:
        # اگر فروشگاه هم «قیمت عمده/جین» و هم «قیمت تک» دارد، قیمت تکیِ مصرف‌کننده اولویت دارد
        explicit_tagged.sort(key=lambda pair: 0 if pair[0] else 1)
        has_retail = any(is_ret for is_ret, _ in explicit_tagged)
        if has_retail:
            candidates = [
                c
                for c in candidates
                if c.kind != "current"
                or not re.search(
                    rf"(?:بسته|جین)\s*\d+\s*عددی[^0-9]{{0,12}}{re.escape(c.raw_text)}",
                    t,
                )
            ]
        for is_ret, cand in explicit_tagged:
            if is_ret:
                candidates.insert(0, cand)
            else:
                candidates.append(cand)

    # اعداد برهنه (بدون واحد) — فقط وقتی هنوز کاندیدایی نداریم یا عدد بزرگ است
    for m in _bare_pattern().finditer(t):
        if _overlaps(m, discount_spans) or _overlaps(m, consumed_spans):
            continue
        raw = m.group("num")
        if any(raw in c for c in covered):
            continue
        num = _to_int(raw)
        if _is_non_price_span(t, m.start(), m.end(), raw, has_unit=False, num_val=num):
            continue
        if num < 100:  # سایز/تعداد/شماره — قیمت نیست
            continue
        if num >= 10_000_000:  # عدد ۸رقمی: همان تومان است
            val, note, conf = num, "عدد ۸رقمی = تومان", 0.85
        elif num >= 100_000:  # ۶رقمی: تومان صریح
            val, note, conf = num, "عدد ۶رقمی = تومان", 0.85
        else:  # ۳رقمی مثل ۴۸۰: هزار تومان
            val, note, conf = num * 1_000, "عدد ۳رقمی = هزار تومان", 0.8
        kind = "current"
        if old_ctx_end is not None and 0 <= m.start() - old_ctx_end <= 15:
            kind, note = "old", "قیمت قبل/قدیم (بافتِ صریح)"
        candidates.append(PriceCandidate(val, raw, kind, conf, [note, "بدون واحد"]))

    # حدس خط‌خورده (بدون فرم صریح): دو عدد با بافت «تخفیف» — فقط با عقل سلیم اندازه (اختلاف حداکثر ۲۰ برابر)
    discount_ctx = re.search(r"تخفیف|حراج|off|%", t)
    if discount_ctx and not explicit_discount and len(candidates) >= 2:
        sorted_by_pos = sorted(
            [c for c in candidates if c.value_toman],
            key=lambda c: t.find(c.raw_text),
        )
        if len(sorted_by_pos) >= 2:
            first, second = sorted_by_pos[0], sorted_by_pos[1]
            if (
                first.kind == "current"
                and second.kind == "current"
                and 1 < (first.value_toman or 0) / max(second.value_toman or 1, 1) <= 20
            ):
                first.kind = "old"
                first.notes.append("قیمت خط‌خورده (حدس از بافت تخفیف)")
                first.confidence = 0.8

    # حذف تکراری‌ها (همان مقدار از الگوهای همپوشان)
    seen: set[tuple[str, int | None]] = set()
    unique: list[PriceCandidate] = []
    for c in candidates:
        key = (c.kind, c.value_toman)
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    return PriceParseResult(unique)
