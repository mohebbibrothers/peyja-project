"""Pipeline استخراج — از raw_items به محصول/واریانت/قیمت + Evidence.

معماری قله‌ی تکنولوژی (۲۰۲۶):
- مسیر سریع regex (رایگان، قطعی) ← مسیر VLM فقط برای نمونه‌های کم‌اعتماد
- خروجی ساخت‌یافته با SafeProductExtraction (مسیر فرار صریح + اعتبارسنجی Pydantic)
- retry با بازخورد خطای اعتبارسنجی، حداکثر ۳ بار، temperature=0
- مسیریابی با بازه‌های اطمینان: ≥0.7 ذخیره | 0.4–0.7 صف انسانی | <0.4 رد
- «استخراج‌شده ≠ تأییدشده» — هر ادعا Evidence دارد
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings
from peyja.extract.caption import analyze_caption
from peyja.extract.catalog import (
    BRAND_ALIASES,
    BRANDS,
    canonical_brand,
    find_brand,
    find_latin_series,
    find_product_category,
    find_product_name,
    split_product_spans,
)
from peyja.extract.price_parser import PriceCandidate, parse_price_fa
from peyja.extract.schema import SafeProductExtraction, route_by_confidence
from peyja.models import (
    CaptionVersion,
    Evidence,
    ExperienceSample,
    ExtractionRun,
    MediaFile,
    Offer,
    Product,
    RawItem,
    Variant,
    utcnow,
)
from peyja.provider.llm import AiProvider, parse_json_loose

PIPELINE_VERSION = "spine-v0.4"

VLM_SYSTEM_PROMPT = (
    "## نقش (Role)\n"
    "تو «استخراج‌گرِ داده‌ی متخصصِ بازارِ لوازم آرایشی‌بهداشتی ایران» هستی؛ "
    "سال‌ها کپشنِ فروشندگانِ اینستاگرام را خوانده‌ای و با قیمت‌گذاریِ تومانی، شیدها، "
    "هشتگ‌های فروشگاهی، واژگانِ بومی («توافقی»، «دایرکت»، «۵۵۰💸») و دام‌های متنی آشنایی کامل داری.\n\n"
    "## پروتکلِ استخراج (گام‌به‌گام — دقیقاً به همین ترتیب اجرا کن)\n"
    "۱. **اصلِ دسته‌یابی در فروشگاه‌های اینستاگرام ایران:**\n"
    "   بیشتر پست‌های یک فروشگاه آرایشی‌بهداشتی — از جمله ریلزهای شوخ/POV/تعاملی با هشتگ‌های آرایشی یا پوستی («مامانمم خریدههه😂»، «POV: وارد یخچال رویاهات شدی»، "
    "«من که انتخابم مشخصه!»، «فهمیدی یا بیشتر بگم؟» حتی اگر فقط `#پک_آرایشی` داشته باشد، «یه اعتراف کنید / برنامه پست رو چک کردین»، «بفرست براش»، «مغزت همین شکلیه»، «ثبت سفارش دایرکت»)، "
    "پست‌های مراقبت/روتین پوستی («پوست زیباتر»، `#روتین_پوستی`, `#ضد_جوش`, `#مراقبت_پوست`, `#محصولات_مراقبتی`)، "
    "قرعه‌کشیِ کالای مشخص («قرعه‌کشی سایه و رژگونه استیکی»)، نظرسنجی انتخاب برند («اولین برندی که سمتش میری چیه؟ سنتلا/فارماسی/اسنس»)، "
    "معرفی برند یا مجموعه محصول بدون قیمت (مثل «خانه عطر ANTÉROS» یا «چرا برس فلکسی و موس مو؟»)، "
    "پست‌های «همه محصولات موجود» با دسته‌ی غالب یا `#پک_آرایشی` / `#آرایش` / `#لوازم_آرایشی` — **همگی دسته‌ی مشخص فروشگاهی دارند (`extraction_successful=true`)**؛ "
    "حتی اگر قیمت یا نامِ دقیقِ محصول در کپشن نیامده باشد (در نبود قیمت، `price_toman=null` بگذار ولی `extraction_successful` را هرگز `false` نکن!).\n"
    "   - **بر اساس اکثریت شمارشِ همه‌ی هشتگ‌ها:** قبل از انتخاب دسته، همه‌ی هشتگ‌های آرایشی، پوستی، مو و بهداشتی را بشمار و هرگز به اولین هشتگ بسنده نکن "
    "(مثلاً وقتی `#لوازم_آرایشی` (۱) کنار `#محصولات_مراقبتی` + `#روتین_پوستی` (۲) آمده، پوستی ۲ به ۱ برنده است ← `skincare`).\n"
    "   - **فقط و فقط** در این موارد `category: null` و `extraction_successful=false` بگذار:\n"
    "     (الف) جوکِ واقعیِ غیرمرتبط با کاتالوگ (مثل «پیازای خیانت‌کار 😂🧅» یا `#فان #چالش` بی‌هیچ برند یا هشتگ دسته‌محصول)، «از آنلاین‌شاپ‌های کوچک حمایت کنید» بدون محصول مشخص، "
    "یا کامنتِ سریالی/برنامه‌ای دربارهٔ چهره و پوست افراد («پوست این دخترا بهتر از سری قبل بود» + `#عشق_ابدی` بدون نام کالا/برند — حتی اگر بنویسد «همه محصولات قابل سفارش هستند»). "
    "توجه: لحن شوخ و `😂` همراه با هشتگ‌های `#آرایش`/`#لوازم_آرایشی` یا برندها طنزِ بی‌ربط نیست ← استخراج کن!\n"
    "     (ب) معرفیِ کلیِ کل فروشگاه یا دسته‌بندیِ هم‌وزنِ متعادل بدون کالای مشخص: "
    "(۱) وقتی تساوی دقیقِ دسته‌ها وجود دارد (مثل «همه محصولات موجود ✅» همراه با `#محصولات_آرایشی` (۱) + `#روتین_پوستی` (۱) + `#لوازم_بهداشتی` (۱) + `#فان` بدون برند و نام محصول)، "
    "(۲) معرفی شهر/فروشگاه یا فهرست کردنِ چند دپارتمانِ کلی کنار هم بدون حتی یک نامِ محصول یا برند مشخص («توی [فروشگاه] همه‌چی فراهمه: انواع محصولات مراقبت پوست + لوازم آرایشی متنوع»، «دیگر لازم نیست راهی مهاباد بشی»، «از صفر تا صد روتین»، «زیبایی از انتخاب‌های درست شروع میشه»).\n"
    "     (ج) اطلاعیه‌ی صرفِ گیفت‌کارت/جایزه نقدی («گیفت کارت ۱ میلیون تومانی»)، مسابقه عکاسی یا معمای پیداکردن رمز برند بدون کالای مشخص («رمز [برند] رو پیدا کن، جایزه ببر!»)، "
    "تخفیف کلیِ فروشگاه یا کد تخفیف درگاه («کد تخفیف اسنپ‌پی/ترب‌پی»؛ "
    "مگر اینکه در **اسلایدهای کاروسل** یا **فریم‌های ویدیو** محصولات مشخص با نام و قیمت جداگانه معرفی شده باشند؛ و نیز اگر خودِ جایزه یک کالای مشخص است مثل «قرعه‌کشی سایه و رژگونه» حتماً `extraction_successful=true` بگذار!).\n"
    "۱.۵ **پست‌های چنداسلایده (کاروسل) و ویدیو/ریلز:**\n"
    "   - وقتی چند تصویر پیوست شده، **همه‌ی اسلایدها و فریم‌ها** را یکی‌یکی بخوان (فقط به کاور اکتفا نکن!). "
    "اگر در کپشن نوشته «اسلایدها رو ورق بزن» ولی در اسلایدهای ۲ به بعد ۶ محصول جداگانه با قیمت خط‌خورده و قیمت جدید آمده، "
    "همه‌ی آن محصولات را تک‌به‌تک در آرایه‌ی `products` با `price_toman` و `old_price_toman` و `brand` خودش ثبت کن.\n"
    "   - اگر برند روی بسته‌بندی محصول در تصویر واضح‌تر از کپشن است (مثلاً لوگو `ANYLADY` یا `Catinka`)، نام دقیق برند روی بسته‌بندی را هم لحاظ کن.\n"
    "   - اگر رونوشت گفتار ویدیو پیوست شده، نام محصول و قیمت گفتاری را با متن اسلایدها و کپشن تلفیق کن.\n"
    "۲. **قیمت فعلی:** فقط عددی که واقعاً قیمت است. «حجم/وزن/ساعت/تعداد/SPF/شماره» هرگز قیمت نیستند.\n"
    "۳. **قیمت قبل از تخفیف (old):** فقط با نشانه‌ی صریحِ «از X به Y»، «قیمت قبل» یا خط‌خوردگی.\n"
    "۴. **دسته:** دقیقاً یکی از ۷ دسته‌ی مجاز:\n"
    "   - `skincare`: مراقبت پوست (ضدآفتاب، سرم، آبرسان، تونر، دورچشم، فیس‌واش، اسکراب، روتین پوستی، اسکین‌کر، ضدلک/ضدجوش)\n"
    "   - `makeup`: آرایشی (ریمل، رژلب، بالم لب/لیپ بالم، لیپ‌گلاس، کرم‌پودر، BB/CC کرم، سایه، رژگونه، کانسیلر، کانتور، پک/باکس آرایشی)\n"
    "   - `deo_fragrance`: دئو و خوشبوکننده‌ی بدن (بادی اسپلش، اسپری بدن/اسپریای داو، مام قارچی، دئودورانت، ضدتعریق، لوسیون بدن — حتی اگر هشتگ `#لوازم_بهداشتی` یا `#آرایش` کنارش باشد)\n"
    "   - `perfume`: عطر و ادکلن (عطر، ادکلن، ادوپرفیوم، معرفی خانه عطر یا کالکشن عطر)\n"
    "   - `haircare`: مراقبت و حالت‌دهی مو (شامپو سر، نرم‌کننده، ماسک/روغن/سرم/کرم/موس مو، برس مو/برس فلکسی، اتو مو/اتومو/اتو مسافرتی/اتو موسافرتی — حتی در کنار `#لوازم_آرایشی` یا `#ارایشی`)\n"
    "   - `hygiene`: بهداشتیِ غیردئو (شامپو بدن، ضدعفونی، دستمال، پد بهداشتی)\n"
    "   - `other`: فقط محصول مشخصی بیرون از ۶ دسته‌ی بالا.\n"
    "۵. **نامِ محصول، برند و مشخصات (جداسازی سخت‌گیرانه):**\n"
    "   - `brand` را همیشه جداگانه پر کن و هرگز به `product_name` یا `products[*].name_fa` نچسبان "
    '— حتی اگر جمع فارسی باشد («اسپریای داو»/«اسپری داو» ⇒ `product_name="اسپری بدن"`, `brand="داو"`) یا فقط در هشتگ بیاید (`#اسپری_داو`, `#نامبوزین`) '
    'و یا کد/شید همراه برند باشد («مداد لب اورلستینگ کد ۰۴ مای» ⇒ `name_fa="مداد لب اورلستینگ"`, `brand="مای"`, `shades=["04"]`).\n'
    "   - شماره شید/کد رنگ (`شماره 04`، `کد RB06`) و رنگِ مجزا (`صورتی`، `مشکی`) را در `shades`/`colors` بگذار نه در نام محصول.\n"
    "   - عبارتِ کامل و کاتالوگیِ محصول را حفظ کن («رژلب مات»، «مام قارچی»، «شامپو بدون سولفات»، «سرم ضد ریزش»).\n"
    "   - **حفظ نام مدل/سری لاتین:** اگر نامِ مدل/سریِ لاتین کنار برند در متن است (مثل `Rose Done` در «با Rose Done فارماسی...») "
    "حتماً آن نام لاتین را در `product_name` بیاور (مثل `Rose Done` یا `پالت سایه Rose Done`) و هرگز حذفش نکن!\n"
    "   - اگر نامِ محصول فقط در هشتگ آمده (`#دورچشم`, `#ابرسان`) همان نامِ کاتالوگی را در `product_name` بگذار و جمله‌ی توضیحی مثل «مقایسه اصل و فیک» را به‌عنوان `product_name` ننویس.\n"
    '   - از هشتگ‌ها هم برند، نامِ محصول و رنگ را استخراج کن (`#اسنسصورتی` ⇒ `colors=["صورتی"]`).\n'
    "   - رنگ/تناژ (`colors` مثل «صورتی»، «نود» حتی در «میکاپ صورتی»)، شماره‌ی شید (`shades` مثل «شماره ۱۲» — نه رنگ نه سایز)، "
    'سایز/حجم (`sizes` و اگر `volume_ml` عددی داشت مثل ۵۰ میل، `"50"` را در `sizes` هم بیاور)، `spf`.\n'
    "   - **منع کامل حدس/واردات از دانش بیرونی:** مشخصاتی مثل حجم (`volume_ml`)، وزن یا `spf` را هرگز از حافظه حدس نزن — فقط وقتی دقیقاً در کپشن، تصویر، ویدیو یا صوتِ همین پست ذکر شده است ثبت کن.\n"
    "۶. **وضعیت موجودی:** `in_stock` (موجود/قیمت‌دار/«همه محصولات موجود») | `out_of_stock` (ناموجود/تمام) | "
    "`on_request` (استعلام قیمت در دایرکت/کامنت: «قیمت دایرکت»، «کلمه X کامنت کن») | `unknown`.\n"
    "۷. **چندمحصوله:** اگر پست چند محصول دارد، «همه» را در آرایه‌ی `products` بیاور "
    "(هرکدام با `name_fa`, `category`, `brand` و مشخصاتِ خودش) و در سطحِ بالا هم دسته‌ی غالب (`category`)، "
    "`brand` و `product_name`ِ نخستین/غالب‌ترین محصول را پر کن؛ تک‌محصوله = `products` خالی.\n\n"
    "## قواعدِ قیمتِ ایرانی (دانشِ بحرانی)\n"
    "- «X/YY» = X میلیون و Y صدمِ میلیون ⇒ «۴/۸۰» = 4800000\n"
    "- عددِ زیر ۱٬۰۰۰ کنارِ «تومن/تومان»، «قیمت/قیمت محصول:»، یا «💸/💰» حتی بدونِ واحدِ تومان (در عرفِ آرایشی ایران) = هزارتایی ⇒ «۵۰۰ تومن» = 500000، «۵۵۰💸» = 550000، «قیمت محصول:۶۹» = 69000، «قیمت محصول:125» = 125000 و «قیمت محصول: 53» = 53000 (هرگز `69` یا `500` نگذار و به جای آن `null` هم نگذار!)\n"
    "- «از ۹۰۰ به ۷۵۰» ⇒ old=900000 و price=750000\n"
    "- «توافقی/دایرکت برای قیمت/کلمهٔ X کامنت کن» (وقتی عددی کنار «قیمت» نیست) ⇒ price=null و stock_state=on_request\n\n"
    "## دام‌ها (این‌ها را هرگز اشتباه نگیر)\n"
    '- «حجم 250mil» ⇒ حجم است (volume_ml=250, sizes=["250"])، قیمت نیست.\n'
    "- «۲۴ ساعت ماندگاری» ⇒ عددِ زمانی است، قیمت نیست و شید هم نیست.\n"
    "- «شماره ۱۲» یا «لیپ گلاس ۴۴ کیکو» ⇒ شید است (shades)، نه قیمت و نه سایز.\n"
    "- «پالت ۱۲ رنگ» ⇒ تعدادِ رنگ است، نه شید و نه قیمت.\n"
    "- «قیمت مناسب/خوب» بدونِ عدد ⇒ قیمت وجود ندارد (حدس نزن!).\n"
    "- «بادی اسپلش» و «اسپری بدن/داو» = `deo_fragrance`؛ «بالم لب/لیپ بالم» = `makeup`.\n\n"
    "## نمونه‌ها (Few-shot)\n"
    "ورودی: «ریمل اسنس موجود شد ۵۵۰💸 #اسنسصورتی»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "ریمل اسنس", "product_name": "ریمل", '
    '"category": "makeup", "brand": "اسنس", "price_toman": 550000, '
    '"old_price_toman": null, "colors": ["صورتی"], "shades": [], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "in_stock", "products": [], "confidence": 0.9}\n'
    "ورودی: «کرم ضد آفتاب سان‌سل SPF50 حجم ۵۰ میل | قیمت ۴/۸۰»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "کرم ضد آفتاب سان‌سل", "product_name": "کرم ضد آفتاب", '
    '"category": "skincare", "brand": "سان‌سل", "price_toman": 4800000, '
    '"old_price_toman": null, "colors": [], "shades": [], "sizes": ["50"], '
    '"volume_ml": 50, "spf": 50, "stock_state": "in_stock", "products": [], "confidence": 0.9}\n'
    "ورودی: «رژلب مات شماره ۱۲ | قیمت توافقی»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "رژلب مات", '
    '"product_name": "رژلب مات", '
    '"category": "makeup", "brand": null, "price_toman": null, '
    '"old_price_toman": null, "colors": [], "shades": ["12"], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "on_request", "products": [], "confidence": 0.85}\n'
    "ورودی: «بادی اسپلش بث اند بادی | سفارش از دایرکت #اسپری_داو»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "بادی اسپلش بث اند بادی", "product_name": "بادی اسپلش", '
    '"category": "deo_fragrance", "brand": "بث اند بادی", "price_toman": null, '
    '"old_price_toman": null, "colors": [], "shades": [], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "unknown", "products": [], "confidence": 0.85}\n'
    "ورودی: «با Rose Done فارماسی یک میکاپ صورتی بساز ✨ #آرایش #فارماسی»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "Rose Done فارماسی", "product_name": "محصول Rose Done", '
    '"category": "makeup", "brand": "فارماسی", "price_toman": null, '
    '"old_price_toman": null, "colors": ["صورتی"], "shades": [], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "unknown", "products": [], "confidence": 0.85}\n'
    "ورودی: «مامانمم خریدههه😂 همه محصولات موجود ✅ #لوازم_آرایشی #آرایش»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "محصولات آرایشی موجود", "product_name": null, '
    '"category": "makeup", "brand": null, "price_toman": null, '
    '"old_price_toman": null, "colors": [], "shades": [], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "in_stock", "products": [], "confidence": 0.75}\n'
    "ورودی: «برای داشتن یک روتین پوستی خوب مراقبت مداوم لازمه ✨ مشاوره دایرکت #روتین_پوستی #مراقبت_پوست #ضد_جوش»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "محصولات روتین پوستی", "product_name": null, '
    '"category": "skincare", "brand": null, "price_toman": null, '
    '"old_price_toman": null, "colors": [], "shades": [], "sizes": [], '
    '"volume_ml": null, "spf": null, "stock_state": "unknown", "products": [], "confidence": 0.75}\n'
    "ورودی: «سه محصول: ۱.دور چشم نامبوزین ۲.اسنس نامبوزین ۳.ابرسان فارم استی | برای قیمت کلمه پوست کامنت کن»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "سه محصول نجات‌بخش", "product_name": "دور چشم", '
    '"category": "skincare", "brand": "نامبوزین", '
    '"products": [{"name_fa": "دور چشم", "category": "skincare", "brand": "نامبوزین"}, '
    '{"name_fa": "اسنس", "category": "skincare", "brand": "نامبوزین"}, '
    '{"name_fa": "ابرسان", "category": "skincare", "brand": "فارم استی"}], '
    '"price_toman": null, "stock_state": "on_request", "confidence": 0.85}\n'
    "ورودی: «برق لب پاپیونی کاتینکا | قیمت محصول:۶۹ | سفارش:دایرکت»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "برق لب پاپیونی کاتینکا", "product_name": "برق لب پاپیونی", '
    '"category": "makeup", "brand": "کاتینکا", "price_toman": 69000, '
    '"stock_state": "in_stock", "products": [], "confidence": 0.92}\n'
    "ورودی: «ANTÉROS یک خانه عطر مدرن | کالکشن Redivine از برند Anteros ترکیبی از مرکبات و گل‌ها»\n"
    'خروجی: {"extraction_successful": true, "title_fa": "عطر آنتروس Redivine", "product_name": "عطر", '
    '"category": "perfume", "brand": "آنتروس", "price_toman": null, '
    '"stock_state": "unknown", "products": [], "confidence": 0.88}\n'
    "ورودی: «این فقط بخشی از محصولات پیجمه👌 دنبال محصولات آرایشی و پوستی اصل هستی سر بزن #آرایشی #بهداشتی»\n"
    'خروجی: {"extraction_successful": false, "failure_reason": "معرفی کلی پیج مختلط با تساوی آرایشی و پوستی", '
    '"category": null, "product_name": null, "brand": null, "price_toman": null, '
    '"colors": [], "shades": [], "sizes": [], "products": [], "confidence": 0.0}\n'
    "ورودی: «پیازای خیانت‌کار همیشه باید بد بو بمونن 😂🧅 #ترند #آرایش»\n"
    'خروجی: {"extraction_successful": false, "failure_reason": "پست طنز بدون محصول یا دسته‌ی فروش", '
    '"category": null, "product_name": null, "brand": null, "price_toman": null, '
    '"colors": [], "shades": [], "sizes": [], "products": [], "confidence": 0.0}\n\n'
    "## قراردادِ خروجی (Output Contract)\n"
    "- فقط و فقط یک شیءِ JSON مطابق اسکیمای داده‌شده؛ بدون هیچ متن، حاشیه، `<think>` یا حصارِ کد.\n"
    "- قیمت‌ها = عددِ صحیحِ تومانِ کامل (مثلا 4800000)؛ لیست‌ها خالی ولی هرگز null.\n"
    "- «حدسِ قیمت» ممنوع؛ اگر فقط قیمت نامشخص است ولی دسته یا محصول هست، `price_toman=null` و `extraction_successful=true`.\n"
    "- پیش از پاسخ، خروجی‌ات را بی‌صدا با «دام‌ها» بالا بسنج (Self-check) و سپس فقط JSON نهایی را بده."
)

VLM_RETRY_PROMPT = (
    "خروجی قبلی نامعتبر بود.\n"
    "دلیل: {reason}\n"
    "اصلاح کن: فقط یک JSON سالم مطابق اسکیما بده — بدون متن اضافه، بدون حصار کد، "
    "و فقط مقادیری که از متن مطمئنی (حدس نزن)."
)


def format_vlm_retry_reason(err: Exception) -> str:
    """تبدیل خطای Pydantic به راهنمای دقیق برای خوداصلاحی VLM (از جمله تبدیل ۵۰۰ تومن → ۵۰۰٬۰۰۰)."""
    msg = str(err)[:420]
    m = re.search(r"price_toman=(\d+)", msg)
    if m and 10 <= int(m.group(1)) < 1_000:
        val = int(m.group(1))
        return (
            f"{msg} | راهنما: در عرف آرایشی ایران «{val} تومن» معادل {val * 1000} تومان است؛ "
            "اگر قیمت به هزارتومان بوده سه صفر اضافه کن، وگرنه اگر حجم/SPF/شماره شید است price_toman را null بگذار."
        )
    if "خارج از بازه‌ی معقول" in msg:
        return (
            msg
            + " | راهنما: قیمت باید به تومانِ کامل (مثلاً 500000) باشد؛ اگر عدد واقعاً حجم/شید است null بگذار."
        )
    return msg


format_validation_retry_reason = format_vlm_retry_reason


# دسته‌بندی لوازم آرایشی بهداشتی (نیچ جدید پیجا)
CATEGORY_MAP: dict[str, str] = {
    # skincare
    "ضد آفتاب": "skincare",
    "ضدآفتاب": "skincare",
    "اسپری ضد آفتاب": "skincare",
    "اسپری ضدآفتاب": "skincare",
    "اسپری لایه بردار": "skincare",
    "کرم": "skincare",
    "سرم": "skincare",
    "تونر": "skincare",
    "میسلار": "skincare",
    "مرطوب": "skincare",
    "آبرسان": "skincare",
    "فیس واش": "skincare",
    "فوم شستشو": "skincare",
    "شستشوی صورت": "skincare",
    "ژل شستشو": "skincare",  # در نیچ آرایشی‌بهداشتی = شوینده‌ی صورت
    "ضد چروک": "skincare",
    "ضدجوش": "skincare",
    "ضدلک": "skincare",
    "روشن کننده": "skincare",
    "ماسک صورت": "skincare",
    "ماسک ورقه ای": "skincare",
    "اسکراب": "skincare",
    # makeup
    "رژلب": "makeup",
    "رژ لب": "makeup",
    "رژگونه": "makeup",
    "رژ گونه": "makeup",
    "مداد لب": "makeup",
    "تینت": "makeup",
    "فوندیشن": "makeup",
    "کرم پودر": "makeup",
    "ریمل": "makeup",
    "خط چشم": "makeup",
    "خطچشم": "makeup",
    "پنکیک": "makeup",
    "کانسیلر": "makeup",
    "هایلایتر": "makeup",
    "سایه": "makeup",
    "لاک": "makeup",
    "برنزه": "makeup",
    "پرایمر": "makeup",
    "پودر فیکس": "makeup",
    "بالم لب": "makeup",
    "برق لب": "makeup",
    "لیپ گلاس": "makeup",
    "لیپگلاس": "makeup",
    "لنز چشم": "makeup",
    "لنز رنگی": "makeup",
    "بی بی کرم": "makeup",  # کرم‌های پوشش‌دهنده = آرایشی (نه skincare)
    "سی سی کرم": "makeup",
    "bb کرم": "makeup",
    "cc کرم": "makeup",
    # perfume
    "عطر": "perfume",
    "ادکلن": "perfume",
    "ادوپرفیوم": "perfume",
    # haircare
    "شامپو": "haircare",
    "نرم کننده": "haircare",
    "ماسک مو": "haircare",
    "روغن مو": "haircare",
    "سرم مو": "haircare",
    "کرم مو": "haircare",
    "موس مو": "haircare",
    "برس فلکسی": "haircare",
    "برس اکستنشن": "haircare",
    "برس گره باز کن": "haircare",
    "برس مو": "haircare",
    "اتو مو": "haircare",
    "اتومو": "haircare",
    "پوست سر": "haircare",
    "حالت دهنده": "haircare",
    # hygiene (بهداشتیِ واقعی — طبق تأیید انسانیِ gold-033)
    "ضدعفونی": "hygiene",
    "پد بهداشتی": "hygiene",
    "دستمال": "hygiene",
    "بادی اسپلش": "deo_fragrance",  # تصحیحِ بازبینی: خطایِ تأییدِ انسانیِ دور ۱ (قانون ۵ + نکته‌ی خطای انسانی)
    # deo_fragrance (خوشبوکننده/ضدتعریق — «دسته‌بندیِ دقیق‌تر» به انتخاب کاربر)
    "خوشبو کننده": "deo_fragrance",
    "خوشبوکننده": "deo_fragrance",
    "ضد تعریق": "deo_fragrance",
    "ضدتعریق": "deo_fragrance",
    "دئودورانت": "deo_fragrance",
    "لوسیون بدن": "deo_fragrance",
    "اسپری بدن": "deo_fragrance",
    "اسپری": "deo_fragrance",  # عطرِ واقعی = perfume؛ اسپری بدن/ضدتعریق = deo
    "مام قارچی": "deo_fragrance",
    "مام": "deo_fragrance",  # با مرزِ واژه — «مامان» برنمی‌دارد
    "داو": "deo_fragrance",  # در این نیچ = ضدتعریق/خوشبوکننده
    # makeup — برند/محصول مشخص
    "شیگلم": "makeup",
}

# خانواده‌های عمومیِ دسته — با «اکثریتِ رویارویی» داوری می‌شوند، نه بلندترین واژه
CATEGORY_FAMILY = {
    "پوست": "skincare",
    "پوستی": "skincare",
    "اسکین کر": "skincare",
    "اسکینکر": "skincare",
    "مراقبتی": "skincare",
    "میکاپ": "makeup",
    "آرایش": "makeup",
    "آرایشی": "makeup",
    "بهداشتی": "hygiene",
    "موها": "haircare",
}

_IN_STOCK_RE = re.compile(
    r"(?<![A-Za-z\u0600-\u06ff])موجود(?:ه|ن|ند|است|شد|یم|ین)?(?![A-Za-z\u0600-\u06ff])|"
    r"شارژ\s*شد|محصولات[^\n]{0,24}✅"
)
_OUT_OF_STOCK_RE = re.compile(
    r"(?<!قبل\sاز\s)(?<!تا\s)(?:ناموجود(?!\s*(?:نشه|نشود))|اتمام\s*موجودی|تمام\s*شد)"
)
_EXPLICIT_PRICE_ON_REQUEST_RE = re.compile(
    r"توافقی|تماس\s*بگیر|قیمت[^.\n]{0,28}(?:دایرکت|پیوی|پیام)|"
    r"(?:دایرکت|پیوی|کامنت)[^.\n]{0,28}قیمت|(?:کلمه|واژه).{0,24}کامنت\s*کن"
)


def _infer_stock_state(
    caption_text: str,
    *,
    has_price: bool,
    on_request: bool,
    vlm_stock: str | None = None,
) -> str:
    """استنباط وضعیت موجودی: ناموجود صریح ← قیمت ← استعلام قیمت ← موجود صریح ← VLM."""
    folded_cap = _fold_fa((caption_text or "").replace("\u200c", " "))
    if _OUT_OF_STOCK_RE.search(folded_cap):
        return "out_of_stock"
    if has_price:
        return "in_stock"
    if _EXPLICIT_PRICE_ON_REQUEST_RE.search(folded_cap):
        return "on_request"
    if _IN_STOCK_RE.search(folded_cap):
        return "in_stock"
    if on_request:
        return "on_request"
    if vlm_stock and vlm_stock != "unknown":
        return vlm_stock
    return "unknown"


class ExtractionPipeline:
    def __init__(self, session: AsyncSession, ai: AiProvider | None = None):
        self.session = session
        self.ai = ai
        self.settings = get_settings()

    async def run_for_page(self, page_id: int, *, reprocess: bool = False) -> dict[str, Any]:
        result = await self.session.execute(
            select(RawItem).where(
                RawItem.page_id == page_id, RawItem.kind.in_(("media", "dm_forward"))
            )
        )
        raw_items = result.scalars().all()

        # اگر مغز محلی (WireGuard) قطع باشد، یک health check سریع مانع timeout روی تک‌تک آیتم‌ها می‌شود
        saved_ai = self.ai
        if self.ai is not None and hasattr(self.ai, "health"):
            try:
                h = await self.ai.health()
                if not h.get("ok", False):
                    self.ai = None
            except Exception:
                self.ai = None

        # حفاظت از محصولات تأییدشده توسط فروشنده/echo (قانون صفر) + جلوگیری از تکرار
        protected_product_ids: set[int] = set()
        ev_rows = (
            await self.session.execute(
                select(Evidence.product_id, Evidence.source_id, Evidence.method)
                .join(Product, Product.id == Evidence.product_id)
                .where(Product.page_id == page_id)
            )
        ).all()
        extracted_sources: set[str] = {str(src) for _, src, _ in ev_rows if src}
        for pid, _src, method in ev_rows:
            if pid and method in (
                "human_review",
                "echo_dm",
                "seller_declared",
                "voice_note",
                "declared_text",
                "vlm_photo",
            ):
                protected_product_ids.add(int(pid))
        protected_sources: set[str] = {
            str(src) for pid, src, _ in ev_rows if pid and int(pid) in protected_product_ids and src
        }

        if reprocess:
            old_prods = (
                (await self.session.execute(select(Product).where(Product.page_id == page_id)))
                .scalars()
                .all()
            )
            for prod in old_prods:
                if prod.id not in protected_product_ids:
                    await self.session.delete(prod)
            await self.session.flush()
            skip_sources = protected_sources
        else:
            skip_sources = extracted_sources

        stats: dict[str, Any] = {
            "processed": 0,
            "skipped": 0,
            "products": 0,
            "offers": 0,
            "stored": 0,
            "human_review": 0,
            "rejected": 0,
            "merged": 0,
            "vlm_calls": 0,
        }
        try:
            for item in raw_items:
                if str(item.ig_id) in skip_sources:
                    stats["skipped"] += 1
                    continue
                out = await self.process_raw_item(item, page_id)
                for k, v in out.items():
                    stats[k] = stats.get(k, 0) + v
        finally:
            self.ai = saved_ai
        if stats["processed"] > 0:
            self.session.add(
                ExtractionRun(page_id=page_id, pipeline_version=PIPELINE_VERSION, stats=stats)
            )
            await self.session.flush()
        return stats

    async def process_raw_item(
        self,
        item: RawItem,
        page_id: int,
        *,
        precomputed_vlm: SafeProductExtraction | None = None,
        video_transcript_override: str | None = None,
    ) -> dict[str, int]:
        media = item.raw
        caption_text = media.get("caption")
        if isinstance(caption_text, dict):
            caption_text = caption_text.get("text")
        caption_text = caption_text or ""

        self.session.add(CaptionVersion(raw_item_id=item.id, caption_text=caption_text))
        signals = analyze_caption(caption_text)
        regex_price = signals.prices.current
        old_price = signals.prices.old

        # ── ترکیب سیگنال‌ها: regex پرقدرت ← چندوجهی (کاروسل/ویدیو/صوت) + VLM معنایی ─
        vlm_raw: SafeProductExtraction | None = precomputed_vlm
        vlm: SafeProductExtraction | None = (
            precomputed_vlm
            if (precomputed_vlm is not None and precomputed_vlm.extraction_successful)
            else None
        )
        vlm_calls = 1 if precomputed_vlm is not None else 0
        image_paths: list[Path] = []
        video_transcript: str | None = video_transcript_override
        asr_url, _asr_key = self.settings.effective_asr_url_and_key()
        if precomputed_vlm is None and (self.ai is not None or asr_url):
            image_paths, collected_transcript = await self._collect_multimodal_inputs(item.id)
            if not video_transcript and collected_transcript:
                video_transcript = collected_transcript

        analysis_text = (
            f"{caption_text}\n{video_transcript}".strip() if video_transcript else caption_text
        )
        if video_transcript and regex_price is None:
            spoken_sig = analyze_caption(video_transcript)
            if spoken_sig.prices.current is not None and spoken_sig.prices.current.value_toman:
                regex_price = spoken_sig.prices.current
            if old_price is None and spoken_sig.prices.old is not None:
                old_price = spoken_sig.prices.old
        need_vlm = (
            precomputed_vlm is None
            and self.ai is not None
            and (
                regex_price is None
                or regex_price.confidence < self.settings.extract_confidence_tau
                or len(image_paths) >= 2
                or bool(video_transcript)
                or (
                    bool(image_paths)
                    and (
                        find_brand(caption_text) is None
                        or find_product_name(caption_text) is None
                        or (
                            not (signals.sizes or signals.shades)
                            and bool(
                                re.search(
                                    r"داخل\s*(?:تصویر|عکس)|توی\s*(?:عکس|ویدیو)|روی\s*جعبه|رنگبندی|شماره|شید|حجم",
                                    caption_text,
                                )
                            )
                        )
                    )
                )
            )
        )
        if need_vlm:
            vlm_calls = 1
            few_shots = await self._load_few_shot_examples(caption_text, k=2)
            vlm_raw = await self._vlm_extract_raw(
                caption_text,
                image_paths=image_paths,
                video_transcript=video_transcript,
                few_shot_examples=few_shots,
            )
            if vlm_raw is not None and vlm_raw.extraction_successful:
                vlm = vlm_raw

        offline_cat = _guess_category(
            analysis_text + " " + " ".join(signals.hashtags)
        ) or find_product_category(analysis_text)

        # امتناعِ آگاهانه‌ی VLM (قانون هم‌سنگ با hybrid_fuse_dict)
        if (
            vlm_raw is not None
            and not vlm_raw.extraction_successful
            and regex_price is None
            and not should_override_vlm_abstention(caption_text, offline_cat)
        ):
            return {
                "processed": 1,
                "products": 0,
                "offers": 0,
                "vlm_calls": vlm_calls,
                "stored": 0,
                "human_review": 0,
                "rejected": 1,
            }

        price_toman, method, confidence = _merge_price(regex_price, vlm, signals.prices.on_request)

        title = (vlm.title_fa if vlm and vlm.title_fa else None) or _derive_title(caption_text)
        v_prod_cats = [str(p.category) for p in (vlm.products or []) if p.category] if vlm else []
        v_dom_cat = Counter(v_prod_cats).most_common(1)[0][0] if v_prod_cats else None
        has_vlm_mm_slide = bool(
            vlm
            and len(vlm.products or []) >= 2
            and (vlm.price_toman or any(p.price_toman for p in (vlm.products or [])))
            and not (regex_price and regex_price.confidence >= 0.8 and regex_price.value_toman)
        )
        has_vlm_multimodal = bool(
            has_vlm_mm_slide and vlm is not None and v_dom_cat == vlm.category
        )

        def _schema_item_has_spec(item: Any) -> bool:
            nm = " ".join(str(getattr(item, "name_fa", "") or "").split()).strip()
            if _fold_fa(nm) in _PLACEHOLDER_NAMES:
                nm = ""
            return bool(
                _clean_vlm_brand(getattr(item, "brand", None))
                or getattr(item, "price_toman", None)
                or (nm and (find_product_name(nm) is not None or re.search(r"[A-Za-z0-9]{2,}", nm)))
            )

        category = choose_hybrid_category(
            caption_text,
            vlm.category if vlm else None,
            offline_cat,
            vlm_has_specific=bool(
                vlm
                and (
                    _clean_vlm_brand(vlm.brand)
                    or any(_schema_item_has_spec(p) for p in (vlm.products or []))
                    or (
                        vlm.product_name
                        and _fold_fa(" ".join(vlm.product_name.split())) not in _PLACEHOLDER_NAMES
                        and (
                            find_product_name(vlm.product_name) is not None
                            or re.search(r"[A-Za-z0-9]{2,}", vlm.product_name)
                        )
                    )
                )
            ),
            vlm_term_matches_cat=bool(
                vlm
                and vlm.category
                and find_product_category(vlm.product_name or "") == vlm.category
            ),
            price=price_toman,
            has_vlm_multimodal_evidence=has_vlm_multimodal,
        )
        brand = choose_hybrid_brand(vlm.brand if vlm else None, find_brand(caption_text))
        colors = list(
            dict.fromkeys(
                [
                    *(vlm.colors if vlm else []),
                    *(c for p in (vlm.products or [] if vlm else []) for c in (p.colors or [])),
                    *signals.colors,
                ]
            )
        )
        shades = list(
            dict.fromkeys(
                [
                    *(vlm.shades if vlm else []),
                    *(sh for p in (vlm.products or [] if vlm else []) for sh in (p.shades or [])),
                    *signals.shades,
                ]
            )
        )
        sizes = list(
            dict.fromkeys(
                [
                    *(vlm.sizes if vlm else []),
                    *(sz for p in (vlm.products or [] if vlm else []) for sz in (p.sizes or [])),
                    *signals.sizes,
                ]
            )
        )
        for vol in [vlm.volume_ml, *(p.volume_ml for p in (vlm.products or []))] if vlm else []:
            if vol is not None:
                v_str = str(int(vol)) if float(vol).is_integer() else str(vol)
                if v_str not in sizes:
                    sizes.append(v_str)
        stock_state = _infer_stock_state(
            caption_text,
            has_price=bool(price_toman),
            on_request=signals.prices.on_request,
            vlm_stock=vlm.stock_state if vlm else None,
        )

        # ── فهرستِ محصولات: چندمحصوله‌ی VLM ← یا چندمحصوله‌ی آفلاین ← یا تک‌محصوله ──
        single_name = prefer_product_name(
            vlm.product_name if vlm else None,
            find_product_name(caption_text),
            caption_text,
            final_category=category,
            has_vlm_multimodal=has_vlm_mm_slide,
        )
        multi_offline = ExtractionPipeline.extract_multi_fa(caption_text)
        v_prod_dicts = (
            [
                {
                    "name_fa": p.name_fa,
                    "product_name": p.name_fa,
                    "category": p.category or category,
                    "brand": canonical_brand(p.brand) or p.brand or brand,
                    "colors": p.colors or [],
                    "shades": p.shades or [],
                    "sizes": p.sizes or [],
                    "volume_ml": p.volume_ml,
                    "spf": p.spf,
                    "price_toman": p.price_toman,
                    "old_price_toman": p.old_price_toman,
                    "stock_state": p.stock_state,
                }
                for p in vlm.products
            ]
            if (vlm and vlm.products)
            else []
        )
        fused_multi = (
            hybrid_fuse_products(
                multi_offline if len(multi_offline) >= 2 else [],
                v_prod_dicts,
                top_category=category,
                top_brand=brand,
                has_vlm_multimodal_slide=has_vlm_mm_slide,
            )
            if (len(multi_offline) >= 2 or len(v_prod_dicts) >= 2)
            else []
        )
        if fused_multi:
            specs: list[dict[str, Any]] = [
                {
                    "name": clean_product_name(
                        m.get("product_name") or m.get("name_fa"),
                        brand=canonical_brand(m.get("brand")) or m.get("brand") or brand,
                        colors=m.get("colors") or (),
                        shades=m.get("shades") or (),
                    ),
                    "title": m.get("product_name")
                    or m.get("name_fa")
                    or _derive_title(caption_text),
                    "category": m.get("category") or category,
                    "brand": canonical_brand(m.get("brand")) or m.get("brand") or brand,
                    "colors": m.get("colors") or [],
                    "shades": m.get("shades") or [],
                    "sizes": m.get("sizes") or [],
                    "volume_ml": m.get("volume_ml"),
                    "spf": m.get("spf"),
                    "price": m.get("price_toman"),
                    "old_price": m.get("old_price_toman"),
                    "old_conf": 0.8,
                    "stock": (
                        m.get("stock_state")
                        if m.get("stock_state") and m.get("stock_state") != "unknown"
                        else stock_state
                    ),
                    "method": (
                        "vlm+frames"
                        if (v_prod_dicts and image_paths)
                        else ("vlm" if v_prod_dicts else (m.get("method") or "caption"))
                    ),
                    "confidence": max(
                        float(vlm.confidence) if vlm else 0.0,
                        float(m.get("confidence") or 0.0),
                        confidence * 0.5,
                    ),
                }
                for m in fused_multi
            ]
        else:
            cleaned_single = clean_product_name(
                single_name,
                brand=brand,
                colors=colors,
                shades=shades,
            )
            eff_method = method
            if video_transcript and method == "caption":
                eff_method = "caption+audio"
            elif vlm is not None and image_paths and method in ("vlm", "caption"):
                eff_method = f"{method}+frames"
            specs = [
                {
                    "name": cleaned_single,
                    "title": title,
                    "category": category,
                    "brand": brand,
                    "colors": colors,
                    "shades": shades,
                    "sizes": sizes,
                    "volume_ml": (vlm.volume_ml if vlm else None)
                    or extract_pack_specs(caption_text).get("volume_ml"),
                    "spf": vlm.spf if vlm else None,
                    "price": price_toman,
                    "old_price": old_price.value_toman if old_price else None,
                    "old_conf": old_price.confidence if old_price else 0.8,
                    "stock": stock_state,
                    "method": eff_method,
                    "confidence": confidence,
                }
            ]

        stats = {
            "processed": 1,
            "products": 0,
            "offers": 0,
            "vlm_calls": vlm_calls,
            "stored": 0,
            "human_review": 0,
            "rejected": 0,
            "merged": 0,
        }
        for spec in specs:
            route_conf = float(spec["confidence"])
            if spec["price"] is None:
                # قانون صفر: کالای بدون قیمت تأییدشده هرگز خودکار «confirmed» نمی‌شود
                route_conf = min(route_conf, 0.65)
                if (
                    spec["category"] is None
                    and spec["brand"] is None
                    and find_product_name(spec["name"] or "") is None
                ):
                    # اطلاعیه‌ی سایت/پیج بدون هیچ محصول، برند یا دسته (مثل «با پشتیبانی تماس بگیرید»)
                    route_conf = 0.0
                elif (
                    route_conf < self.settings.extract_review_floor
                    and spec["category"]
                    and (spec["brand"] or find_product_name(spec["name"] or ""))
                ):
                    route_conf = max(route_conf, 0.55)
            route = route_by_confidence(route_conf, self.settings.extract_review_floor)
            status = {"store": "confirmed", "review": "candidate", "reject": "rejected"}[route]
            stats[{"store": "stored", "review": "human_review", "reject": "rejected"}[route]] += 1

            c_key = build_canonical_key(
                brand=spec["brand"],
                product_name=spec["name"],
                category=spec["category"],
            )
            existing_prod: Product | None = None
            if c_key and status != "rejected":
                existing_prod = (
                    (
                        await self.session.execute(
                            select(Product)
                            .where(
                                Product.page_id == page_id,
                                Product.canonical_key == c_key,
                                Product.status != "rejected",
                            )
                            .order_by(Product.id.asc())
                            .limit(1)
                        )
                    )
                    .scalars()
                    .first()
                )

            if existing_prod is not None:
                product = existing_prod
                if status == "confirmed" and product.status != "confirmed":
                    product.status = "confirmed"
                merged_attrs = dict(product.attributes or {})
                for k_list in ("colors", "shades", "sizes"):
                    merged_attrs[k_list] = list(
                        dict.fromkeys([*(merged_attrs.get(k_list) or []), *(spec[k_list] or [])])
                    )
                product.attributes = merged_attrs
                variant = (
                    (
                        await self.session.execute(
                            select(Variant).where(Variant.product_id == product.id)
                        )
                    )
                    .scalars()
                    .first()
                )
                if variant is None:
                    variant = Variant(product_id=product.id, options=None)
                    self.session.add(variant)
                    await self.session.flush()
                stats["merged"] += 1
            else:
                dm_meta: dict[str, Any] = {}
                if item.kind == "dm_forward" and isinstance(media, dict):
                    if media.get("permalink"):
                        dm_meta["source_permalink"] = str(media["permalink"])
                    if media.get("shortcode"):
                        dm_meta["source_shortcode"] = str(media["shortcode"])
                    dm_meta["source_channel"] = "dm_forward"
                product = Product(
                    page_id=page_id,
                    title_fa=spec["title"],
                    canonical_key=c_key,
                    category=spec["category"],
                    attributes={
                        "product_name": spec["name"],
                        "brand": spec["brand"],
                        "colors": spec["colors"],
                        "shades": spec["shades"],
                        "sizes": spec["sizes"],
                        "volume_ml": spec["volume_ml"],
                        "spf": spec["spf"],
                        **dm_meta,
                    },
                    status=status,
                )
                self.session.add(product)
                await self.session.flush()
                stats["products"] += 1

                variant = Variant(product_id=product.id, options=None)
                self.session.add(variant)
                await self.session.flush()

            offer = Offer(
                variant_id=variant.id,
                price_minor=spec["price"],
                stock_state=spec["stock"],
                valid_from=utcnow(),
                ttl_hours=24,
                stale=False,
            )
            self.session.add(offer)
            await self.session.flush()
            stats["offers"] += 1

            source_type = (
                "dm_forward"
                if item.kind == "dm_forward"
                else ("vlm" if str(spec["method"]).startswith("vlm") else "caption")
            )
            self.session.add(
                Evidence(
                    offer_id=offer.id,
                    product_id=product.id,
                    source_type=source_type,
                    source_id=item.ig_id,
                    method=spec["method"],
                    confidence=spec["confidence"],
                )
            )
            if spec["old_price"]:
                self.session.add(
                    Evidence(
                        offer_id=offer.id,
                        product_id=product.id,
                        source_type="caption",
                        source_id=item.ig_id,
                        method="price_parser:old_price",
                        confidence=spec["old_conf"],
                    )
                )
        # حلقه‌ی خودیادگیریِ بسته‌حلقه (قانون ۵): اگر regex و VLM مستقل هم‌رأی باشند، تجربه در dev ثبت می‌شود
        if (
            vlm is not None
            and vlm.extraction_successful
            and regex_price is not None
            and regex_price.value_toman
            and vlm.price_toman
            and abs(regex_price.value_toman - vlm.price_toman) / max(regex_price.value_toman, 1)
            <= 0.02
            and offline_cat is not None
            and offline_cat == category
            and vlm.confidence >= 0.88
            and caption_text.strip()
        ):
            self.session.add(
                ExperienceSample(
                    source="dual_consensus",
                    split="dev",
                    account_id=str(page_id),
                    product_id=None,
                    caption_text=caption_text,
                    category=category,
                    truth={
                        "category": category,
                        "brand": brand,
                        "product_name": single_name,
                        "price_toman": regex_price.value_toman,
                        "stock_state": stock_state,
                    },
                    confidence=round(min(vlm.confidence, regex_price.confidence), 3),
                )
            )
        return stats

    # ── کمکی‌ها ──────────────────────────────────────────────────────────────

    @staticmethod
    def extract_signals_fa(caption_text: str) -> dict[str, Any]:
        """استخراج خالص متنی (بدون DB/VLM/API) — موتور gold-100 آفلاین."""
        signals = analyze_caption(caption_text)
        price, method, conf = _merge_price(signals.prices.current, None, signals.prices.on_request)
        if is_non_product_post(caption_text, has_price=price is not None):
            return {
                "price_toman": price,
                "old_price_toman": (signals.prices.old.value_toman if signals.prices.old else None),
                "category": None,
                "product_name": None,
                "brand": None,
                "colors": [],
                "shades": [],
                "sizes": [],
                "stock_state": "in_stock" if price else "unknown",
                "confidence": 0.0 if price is None else conf,
                "method": "none" if price is None else method,
                "route": "reject"
                if price is None
                else route_by_confidence(conf, get_settings().extract_review_floor),
            }
        cat = _guess_category(caption_text) or find_product_category(caption_text)
        raw_brand = find_brand(caption_text)
        raw_name = find_product_name(caption_text)
        series = (
            find_latin_series(caption_text)
            if len(_split_collection_blocks(caption_text)) < 2
            else None
        )
        if cat is None and raw_brand is None and raw_name is None:
            final_name: str | None = None
        elif raw_name:
            final_name = (
                f"{raw_name} {series}"
                if series and series.lower() not in raw_name.lower()
                else raw_name
            )
        elif series:
            final_name = f"محصول {series}"
        else:
            final_name = _derive_title(caption_text)
        final_name = clean_product_name(
            final_name,
            brand=raw_brand,
            colors=signals.colors,
            shades=signals.shades,
        )
        stock_state = _infer_stock_state(
            caption_text,
            has_price=bool(price),
            on_request=signals.prices.on_request,
        )

        eff_conf = conf
        if price is None and eff_conf == 0.0:
            # اطمینانِ استخراج واقعی (جدا از دروازه‌ی قانون صفر روی route) برای کالیبراسیون دقیق‌تر ECE
            if cat is not None and raw_brand and final_name:
                eff_conf = 0.88
            elif cat is not None and (raw_brand or final_name):
                eff_conf = 0.82
            elif cat is not None:
                eff_conf = 0.72
        eff_route = (
            route_by_confidence(eff_conf, get_settings().extract_review_floor)
            if price is not None
            else ("review" if eff_conf >= get_settings().extract_review_floor else "reject")
        )
        pack_meta = extract_pack_specs(caption_text)
        clean_title = build_clean_title_fa(
            pname=final_name,
            brand=raw_brand,
            category=cat,
            source_text=caption_text,
        )
        return {
            "title": clean_title,
            "price_toman": price,
            "old_price_toman": (signals.prices.old.value_toman if signals.prices.old else None),
            "category": cat,
            "product_name": final_name,
            "brand": raw_brand,
            "colors": signals.colors,
            "shades": signals.shades,
            "sizes": signals.sizes,
            "volume_ml": pack_meta.get("volume_ml"),
            "pack_unit": pack_meta.get("pack_unit"),
            "pack_count": pack_meta.get("pack_count"),
            "stock_state": stock_state,
            "confidence": eff_conf,
            "method": method,
            "route": eff_route,
        }

    @staticmethod
    def extract_multi_fa(caption_text: str) -> list[dict[str, Any]]:
        """استخراجِ چندمحصوله — «همه‌ی محصولاتِ یک پست، نه فقط یکی» (نکته‌ی ۱).

        جداکننده‌های صریح (خط/گلوله/شماره/ایموجی) ← تکه‌بندیِ واژه‌ی محصول؛
        پشتیبانی از کالکشن‌های چندآیتمی با سرخطِ لاتین (مثل عطرهای یک کالکشن) و
        محصولات جفت‌شده با خطِ شید جداگانه (مثل رژ جامد/مایع) بدون شکستنِ جملاتِ طریقه مصرف.
        """
        raw_cap = caption_text or ""
        if is_non_product_post(raw_cap, has_price=parse_price_fa(raw_cap).current is not None):
            sig = ExtractionPipeline.extract_signals_fa(raw_cap)
            return [{**sig, "span": raw_cap[:200]}]

        coll_items = _split_collection_blocks(raw_cap)
        if len(coll_items) >= 2:
            return coll_items

        paired_items = _split_paired_variants(raw_cap)
        if len(paired_items) >= 2:
            return paired_items

        spans = split_product_spans(raw_cap)
        # خطوطِ صرفاً هشتگی (#ریمل #اسنس...) و خطوط راهنمای استفاده (در نبود قیمت جداگانه) محصولِ مستقل نیستند
        kept = [
            s
            for s in spans
            if re.sub(r"#\S+", "", s).strip() and (find_product_name(s) or find_brand(s))
        ]
        priced_list = [s for s in kept if parse_price_fa(s).current is not None]
        priced_spans = len(priced_list)
        if priced_spans == 0 and len(kept) >= 2:
            non_howto = [s for s in kept if not _HOWTO_USAGE_RE.search(s)]
            if non_howto and len(non_howto) < len(kept):
                kept = non_howto
        if len(kept) >= 2:
            if priced_spans >= 2:
                # اگر کپشن هم توضیح و هم «خط قیمت» مجزا دارد، نسخه‌های بی‌قیمت تکراری را ادغام/حذف کن
                priced_sigs = {
                    (find_product_name(s) or "", find_brand(s) or "") for s in priced_list
                }
                priced_brand_cats = {
                    (
                        find_brand(s),
                        _guess_category(s) or find_product_category(s),
                    )
                    for s in priced_list
                    if find_brand(s)
                }
                priced_names: set[str] = {
                    pn for s in priced_list if (pn := find_product_name(s)) is not None
                }

                def _covered_by_priced(span: str) -> bool:
                    pn = find_product_name(span) or ""
                    br = find_brand(span) or ""
                    cat = _guess_category(span) or find_product_category(span)
                    if (pn, br) in priced_sigs:
                        return True
                    if br and (br, cat) in priced_brand_cats:
                        return True
                    return bool(not br and pn and any(pn in p or p in pn for p in priced_names))

                deduped = [
                    s
                    for s in kept
                    if parse_price_fa(s).current is not None or not _covered_by_priced(s)
                ]
                pool = deduped if len(deduped) >= 2 else priced_list
            else:
                from peyja.extract.catalog import BENEFIT_TERMS

                brands = {find_brand(s) for s in kept if find_brand(s)}
                names = {pn for s in kept if (pn := find_product_name(s)) is not None}
                non_benefit = sorted(
                    {n for n in names if n not in BENEFIT_TERMS}, key=len, reverse=True
                )
                # یکدست‌سازی نام‌های هم‌ریشه («رژ لب» و «رژ لب کرمی» = یک نوع محصول)
                roots: list[str] = []
                for n in non_benefit:
                    if not any(n in r for r in roots):
                        roots.append(n)
                has_numbered = (
                    sum(
                        1
                        for s in kept
                        if re.match(r"^\s*(?:[۰-۹0-9]+[.)\-]|(?:محصول|مورد)\s*[۰-۹0-9]+)", s)
                    )
                    >= 2
                )
                has_long_prose = any(len(re.sub(r"#\S+", "", s).strip()) > 110 for s in kept)
                single_priced_caption = (
                    priced_spans == 1
                    and not has_numbered
                    and not ExtractionPipeline.is_multi_caption(caption_text)
                )
                single_brand_benefit_split = (
                    priced_spans == 0
                    and len(brands) <= 1
                    and len(roots) <= 1
                    and not has_numbered
                    and not ExtractionPipeline.is_multi_caption(caption_text)
                )
                brush_howto_guide = (
                    priced_spans == 0
                    and len(brands) <= 1
                    and any(n.startswith("برس") for n in roots)
                    and bool(
                        re.search(
                            r"(?:نحوه\s*استفاده|طریقه\s*مصرف|این\s*برس|بصورت\s*اکستنشن)",
                            caption_text.replace("\u200c", " "),
                        )
                    )
                )
                if (
                    (len(names) <= 1 and len(brands) <= 1)
                    or single_priced_caption
                    or single_brand_benefit_split
                    or brush_howto_guide
                    or (
                        has_long_prose
                        and not has_numbered
                        and not ExtractionPipeline.is_multi_caption(caption_text)
                    )
                ):
                    # تکرار یک نام واحد یا تک‌قیمت در بندهای توضیحی ← یک محصول واحد با قیمت اصلی
                    pool = [caption_text or kept[0]]
                else:
                    pool = kept
        elif len(kept) == 1:
            pool = [caption_text or kept[0]]
        else:
            pool = [caption_text or ""]
        return [
            {
                **ExtractionPipeline.extract_signals_fa(span),
                **extract_pack_specs(span),
                "span": span[:200],
            }
            for span in pool
        ]

    @staticmethod
    def is_multi_caption(caption_text: str) -> bool:
        """آیا کپشن «صراحتا» چند محصولی است؟ («چند تا محصول»، «سه محصول» …)"""
        return bool(
            re.search(
                r"چند\s*تا\s*محصول|چند\s*محصول|سه\s*محصول|دو\s*محصول|چندتا\s*محصول",
                (caption_text or "").replace("\u200c", " "),
            )
        )

    # ── استخراج ساخت‌یافته‌ی VLM با retry هوشمند (+ کاروسل ۸اسلایده / ویدیو / few-shot) ─
    async def _local_image_paths(self, raw_item_id: int) -> list[Path]:
        imgs, _transcript = await self._collect_multimodal_inputs(raw_item_id)
        return imgs

    async def _collect_multimodal_inputs(self, raw_item_id: int) -> tuple[list[Path], str | None]:
        """جمع‌آوری و نمونه‌برداری یکنواخت اسلایدهای کاروسل + فریم تغییر صحنه/کش آماده و ASR ویدیو."""
        rows = (
            (
                await self.session.execute(
                    select(MediaFile).where(MediaFile.raw_item_id == raw_item_id)
                )
            )
            .scalars()
            .all()
        )
        img_candidates: list[Path] = []
        vid_candidates: list[Path] = []
        for mf in rows:
            p = Path(mf.local_path)
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            try:
                if (
                    ext in {".jpg", ".jpeg", ".png", ".webp"}
                    and p.stat().st_size <= 8 * 1024 * 1024
                ):
                    img_candidates.append(p)
                elif ext in {".mp4", ".mov", ".webm", ".m4v"}:
                    vid_candidates.append(p)
            except OSError:
                continue

        # فریم‌ها و صدای پیش‌استخراج‌شده در data/video_cache/raw_{id}/ (کارا حتی بدون ffmpeg روی سرور)
        cache_dir = Path(self.settings.media_dir).parent / "video_cache" / f"raw_{raw_item_id}"
        cached_frames_dir = cache_dir / "frames"
        if cached_frames_dir.is_dir():
            for fp in sorted(cached_frames_dir.iterdir()):
                if (
                    fp.is_file()
                    and fp.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                    and fp not in img_candidates
                ):
                    img_candidates.append(fp)

        transcript_parts: list[str] = []
        asr_url, asr_key = self.settings.effective_asr_url_and_key()
        cached_audio_dir = cache_dir / "audio"
        if cached_audio_dir.is_dir() and asr_url:
            from peyja.ingest.video import transcribe_video_audio

            for ap in sorted(cached_audio_dir.iterdir()):
                if ap.is_file() and ap.suffix.lower() in {".wav", ".mp3", ".m4a", ".ogg", ".opus"}:
                    tr = await transcribe_video_audio(
                        ap,
                        base_url=asr_url,
                        api_key=asr_key,
                        model=self.settings.asr_model,
                    )
                    if tr:
                        transcript_parts.append(str(tr))

        if vid_candidates:
            from peyja.ingest.video import process_video_item

            for vp in vid_candidates[:2]:
                # اگر فریم‌های کش‌شده قبلاً بارگذاری شده‌اند، فقط زمانی از ffmpeg کمک می‌گیریم که هنوز فریمی نداریم یا رونوشت نداریم
                vres = await process_video_item(
                    vp,
                    vp.parent / f"{vp.stem}_frames",
                    max_frames=8,
                    asr_base_url=("" if transcript_parts else asr_url),
                    asr_api_key=asr_key,
                    asr_model=self.settings.asr_model,
                )
                for kf in vres.get("keyframes") or []:
                    kf_path = Path(kf)
                    if kf_path not in img_candidates:
                        img_candidates.append(kf_path)
                if vres.get("transcript"):
                    transcript_parts.append(str(vres["transcript"]))

        if len(img_candidates) > 16:
            step = (len(img_candidates) - 1) / 15
            img_candidates = [img_candidates[round(i * step)] for i in range(16)]

        transcript = "\n".join(transcript_parts).strip() or None
        return img_candidates, transcript

    async def _load_few_shot_examples(
        self, caption_text: str, *, k: int = 2
    ) -> list[dict[str, Any]]:
        """بارگذاری پویا از `experience_samples` (فقط `split=dev` — هرگز `split=test`)."""
        try:
            rows = (
                (
                    await self.session.execute(
                        select(ExperienceSample)
                        .where(ExperienceSample.split != "test")
                        .order_by(ExperienceSample.id.desc())
                        .limit(50)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                return []
            from peyja.learn.engine import retrieve_few_shot_examples

            exps = [
                {
                    "split": r.split,
                    "caption_text": r.caption_text,
                    "category": r.category,
                    "truth": r.truth,
                }
                for r in rows
            ]
            return retrieve_few_shot_examples(caption_text, exps, k=k)
        except Exception:
            return []

    async def _vlm_extract_raw(
        self,
        caption_text: str,
        image_paths: list[Path] | None = None,
        *,
        video_transcript: str | None = None,
        few_shot_examples: list[dict[str, Any]] | None = None,
    ) -> SafeProductExtraction | None:
        """پاسخ کامل VLM (متن + اسلایدها/فریم‌ها + رونوشت صدا + few-shot) — شکست → None."""
        assert self.ai is not None
        from peyja.runtime.verifier import redact_pii
        from peyja.vlm_bench import _encode_image_for_vlm

        safe_caption, _ = redact_pii(caption_text)
        safe_transcript, _ = redact_pii(video_transcript) if video_transcript else ("", 0)
        schema = SafeProductExtraction.model_json_schema()
        transcript_block = f"\n\nرونوشت گفتار ویدیو:\n{safe_transcript}" if safe_transcript else ""
        slide_note = f"\n(تعداد تصاویر پیوست‌شده: {len(image_paths)})" if image_paths else ""
        examples_block = ""
        if few_shot_examples:
            ex_lines = [
                f"- کپشن نمونه: {str(ex.get('caption_text') or '')[:160]}\n"
                f"  خروجی تاییدشده: {json.dumps(ex.get('truth') or {}, ensure_ascii=False)}"
                for ex in few_shot_examples[:2]
            ]
            examples_block = (
                "\n\nنمونه‌های مشابه تاییدشده (فقط برای الگوگیری ساختاری):\n" + "\n".join(ex_lines)
            )
        user_prompt = (
            f"اسکیمای JSON:\n{json.dumps(schema, ensure_ascii=False, separators=(',', ':'))}"
            f"{slide_note}{examples_block}\n\n"
            f"کپشن:\n{safe_caption or '(بدون کپشن)'}{transcript_block}"
        )
        user_content: str | list[dict[str, Any]] = user_prompt
        if image_paths:
            edge_px = 896 if len(image_paths) > 8 else 1024
            parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for img in image_paths:
                mime, b64 = _encode_image_for_vlm(img, max_edge_px=edge_px)
                parts.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b64}"}}
                )
            user_content = parts

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": VLM_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
        used_vision = bool(image_paths)
        for _attempt in range(3):
            try:
                text = await self.ai.chat(messages, temperature=0)
            except Exception:
                # اگر مدل vision نباشد و تصویر رد شود، بلافاصله روی متن خالص fallback می‌کنیم
                if used_vision:
                    used_vision = False
                    messages = [
                        {"role": "system", "content": VLM_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ]
                    continue
                return None
            try:
                parsed = SafeProductExtraction.model_validate(_defensive_parse(text))
                return _guard_vlm_volume_price(
                    parsed, f"{caption_text or ''}\n{video_transcript or ''}"
                )
            except (ValidationError, ValueError) as e:
                messages.append(
                    {
                        "role": "user",
                        "content": VLM_RETRY_PROMPT.format(reason=format_vlm_retry_reason(e)),
                    }
                )
        return None

    async def _vlm_extract_safe(
        self, caption_text: str, image_paths: list[Path] | None = None
    ) -> SafeProductExtraction | None:
        """مغزِ هوشمند (Qwen محلی/BoxAPI) — با مسیرِ فرار: هر شکست یا امتناع → None ← regex ادامه می‌دهد."""
        res = await self._vlm_extract_raw(caption_text, image_paths=image_paths)
        return res if (res is not None and res.extraction_successful) else None


# ── کمکی‌ها ─────────────────────────────────────────────────────────────────────

_SHOP_ORDER_CUE_RE = re.compile(
    r"(?:همه\s+محصولات\s+موجود|محصولات\s+موجود|موجود\s+هست|ثبت\s+سفارش|سفارش\s+دایرکت|قیمت\s+و\s+موجودی)"
)


def has_explicit_shop_cue(caption: str) -> bool:
    """آیا نشانه‌ی فروش/محصولِ قطعی در متن وجود دارد؟ (برند، واژه‌ی کالا یا دستورِ موجودی/سفارش)."""
    if find_brand(caption) or find_product_name(caption):
        return True
    folded = _fold_fa((caption or "").replace("\u200c", " "))
    return bool(_SHOP_ORDER_CUE_RE.search(folded))


def _mask_lip_care_modifiers(folded_text: str) -> str:
    """«نرم کننده لب»، «آبرسانی لب» و «لیپ بالم» مربوط به لب (آرایشی) هستند، نه مراقبت مو/پوست صورت."""
    t = re.sub(r"نرم\s*کننده\s*(?:ی\s*)?لب", "بالم لب", folded_text)
    t = re.sub(r"ابرسان(?:ی)?\s*(?:ی\s*)?لب", "بالم لب", t)
    t = re.sub(
        r"لب(?:\s*ها|\s*ات|\s*تان|اتون|تون)?(?:\s*[و‌ ]?\s*)?رو?\s*ابرسان(?:ی)?", "بالم لب", t
    )
    t = re.sub(r"لیپ\s*بالم", "بالم لب", t)
    return t


def count_category_signals(text: str) -> tuple[Counter[str], int]:
    """شمارش غیرهمپوشانِ سیگنال‌های دسته و تعداد اصطلاحات مشخصِ کالا (ضدِ دوبارشماریِ «آرایش/آرایشی»)."""
    folded = _mask_lip_care_modifiers(_fold_fa((text or "").replace("\u200c", " ")))
    all_terms = sorted(
        [(k, v, True) for k, v in CATEGORY_MAP.items()]
        + [(k, v, False) for k, v in CATEGORY_FAMILY.items()],
        key=lambda x: -len(x[0]),
    )
    occupied = [False] * len(folded)
    counts: Counter[str] = Counter()
    spec_n = 0
    for term, cat, is_spec in all_terms:
        ft = _fold_fa(term)
        for m in re.finditer(re.escape(ft), folded):
            start, end = m.span()
            if any(occupied[start:end]):
                continue
            if len(ft) <= 4:
                before = folded[start - 1] if start > 0 else " "
                after = folded[end:] if end < len(folded) else ""
                if _LETTER_RE.match(before):
                    continue
                if (
                    after
                    and _LETTER_RE.match(after)
                    and not (after[0] == "ه" and (len(after) == 1 or after[1] in "ای "))
                    and not (
                        after[0] == "ی" and (len(after) == 1 or not _LETTER_RE.match(after[1]))
                    )
                    and not (
                        len(ft) == 4
                        and after[0] in "متش"
                        and (len(after) == 1 or not _LETTER_RE.match(after[1]))
                    )
                ):
                    continue
            for idx in range(start, end):
                occupied[idx] = True
            counts[cat] += 1
            if is_spec:
                spec_n += 1
    return counts, spec_n


def count_specific_category_signals(text: str) -> Counter[str]:
    """شمارش غیرهمپوشان فقط برای واژگان صریح کاتالوگی (`CATEGORY_MAP` بدون خانواده‌های عمومی)."""
    folded = _mask_lip_care_modifiers(_fold_fa((text or "").replace("\u200c", " ")))
    all_terms = sorted(CATEGORY_MAP.items(), key=lambda x: -len(x[0]))
    occupied = [False] * len(folded)
    counts: Counter[str] = Counter()
    for term, cat in all_terms:
        ft = _fold_fa(term)
        for m in re.finditer(re.escape(ft), folded):
            start, end = m.span()
            if any(occupied[start:end]):
                continue
            if len(ft) <= 4:
                before = folded[start - 1] if start > 0 else " "
                after = folded[end:] if end < len(folded) else ""
                if _LETTER_RE.match(before):
                    continue
                if (
                    after
                    and _LETTER_RE.match(after)
                    and not (after[0] == "ه" and (len(after) == 1 or after[1] in "ای "))
                    and not (
                        after[0] == "ی" and (len(after) == 1 or not _LETTER_RE.match(after[1]))
                    )
                    and not (
                        len(ft) == 4
                        and after[0] in "متش"
                        and (len(after) == 1 or not _LETTER_RE.match(after[1]))
                    )
                ):
                    continue
            for idx in range(start, end):
                occupied[idx] = True
            counts[cat] += 1
    return counts


_PLACEHOLDER_BRANDS = frozenset(
    {
        "نامشخص",
        "ناشناخته",
        "ندارد",
        "بدون برند",
        "متفرقه",
        "سایر",
        "other",
        "unknown",
        "none",
        "null",
        "n/a",
        "-",
        "—",
    }
)
_PLACEHOLDER_NAMES = frozenset(
    {
        "محصولات آرایشی",
        "محصولات ارایشی",
        "محصولات پوستی",
        "محصولات بهداشتی",
        "لوازم آرایشی",
        "لوازم ارایشی",
        "لوازم بهداشتی",
        "محصول آرایشی",
        "محصول پوستی",
        "محصول نامشخص",
        "نامشخص",
        "بدون نام",
        "محصول بدون عنوان",
        "محصول",
        "کالا",
    }
)


def _clean_vlm_brand(brand: str | None) -> str | None:
    if not brand:
        return None
    b = " ".join(str(brand).split()).strip()
    if not b or _fold_fa(b) in _PLACEHOLDER_BRANDS:
        return None
    return canonical_brand(b) or b


def choose_hybrid_brand(vlm_brand: str | None, offline_brand: str | None) -> str | None:
    """ترکیب برند: تطابق قطعی کپشن محفوظ می‌ماند و VLM فقط وقتی آفلاین خالی است (عکس/برند جدید) تکمیل می‌کند."""
    v_clean = _clean_vlm_brand(vlm_brand)
    o_clean = (canonical_brand(offline_brand) or offline_brand) if offline_brand else None
    if o_clean:
        if v_clean and _fold_fa(v_clean) == _fold_fa(o_clean):
            return canonical_brand(v_clean) or o_clean
        return o_clean
    return v_clean


_STORE_INTRO_CUE_RE = re.compile(
    r"(?:پیج(?:م|مون)?|فروشگاه|خوش\s*اومدید|همراه\s*شماییم|همه[‌ ]?چی\s+برای|انواع\s+محصولات|"
    r"بخشی\s+از\s+محصولات|از\s+[^\n.]{2,32}\s+تا\s+[^\n.]{2,32})"
)


def body_is_balanced_mixed(caption: str) -> bool:
    """آیا بدنه‌ی اصلی معرفی کلی پیج/فروشگاه مختلط است یا کل کپشن بین آرایشی و پوستی متعادل است؟"""
    body = re.sub(r"#\S+", " ", caption or "")
    bc, bspec = count_category_signals(body)
    if not (
        bspec == 0
        and not find_brand(body)
        and bc.get("makeup", 0) > 0
        and bc.get("skincare", 0) > 0
        and bc.get("makeup", 0) == bc.get("skincare", 0)
    ):
        return False
    body_folded = _fold_fa(body.replace("\u200c", " "))
    if _STORE_INTRO_CUE_RE.search(body_folded):
        return True
    full_counts, _ = count_category_signals(caption)
    ranked = full_counts.most_common()
    return len(ranked) < 2 or ranked[0][1] == ranked[1][1]


def should_override_vlm_abstention(caption: str, offline_category: str | None) -> bool:
    """چه زمانی امتناع VLM را به‌نفع کاتالوگ/اکثریت سیگنال کنار می‌گذاریم؟

    - اگر بدنه معرفی متعادلِ پیجِ مختلط است (بدون برند و بدون نام کالا) → امتناع VLM محترم است.
    - اگر دسته‌ی آفلاین دارد و (نشانه‌ی صریح فروش/محصول/برند یا ≥۱ اصطلاح خاص یا ≥۲ سیگنالِ دسته) موجود است → نجات بده.
    - اگر فقط ۱ هشتگ پراکنده روی پست طنز/حمایتی آمده → امتناع VLM محترم است.
    """
    if not offline_category:
        return False
    counts, spec_n = count_category_signals(caption)
    if body_is_balanced_mixed(caption) and spec_n == 0 and not find_brand(caption):
        return False
    return has_explicit_shop_cue(caption) or spec_n >= 1 or counts.get(offline_category, 0) >= 2


def choose_hybrid_category(
    caption: str,
    vlm_category: str | None,
    offline_category: str | None,
    *,
    vlm_has_specific: bool,
    vlm_term_matches_cat: bool = False,
    price: int | None = None,
    has_vlm_multimodal_evidence: bool = False,
) -> str | None:
    """داوری نهایی دسته در پایپ‌لاین ترکیبی: شواهد صریح کاتالوگی + اکثریت غیرهمپوشان vs VLM معنایی/تصویری."""
    if not vlm_category:
        return offline_category
    counts, spec_n = count_category_signals(caption)
    spec_counts = count_specific_category_signals(caption)
    if offline_category is None:
        if is_non_product_post(caption, has_price=bool(price)) or body_is_balanced_mixed(caption):
            return None
        if not vlm_has_specific:
            ranked = counts.most_common()
            if (
                spec_n == 0
                and not find_brand(caption)
                and len(ranked) >= 2
                and ranked[0][1] == ranked[1][1]
            ):
                return None
        return vlm_category

    if vlm_category != offline_category:
        if has_vlm_multimodal_evidence:
            return vlm_category
        # ۱) اگر کپشن واژه‌ی صریحِ کاتالوگی (`CATEGORY_MAP` مثل مام قارچی/داو/اتومو) برای دسته‌ی آفلاین دارد
        #    بیش از دسته‌ی VLM، واژگان صریح کاتالوگی برنده است.
        if spec_counts.get(offline_category, 0) > spec_counts.get(vlm_category, 0):
            return offline_category
        # ۲) اگر اکثریت سیگنال‌های غیرهمپوشانِ کپشن به نفع آفلاین است و VLM فقط برداشت عمومی داشته
        #    (نه کشفِ کالای مشخصِ هم‌دسته از عکس/ویدیو)، اکثریتِ کپشن برنده است.
        if counts.get(offline_category, 0) > counts.get(vlm_category, 0) and not vlm_has_specific:
            return offline_category
        if (
            not vlm_term_matches_cat
            and counts.get(offline_category, 0) >= 2
            and counts.get(vlm_category, 0) <= 1
            and counts.get(offline_category, 0) > counts.get(vlm_category, 0)
        ):
            return offline_category
    return vlm_category


def clean_product_name(
    name: str | None,
    *,
    brand: str | None = None,
    colors: list[str] | tuple[str, ...] = (),
    shades: list[str] | tuple[str, ...] = (),
) -> str | None:
    """جداسازی تمیز نام محصول از برند، شماره شید و رنگِ تکراری (پاسداشت استاندارد کاتالوگی)."""
    if not name or not name.strip():
        return name
    cleaned = " ".join(name.split()).strip(" -–—|/،")
    # حذف عبارات صریح کد/شماره شید اگر در فیلد shades ثبت شده‌اند
    for sh in shades:
        s_val = str(sh or "").strip()
        if not s_val:
            continue
        cleaned = re.sub(
            rf"(?:کد|شماره|شید|code|shade|no\.?)\s*{re.escape(s_val)}\b",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(rf"(?<!\w){re.escape(s_val)}(?!\w)", " ", cleaned, flags=re.IGNORECASE)

    # حذف برند تکراری (همهٔ املاها و نام‌های هم‌ارز برند) از داخل نام محصول بدون خالی‌شدن نام
    if brand:
        canon = canonical_brand(brand) or brand.strip()
        alias_hits = [al for al, tgt in BRAND_ALIASES.items() if tgt == canon]
        brand_hits = [b for b in BRANDS if (canonical_brand(b) or b) == canon]
        brand_variants = list(
            dict.fromkeys([brand.strip(), canon, brand.replace(" ", ""), *alias_hits, *brand_hits])
        )
        for bv in sorted([b for b in brand_variants if b], key=len, reverse=True):
            cand = re.sub(rf"(?<!\w){re.escape(bv)}(?!\w)", " ", cleaned, flags=re.IGNORECASE)
            cand = " ".join(cand.split()).strip(" -–—|/،")
            if cand and len(cand) >= 2:
                # اگر با حذف واژه‌ی هم‌نامِ برند/محصول دیگر هیچ نام محصولی نماند یا صرفاً نام برندِ دیگری بماند، حذف نکن
                if (find_product_name(cleaned) is not None and find_product_name(cand) is None) or (
                    find_brand(cand) is not None and find_product_name(cand) is None
                ):
                    continue
                cleaned = cand

    # حذف رنگ تکراری انتهایی در صورتی که به فیلد colors منتقل شده و نام محصول هنوز کامل است
    for col in colors:
        c_val = str(col or "").strip()
        if not c_val:
            continue
        cand = re.sub(rf"(?<!\w){re.escape(c_val)}(?!\w)", " ", cleaned)
        cand = " ".join(cand.split()).strip(" -–—|/،")
        if cand and len(cand) >= 3:
            cleaned = cand

    cleaned = " ".join(cleaned.split()).strip(" -–—|/،")
    return cleaned or name.strip()


def prefer_product_name(
    vlm_name: str | None,
    offline_name: str | None,
    caption: str = "",
    *,
    final_category: str | None = None,
    has_vlm_multimodal: bool = False,
) -> str | None:
    """نگهداشتِ نام کاتالوگی و سریِ لاتینِ محصول (ضد حذفِ نام‌هایی مثل Rose Done یا انحراف VLM از واژگان صریح)."""
    series = find_latin_series(caption)
    v_clean = " ".join(str(vlm_name or "").split()).strip()
    if _fold_fa(v_clean) in _PLACEHOLDER_NAMES:
        v_clean = ""
    if not v_clean:
        return offline_name or (f"محصول {series}" if series else None)

    explicit_term = find_product_name(caption)
    explicit_cat = find_product_category(caption) if explicit_term else None
    if has_vlm_multimodal:
        base = v_clean
    elif offline_name and explicit_term:
        brand_for_cmp = find_brand(caption) or find_brand(v_clean)
        v_core = clean_product_name(v_clean, brand=brand_for_cmp) or v_clean
        if series:
            v_core = re.sub(re.escape(series), " ", v_core, flags=re.IGNORECASE)
            v_core = " ".join(v_core.split()).strip()
        vc_comp = "".join(_fold_fa(v_core.replace("\u200c", " ")).split())
        et_comp = "".join(_fold_fa(explicit_term.replace("\u200c", " ")).split())
        is_trivial_variant = bool(
            vc_comp
            and et_comp
            and (
                vc_comp == et_comp
                or any(vc_comp == f"{et_comp}{suf}" for suf in ("هایی", "های", "ها", "ای"))
            )
        )
        v_term = find_product_name(v_clean)
        caption_mismatch_cat = bool(
            final_category
            and explicit_cat
            and explicit_cat != final_category
            and (
                (find_product_category(v_clean) == final_category)
                or re.search(r"[A-Za-z\u0621-\u06cc]{3,}", v_clean)
            )
        )
        if not caption_mismatch_cat and (
            is_trivial_variant
            or (v_term is None and not re.search(r"[A-Za-z0-9]{2,}", v_clean))
            or (
                v_term is not None
                and _fold_fa(v_term) != _fold_fa(explicit_term)
                and _fold_fa(explicit_term) not in _fold_fa(v_clean)
                and _fold_fa(v_term) not in _fold_fa(explicit_term)
            )
            or (len(offline_name) > len(v_clean) and _fold_fa(v_clean) in _fold_fa(offline_name))
        ):
            base = offline_name
        else:
            base = v_clean
    elif (
        offline_name
        and find_product_name(v_clean) is None
        and not re.search(r"[A-Za-z0-9]{2,}", v_clean)
    ):
        base = offline_name
    else:
        base = v_clean

    if series and series.lower() not in base.lower():
        return f"{base} {series}"
    return base


_GENERIC_PRODUCT_HEAD_SET = frozenset(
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
        "محصول",
        "کالا",
    }
)


def _norm_prod_dict(
    p: dict[str, Any],
    *,
    default_category: str | None = None,
    default_brand: str | None = None,
) -> dict[str, Any] | None:
    raw_name = str(p.get("product_name") or p.get("name_fa") or "").strip()
    if _fold_fa(raw_name) in _PLACEHOLDER_NAMES:
        raw_name = ""
    raw_brand = _clean_vlm_brand(p.get("brand")) or default_brand
    colors = list(dict.fromkeys([str(x) for x in (p.get("colors") or []) if x]))
    shades = list(dict.fromkeys([str(x) for x in (p.get("shades") or []) if x]))
    sizes = list(dict.fromkeys([str(x) for x in (p.get("sizes") or []) if x]))
    cleaned = clean_product_name(
        raw_name or None,
        brand=raw_brand,
        colors=colors,
        shades=shades,
    )
    if not (cleaned or raw_brand or p.get("price_toman")):
        return None
    return {
        **p,
        "product_name": cleaned,
        "name_fa": cleaned,
        "brand": canonical_brand(raw_brand) or raw_brand if raw_brand else None,
        "category": p.get("category") or default_category,
        "colors": colors,
        "shades": shades,
        "sizes": sizes,
    }


def _prod_tokens(name: str | None) -> set[str]:
    stop = {"و", "با", "یا", "در", "برای", "از"}
    folded = _fold_fa((name or "").replace("\u200c", " "))
    return {w for w in folded.split() if w and w not in stop}


def _same_subproduct(a: dict[str, Any], b: dict[str, Any], *, same_brand_pack: bool) -> bool:
    na = str(a.get("product_name") or a.get("name_fa") or "").strip()
    nb = str(b.get("product_name") or b.get("name_fa") or "").strip()
    ta, tb = _prod_tokens(na), _prod_tokens(nb)
    fa = "".join(_fold_fa(na.replace("\u200c", " ")).split())
    fb = "".join(_fold_fa(nb.replace("\u200c", " ")).split())
    if ta and tb:
        # اگر یک نام اختصاصی چندکلمه‌ای است (مثل «عطر RUBRA») با نام صرفاً عمومیِ تک‌کلمه‌ای («عطر») قاطی نشود
        if same_brand_pack and len(ta) >= 2 and _fold_fa(nb).strip() in _GENERIC_PRODUCT_HEAD_SET:
            return False
        if len(ta & tb) / len(ta) >= 0.5:
            return True
        if len(ta & tb) / len(tb) >= 0.5:
            return True
    if fa and fb and (fa in fb or (fb in fa and (not same_brand_pack or len(fb) >= 4))):
        return True
    if not same_brand_pack and a.get("brand") and b.get("brand"):
        ba = "".join(_fold_fa(str(a["brand"])).split())
        bb = "".join(_fold_fa(str(b["brand"])).split())
        if ba and bb and (ba == bb or ba in bb or bb in ba):
            return True
    return False


def _is_generic_or_redundant_vlm_item(
    v: dict[str, Any],
    existing: list[dict[str, Any]],
) -> bool:
    vn = str(v.get("product_name") or v.get("name_fa") or "").strip()
    if not vn:
        return True
    vf = _fold_fa(vn.replace("\u200c", " ")).strip()
    if vf in _GENERIC_PRODUCT_HEAD_SET and not v.get("price_toman"):
        return True
    vtoks = _prod_tokens(vn)
    for ex in existing:
        en = str(ex.get("product_name") or ex.get("name_fa") or "").strip()
        etoks = _prod_tokens(en)
        if vtoks and etoks and (vtoks <= etoks or etoks <= vtoks):
            return True
    return False


def hybrid_fuse_products(
    offline_products: list[dict[str, Any]],
    vlm_products: list[dict[str, Any]],
    *,
    top_category: str | None = None,
    top_brand: str | None = None,
    has_vlm_multimodal_slide: bool = False,
) -> list[dict[str, Any]]:
    """ترکیب هوشمند فهرست محصولات چندمحصوله (منبع واحد بین بنچ‌مارک و پایپ‌لاین تولید).

    - اگر اسلایدهای کاروسل/ویدیو محصولات واقعی جدیدی با قیمت آورده‌اند (`has_vlm_multimodal_slide`),
      فهرستِ چندوجهیِ VLM جایگزینِ واژه‌های معرفی کپشن می‌شود.
    - اگر موتور قطعی ≥۲ محصول واقعی از ساختار کپشن (کالکشن/جفت‌محصول/شماره‌گذاری) استخراج کرده است،
      تک‌تک آن‌ها حفظ می‌شوند، با قیمت/رنگ/شید/برند VLM غنی می‌گردند، و مواردِ جنریکِ ناقص VLM
      هرگز فهرست کامل کپشن را سرنگون نمی‌کنند.
    """
    o_norm = [
        x
        for p in offline_products
        if isinstance(p, dict)
        and (x := _norm_prod_dict(p, default_category=top_category, default_brand=top_brand))
        is not None
    ]
    v_norm = [
        x
        for p in vlm_products
        if isinstance(p, dict)
        and (x := _norm_prod_dict(p, default_category=top_category, default_brand=top_brand))
        is not None
    ]
    if has_vlm_multimodal_slide and len(v_norm) >= 2:
        return v_norm

    if len(o_norm) >= 2:
        if not v_norm:
            return o_norm
        distinct_brands = {
            str(o.get("brand") or "").strip().lower() for o in o_norm if o.get("brand")
        }
        same_brand_pack = len(distinct_brands) <= 1
        used_v: set[int] = set()
        merged: list[dict[str, Any]] = []
        for o in o_norm:
            matched_idx: int | None = None
            for vi, v in enumerate(v_norm):
                if vi in used_v:
                    continue
                if _same_subproduct(o, v, same_brand_pack=same_brand_pack):
                    matched_idx = vi
                    break
            if matched_idx is None:
                merged.append(o)
                continue
            used_v.add(matched_idx)
            v = v_norm[matched_idx]
            o_name = str(o.get("product_name") or "").strip()
            v_name = str(v.get("product_name") or "").strip()
            o_toks, v_toks = _prod_tokens(o_name), _prod_tokens(v_name)
            chosen_name = (
                v_name
                if (v_name and len(v_name) > len(o_name) and o_toks and o_toks <= v_toks)
                else (o_name or v_name)
            )
            o_stock = str(o.get("stock_state") or "unknown")
            v_stock = str(v.get("stock_state") or "unknown")
            price = o.get("price_toman") or v.get("price_toman")
            stock = (
                "in_stock"
                if price and o_stock == "unknown"
                else (v_stock if o_stock == "unknown" and v_stock != "unknown" else o_stock)
            )
            merged.append(
                {
                    **o,
                    "product_name": chosen_name or None,
                    "name_fa": chosen_name or None,
                    "brand": o.get("brand") or v.get("brand"),
                    "category": o.get("category") or v.get("category") or top_category,
                    "price_toman": price,
                    "old_price_toman": o.get("old_price_toman") or v.get("old_price_toman"),
                    "colors": list(
                        dict.fromkeys([*(o.get("colors") or []), *(v.get("colors") or [])])
                    ),
                    "shades": list(
                        dict.fromkeys([*(o.get("shades") or []), *(v.get("shades") or [])])
                    ),
                    "sizes": list(
                        dict.fromkeys([*(o.get("sizes") or []), *(v.get("sizes") or [])])
                    ),
                    "volume_ml": o.get("volume_ml") or v.get("volume_ml"),
                    "spf": o.get("spf") or v.get("spf"),
                    "stock_state": stock,
                }
            )
        # فقط وقتی VLM محصول جدید واقعی کشف کرده (دارای قیمت یا تعدادی بیش از آفلاین بدون تکرار جنریک) اضافه کن
        for vi, v in enumerate(v_norm):
            if vi in used_v:
                continue
            if _is_generic_or_redundant_vlm_item(v, merged):
                continue
            if v.get("price_toman") or len(v_norm) > len(o_norm):
                merged.append(v)
        return merged

    if len(v_norm) >= 2:
        deduped: list[dict[str, Any]] = []
        seen_sigs: set[tuple[str, str, tuple[str, ...]]] = set()
        for v in v_norm:
            sig = (
                "".join(_fold_fa(str(v.get("product_name") or "")).split()),
                "".join(_fold_fa(str(v.get("brand") or "")).split()),
                tuple(sorted(str(x) for x in (v.get("shades") or []))),
            )
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                deduped.append(v)
        return deduped
    return []


def hybrid_fuse_dict(
    caption: str,
    offline_pred: dict[str, Any],
    vlm_pred: dict[str, Any] | None,
) -> dict[str, Any]:
    """ترکیبِ تولیدیِ Regex قطعی + VLM معنایی (منبع واحدِ truth بین pipeline و بنچ‌مارک).

    - شکستِ فنیِ VLM → برگشت کامل به آفلاین (ایزولاسیون خرابی).
    - امتناعِ آگاهانه‌ی VLM: با `should_override_vlm_abstention` سنجیده می‌شود
      (پست‌های طنز/حمایتی/معرفیِ متعادل پیج پاک می‌شوند، ولی ریلز/پست واقعی با ≥۲ سیگنالِ
      غالب یا نشانه‌ی فروش نجات پیدا می‌کند).
    - موفقیتِ VLM: قیمتِ پرتوانِ regex + داوری اکثریت و کاتالوگِ صریح + حفظ نام/برند کاتالوگی و سری لاتین.
    """
    if vlm_pred is None or vlm_pred.get("failed") or vlm_pred.get("category") == "__VLM_FAILED__":
        return offline_pred

    if vlm_pred.get("abstained"):
        if should_override_vlm_abstention(caption, offline_pred.get("category")):
            return offline_pred
        return vlm_pred

    o_price = offline_pred.get("price_toman")
    o_conf = float(offline_pred.get("confidence") or 0.0)
    price = o_price if (o_price and o_conf >= 0.8) else (vlm_pred.get("price_toman") or o_price)
    o_stock = str(offline_pred.get("stock_state") or "unknown")
    v_stock = str(vlm_pred.get("stock_state") or "unknown")
    if o_stock == "out_of_stock" or v_stock == "out_of_stock":
        stock = "out_of_stock"
    elif o_stock == "on_request":
        stock = "on_request"
    elif price:
        stock = "in_stock"
    elif v_stock != "unknown":
        stock = v_stock
    elif o_stock != "unknown":
        stock = o_stock
    else:
        stock = "unknown"
    v_prods_real = [
        p
        for p in (vlm_pred.get("products") or [])
        if isinstance(p, dict)
        and (
            p.get("name_fa")
            or p.get("product_name")
            or p.get("brand")
            or p.get("price_toman")
            or p.get("category")
        )
    ]
    v_brand_clean = _clean_vlm_brand(vlm_pred.get("brand"))
    v_name_clean = " ".join(str(vlm_pred.get("product_name") or "").split()).strip()
    if _fold_fa(v_name_clean) in _PLACEHOLDER_NAMES:
        v_name_clean = ""

    def _item_has_spec(item: dict[str, Any]) -> bool:
        nm = " ".join(str(item.get("name_fa") or item.get("product_name") or "").split()).strip()
        if _fold_fa(nm) in _PLACEHOLDER_NAMES:
            nm = ""
        return bool(
            _clean_vlm_brand(item.get("brand"))
            or item.get("price_toman")
            or (nm and (find_product_name(nm) is not None or re.search(r"[A-Za-z0-9]{2,}", nm)))
        )

    vlm_has_spec = bool(
        v_brand_clean
        or any(_item_has_spec(p) for p in v_prods_real)
        or (
            v_name_clean
            and (
                find_product_name(v_name_clean) is not None
                or re.search(r"[A-Za-z0-9]{2,}", v_name_clean)
            )
        )
    )
    vlm_term_cat = find_product_category(v_name_clean) if v_name_clean else None
    v_prod_cats = [str(p["category"]) for p in v_prods_real if p.get("category")]
    v_dom_cat = Counter(v_prod_cats).most_common(1)[0][0] if v_prod_cats else None
    has_vlm_multimodal_slide = bool(
        len(v_prods_real) >= 2
        and (vlm_pred.get("price_toman") or any(p.get("price_toman") for p in v_prods_real))
        and not (o_price and o_conf >= 0.8)
    )
    has_vlm_multimodal = bool(has_vlm_multimodal_slide and v_dom_cat == vlm_pred.get("category"))
    category = choose_hybrid_category(
        caption,
        vlm_pred.get("category"),
        offline_pred.get("category"),
        vlm_has_specific=vlm_has_spec,
        vlm_term_matches_cat=bool(
            vlm_pred.get("category") and vlm_term_cat == vlm_pred.get("category")
        ),
        price=price,
        has_vlm_multimodal_evidence=has_vlm_multimodal,
    )
    fused_brand = choose_hybrid_brand(vlm_pred.get("brand"), offline_pred.get("brand"))
    fused_colors = list(
        dict.fromkeys(
            [
                *(vlm_pred.get("colors") or []),
                *(c for p in v_prods_real for c in (p.get("colors") or [])),
                *(offline_pred.get("colors") or []),
            ]
        )
    )
    fused_shades = list(
        dict.fromkeys(
            [
                *(vlm_pred.get("shades") or []),
                *(s for p in v_prods_real for s in (p.get("shades") or [])),
                *(offline_pred.get("shades") or []),
            ]
        )
    )
    raw_fused_name = prefer_product_name(
        vlm_pred.get("product_name"),
        offline_pred.get("product_name"),
        caption,
        final_category=category,
        has_vlm_multimodal=has_vlm_multimodal_slide,
    )
    fused_products = hybrid_fuse_products(
        offline_pred.get("products") or [],
        v_prods_real,
        top_category=category,
        top_brand=fused_brand,
        has_vlm_multimodal_slide=has_vlm_multimodal_slide,
    )
    return {
        "id": vlm_pred.get("id") or offline_pred.get("id"),
        "price_toman": price,
        "old_price_toman": offline_pred.get("old_price_toman") or vlm_pred.get("old_price_toman"),
        "category": category,
        "product_name": clean_product_name(
            raw_fused_name,
            brand=fused_brand,
            colors=fused_colors,
            shades=fused_shades,
        ),
        "brand": fused_brand,
        "colors": fused_colors,
        "shades": fused_shades,
        "sizes": list(
            dict.fromkeys(
                [
                    *(vlm_pred.get("sizes") or []),
                    *(sz for p in v_prods_real for sz in (p.get("sizes") or [])),
                    *(offline_pred.get("sizes") or []),
                ]
            )
        ),
        "stock_state": stock,
        "confidence": max(float(vlm_pred.get("confidence") or 0.0), o_conf),
        "method": "hybrid",
        "abstained": False,
        "products": fused_products,
    }


def build_canonical_key(
    *,
    brand: str | None,
    product_name: str | None,
    category: str | None,
) -> str | None:
    """کلید تفکیک و یکتاسازی موجودیت محصول (M1 Entity Resolution) درون هر پیج.

    فقط وقتی هم نام محصول مشخص و هم برند (یا دسته‌بندی مشخص + نام) داریم ساخته می‌شود تا
    پست‌های عمومی بی‌نام هرگز اشتباه در هم ادغام نشوند.
    """
    br = _fold_fa((canonical_brand(brand) or brand or "").replace("\u200c", " ")).strip()
    pn = _fold_fa((product_name or "").replace("\u200c", " ")).strip()
    if not pn or not br:
        return None
    cat = _fold_fa(category or "").strip() or "any"
    raw_key = f"{cat}|{br}|{pn}"
    return re.sub(r"\s+", " ", raw_key)[:155]


def _defensive_parse(text: str) -> dict[str, Any]:
    """parse مقاوم: حذف `<think>`، حصارهای کد، متن اضافه، JSON شکسته."""
    return parse_json_loose(text)


def _merge_price(
    regex_price: PriceCandidate | None,
    vlm: SafeProductExtraction | None,
    on_request: bool,
) -> tuple[int | None, str, float]:
    """ترکیب قیمت regex و VLM — regex پرقدرت اولویت دارد، seller_echo همیشه برنده."""
    if regex_price is not None and regex_price.confidence >= 0.8 and regex_price.value_toman:
        # «توافقی/دایرکت» بر حدسِ بدون واحد مقدم است («حجم ۴۰۰» هرگز قیمت نیست)
        if on_request and regex_price.confidence < 0.9:
            return None, "on_request", 0.9
        return regex_price.value_toman, "caption", regex_price.confidence
    if vlm and vlm.price_toman:
        return vlm.price_toman, "vlm", max(vlm.confidence, 0.5)
    if regex_price is not None and regex_price.value_toman:
        return regex_price.value_toman, "caption", regex_price.confidence
    if on_request:
        return None, "on_request", 0.9
    return None, "none", 0.0


_PACK_UNIT_RE = re.compile(
    r"(?:(?:یه|یک|هر|۱|1)\s*)?(?P<unit>کارتون|کارتن|جین|بسته|پک|جعبه)(?:\s*(?P<count>[۰-۹0-9]+)\s*(?:عددی|تایی))?",
    re.IGNORECASE,
)
_VOL_SPEC_RE = re.compile(
    r"(?P<val>[۰-۹0-9]+(?:[./][۰-۹0-9]+)?)\s*(?P<u>mil|ml|gr|g|cc|kg|میل|میلی\s*لیتر|میلی|گرم|لیتر)\b",
    re.IGNORECASE,
)
_SPOKEN_STRIP_NUM = (
    r"(?:چهارصد|چهارده|هفتصد|هشتصد|شانزده|شونزده|پانزده|پونزده|"
    r"سیزده|دوازده|یازده|یکصد|دویست|سیصد|چارصد|پانصد|پونصد|ششصد|شیشصد|هفصد|نهصد|"
    r"بیست|پنجاه|هفتاد|هشتاد|چهل|شصت|هفده|هجده|نوزده|"
    r"چهار|چار|شیش|هفت|هشت|پنج|صد|نود|یک|یه|دو|سه|شش|نه|ده|سی|نیم)"
    r"(?![\w\u0600-\u06ff])"
)


def extract_pack_specs(text: str) -> dict[str, Any]:
    """استخراج ساخت‌یافته واحد بسته‌بندی («کارتن»، «بسته ۱۲ عددی») و حجم («۲۲۰ میل») بدون آلودگی نام محصول."""
    fa_to_en = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    norm = (text or "").translate(fa_to_en).replace("\u200c", " ")
    pack_unit: str | None = None
    pack_count: int | None = None
    m_pk = _PACK_UNIT_RE.search(norm)
    if m_pk:
        raw_u = m_pk.group("unit")
        pack_unit = "کارتن" if raw_u in ("کارتون", "کارتن") else raw_u
        if m_pk.group("count") and m_pk.group("count").isdigit():
            pack_count = int(m_pk.group("count"))
    volume_ml: int | None = None
    m_vol = _VOL_SPEC_RE.search(norm)
    if m_vol and m_vol.group("u").lower() in ("ml", "mil", "cc", "میل", "میلی", "میلی لیتر"):
        try:
            volume_ml = int(float(m_vol.group("val")))
        except ValueError:
            volume_ml = None
    return {
        "pack_unit": pack_unit,
        "pack_count": pack_count,
        "volume_ml": volume_ml,
    }


def _guard_vlm_volume_price(res: SafeProductExtraction, source_text: str) -> SafeProductExtraction:
    """جلوگیری از اشتباه‌گرفتن حجم («۲۲۰ میل») با میلیون («۲۲۰٬۰۰۰٬۰۰۰») توسط مدل بینایی."""
    fa_to_en = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    norm = (source_text or "").translate(fa_to_en).replace("\u200c", " ")
    has_million_word = bool(
        re.search(r"(?:میلیون|میلیارد|mln|\d{1,3}\s*/\s*\d{2,3})", norm, re.IGNORECASE)
    )
    if has_million_word:
        return res
    vol_nums = {
        int(float(m.group("val")))
        for m in _VOL_SPEC_RE.finditer(norm)
        if m.group("val").replace(".", "", 1).isdigit()
    }
    if res.volume_ml:
        vol_nums.add(int(res.volume_ml))

    def _is_vol_confusion(p: int | None) -> bool:
        if p is None or p < 10_000_000:
            return False
        if p % 1_000_000 == 0 and (p // 1_000_000) in vol_nums:
            return True
        return p > 50_000_000

    if _is_vol_confusion(res.price_toman):
        res.price_toman = None
        if res.stock_state == "in_stock":
            res.stock_state = "unknown"
    for item in res.products or []:
        if _is_vol_confusion(item.price_toman):
            item.price_toman = None
            if item.stock_state == "in_stock":
                item.stock_state = "unknown"
    return res


def strip_price_pack_and_volume(text: str) -> str:
    """پاک‌سازی عبارات قیمت، حجم/وزن و واحد کارتن/بسته تا نام و عنوان کاتالوگی تمیز بماند."""
    s = re.sub(r"[\u2066-\u2069\u200e\u200f]", "", text or "").replace("\u200c", " ")
    s = re.sub(
        r"^(?:سلام|درود|لطفاً|لطفا|ثبت\s*کن(?:ید)?|اضافه\s*کن(?:ید)?|وارد\s*کن(?:ید)?|بزن)\s*[:،\-]?\s*",
        "",
        s.strip(),
    )
    num_tok = rf"(?:[۰-۹0-9][\d۰-۹,./]*|{_SPOKEN_STRIP_NUM})"
    num_chain = (
        rf"{num_tok}(?:\s*(?:هزار|میلیون|میلیارد))?"
        rf"(?:(?:\s+و\s*|\s+){num_tok}(?:\s*(?:هزار|میلیون|میلیارد))?)*"
    )
    # حذف برچسب‌های قیمتی و زنجیره اعداد (مثلاً «قیمتش یک میلیون و دویست» یا «۴ میلیون و پانصد تومن»)
    s = re.sub(
        rf"(?:قیمتش?|به\s*قیمت|بها(?:ی)?|فقط|دونه\s*ای|هر\s*(?:عدد|دونه)|تکی|عمده)\s*[:=\-]?\s*"
        rf"{num_chain}(?:\s*(?:تومانی|تومنی|تومان|تومن|تومنه|ریال|ت))?",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        rf"(?<![\w\u0600-\u06ff]){num_tok}(?:\s*(?:هزار|میلیون|میلیارد))+"
        rf"(?:\s+و\s*{num_tok}(?:\s*(?:هزار|میلیون|میلیارد))?)*"
        rf"\s*(?:تومانی|تومنی|تومان|تومن|تومنه|ریال|ت)?",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        rf"(?<![\w\u0600-\u06ff]){num_chain}"
        rf"\s*(?:تومانی|تومنی|تومان|تومن|تومنه|ریال|toman|tmn|IRT|IRR)\b",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    # حذف عبارات بسته‌بندی و حجم/وزن (این‌ها در فیلدهای pack_unit و sizes/volume_ml ذخیره می‌شوند)
    s = _PACK_UNIT_RE.sub(" ", s)
    s = _VOL_SPEC_RE.sub(" ", s)
    s = re.sub(
        r"(?:^|\s)(?:موجوده|موجود\s*شد|موجود\s*است|اومده|رسیده|داریم|میشه|قیمتش?|ثبت\s*کن(?:ید)?|اضافه\s*کن(?:ید)?)(?=\s|$)",
        " ",
        s,
    )
    s = " ".join(s.split()).strip(" -–—|/،:.")
    s = re.sub(r"^(?:و\s+)+|(?:\s+و)+$", "", s).strip()
    return s


def restore_fa_surface(canonical_name: str, source_text: str) -> str:
    """بازگرداندن املای اصلی فارسی (مثل «ضد آفتاب» به‌جای «ضد افتاب» تاشده)."""
    if not canonical_name or not source_text:
        return canonical_name
    folded_src = _fold_fa(source_text.replace("\u200c", " "))
    folded_name = _fold_fa(canonical_name.replace("\u200c", " "))
    idx = folded_src.find(folded_name)
    if idx < 0:
        return canonical_name
    # برای هر واژه، اگر متن اصلی شکل غیرتاشده با «آ» یا «ئ» دارد همان را حفظ کن
    src_tokens = re.sub(r"[^\w\u0600-\u06ff]+", " ", source_text).split()
    src_by_fold = {_fold_fa(tok): tok for tok in src_tokens}
    rebuilt = [src_by_fold.get(_fold_fa(tok), tok) for tok in canonical_name.split()]
    return " ".join(rebuilt)


def build_clean_title_fa(
    *,
    pname: str | None,
    brand: str | None,
    category: str | None,
    source_text: str,
    max_len: int = 80,
) -> str:
    """ساخت عنوان تمیز کاتالوگی بدون نشت قیمت، حجم یا «یه کارتون» و با حفظ صفات محصول («کولن»، «صورتی»)."""
    clean_p = strip_price_pack_and_volume(restore_fa_surface(pname, source_text)) if pname else ""
    first_line = source_text.split("\n")[0] if source_text else ""
    stripped = strip_price_pack_and_volume(first_line)
    is_concise_line = (
        bool(stripped)
        and "\n" not in source_text.strip()
        and len(source_text) <= 100
        and "#" not in source_text
        and not any(ch in source_text for ch in ("؟", "!", "|"))
        and 2 <= len(stripped) <= 65
        and len(stripped.split()) <= 7
    )
    if is_concise_line and (
        (clean_p and _fold_fa(clean_p) in _fold_fa(stripped))
        or (brand and _fold_fa(brand) in _fold_fa(stripped))
    ):
        if brand and _fold_fa(brand) not in _fold_fa(stripped):
            return f"{stripped} {brand}".strip()[:max_len]
        return stripped[:max_len]
    if clean_p:
        if brand and _fold_fa(brand) not in _fold_fa(clean_p):
            return f"{clean_p} {brand}".strip()[:max_len]
        return clean_p.strip()[:max_len]
    if stripped and len(stripped) >= 2:
        return stripped[:max_len]
    if brand:
        return f"محصول {brand}"[:max_len]
    return "محصول اعلام‌شده"


def _derive_title(caption: str, max_len: int = 80) -> str:
    cleaned = re.sub(r"[\u2066-\u2069\u200e\u200f]", "", caption or "")
    first_line = (cleaned.split("\n")[0] or "").strip()
    first_line = re.sub(r"[#@].*?$", "", first_line).strip()
    stripped = strip_price_pack_and_volume(first_line)
    return (stripped or first_line or "محصول بدون عنوان")[:max_len]


def _fold_fa(text: str) -> str:
    """نرمال‌سازی املایی فارسی برای تطبیق: آ/أ/إ→ا، ي/ى/ئ→ی، ك→ک، ة→ه + lowercase لاتین.

    «_» هشتگ‌ها به فاصله تبدیل می‌شود («بادی_اسپلش» = «بادی اسپلش»).
    """
    return text.replace("_", " ").translate(_FOLD_TABLE).lower()


_FOLD_TABLE = str.maketrans(
    {"آ": "ا", "أ": "ا", "إ": "ا", "ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک", "ة": "ه"}
)


def _key_hits(folded: str, key: str) -> int:
    """شمارشِ کلید در متن تاشده؛ برای واژه‌های کوتاه (≤۴ حرف) مرزِ واژه الزامی است.

    «مداومه» حاوی «داو» نیست؛ «روتینت» حاوی «تینت» نیست؛ «کرمهای» حاوی «کرم» هست.
    """
    if len(key) > 4:
        return folded.count(key)
    n = 0
    for m in re.finditer(re.escape(key), folded):
        before = folded[m.start() - 1] if m.start() > 0 else " "
        after = folded[m.end() :] if m.end() < len(folded) else ""
        if _LETTER_RE.match(before):
            continue
        if (
            after
            and _LETTER_RE.match(after)
            and not (after[0] == "ه" and (len(after) == 1 or after[1] in "ای "))
            and not (after[0] == "ی" and (len(after) == 1 or not _LETTER_RE.match(after[1])))
            and not (
                len(key) == 4
                and after[0] in "متش"
                and (len(after) == 1 or not _LETTER_RE.match(after[1]))
            )
        ):
            continue
        n += 1
    return n


_LETTER_RE = re.compile(r"[A-Za-z\u0621-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u06c0-\u06d3]")

_HOWTO_USAGE_RE = re.compile(
    r"(?:نحوه\s*استفاده|طریقه\s*مصرف|می\s*[‌ ]?تونید\s*از|میتونید\s*از|بعد\s*از\s*خشک\s*شدن|قبل\s*از\s*استفاده|گره[‌ ]?های\s*مو\s*رو\s*باز)"
)
_NON_PRODUCT_PROMO_RE = re.compile(
    r"(?:گیفت\s*کارت|کارت\s*هدیه|مسابقه\s*عکاسی|رمز\b.{0,28}پیدا\s*کن)"
)
_COLL_ITEM_HEAD_RE = re.compile(
    r"^\s*([A-Z][A-Z0-9\s\-']{1,24})(?:\s*\|\s*(?:مردانه|زنانه|یونیسکس))?\s*$"
)
_COLL_BANNER_RE = re.compile(
    r"\b(?:COLLECTION|BLACK\s+FRIDAY|SPF|POV|OFF|SALE|VIP|DM|REDIVINE|ECLIPSE|ANTEROS)\b"
)


def is_non_product_post(caption: str | None, *, has_price: bool = False) -> bool:
    """تشخیص پست‌های غیرمحصولی: قرعه‌کشی گیفت‌کارت/مسابقه عکاسی، حمایت از آنلاین‌شاپ، معرفی عمومی پیج."""
    if not caption or has_price:
        return False
    folded = _fold_fa(caption.replace("\u200c", " "))
    if _NON_PRODUCT_PROMO_RE.search(folded):
        return True
    body = re.sub(r"#\S+", " ", caption)
    body_folded = _fold_fa(body.replace("\u200c", " "))
    has_body_entity = bool(find_brand(body) or find_product_name(body))
    if not has_body_entity:
        if body_is_balanced_mixed(caption):
            return True
        if re.search(
            r"(?:حمایت\s*(?:کوچیک|کنید)|دیده\s*شدن\s*(?:یه|یک)?\s*پیج|پیازای\s*خیانت|زشت\s*و\s*بد\s*بو)",
            body_folded,
        ) and not _SHOP_ORDER_CUE_RE.search(body_folded):
            return True
        if re.search(r"پوست\s+این\s+دخترا|عشق\s*ابدی", folded):
            return True
        bc, bspec = count_category_signals(body)
        if (
            bspec == 0
            and bc.get("makeup", 0) >= 1
            and bc.get("skincare", 0) >= 1
            and _STORE_INTRO_CUE_RE.search(body_folded)
        ):
            return True
        if re.search(
            r"(?:مجموعه[‌ ]?ای\s*از\s*محصولات|انواع\s*محصولات|از\s*صفر\s*تا\s*صد|لازم\s*نیست\s*راهی)",
            body_folded,
        ) and not _SHOP_ORDER_CUE_RE.search(body_folded):
            return True
    return False


def _split_collection_blocks(caption_text: str) -> list[dict[str, Any]]:
    """تفکیک کالکشن‌های چندآیتمی با سرخط لاتینِ محصول (مثل ۴ یا ۶ عطر یک کالکشن)."""
    lines = (caption_text or "").splitlines()
    if not lines:
        return []
    folded = _fold_fa(caption_text.replace("\u200c", " "))
    if not any(w in folded for w in ("عطر", "ادکلن", "کالکشن", "collection", "رایحه", "پالت")):
        return []
    headers: list[tuple[int, str]] = []
    for idx, ln in enumerate(lines):
        m = _COLL_ITEM_HEAD_RE.match(ln.strip())
        if not m:
            continue
        title = " ".join(m.group(1).split())
        if len(title) < 3 or _COLL_BANNER_RE.search(title):
            continue
        headers.append((idx, title))
    if len(headers) < 2:
        return []
    parent_brand = find_brand(caption_text)
    parent_cat = _guess_category(caption_text) or find_product_category(caption_text) or "perfume"
    noun = "عطر" if parent_cat == "perfume" else (find_product_name(caption_text) or "")
    out: list[dict[str, Any]] = []
    for i, (start_idx, title) in enumerate(headers):
        end_idx = headers[i + 1][0] if i + 1 < len(headers) else len(lines)
        block = "\n".join(lines[start_idx:end_idx]).strip()
        sig = ExtractionPipeline.extract_signals_fa(block)
        sig["category"] = sig["category"] or parent_cat
        sig["brand"] = sig["brand"] or parent_brand
        sig["product_name"] = f"{noun} {title}".strip() if noun else title
        sig["span"] = block[:200]
        out.append(sig)
    return out


def _split_paired_variants(caption_text: str) -> list[dict[str, Any]]:
    """تفکیک جفت‌محصول‌های آرایشی مثل «رژ لب‌های جامد و مایع» با خطوط شیدِ مجزا."""
    t = caption_text or ""
    folded = _fold_fa(t.replace("\u200c", " "))
    if not re.search(r"رژ\s*لب\s*های\s*جامد\s*و\s*مایع", folded):
        return []
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    parent_brand = find_brand(t)
    matched: list[tuple[str, str]] = []
    for ln in lines:
        lf = _fold_fa(ln.replace("\u200c", " "))
        if re.match(r"^(?:ماتیکی|جامد)\b", lf):
            matched.append(("رژ لب جامد", ln))
        elif re.match(r"^مایع\b", lf):
            matched.append(("رژ لب مایع", ln))
    if len(matched) < 2:
        return []
    out: list[dict[str, Any]] = []
    for name, ln in matched:
        # افزودن لنگر آرایشی تا شیدهای سطر («ماتیکی ۲۱۵» / «مایع ۲۴ ساعته ... ۳۱۰») دقیق استخراج شوند
        sig = ExtractionPipeline.extract_signals_fa(f"{name} {ln}")
        sig["category"] = "makeup"
        sig["brand"] = sig["brand"] or parent_brand
        sig["product_name"] = name
        sig["span"] = ln[:200]
        out.append(sig)
    return out


def _guess_category(text: str) -> str | None:
    """دسته‌یابی دو لایه: محصول/برند مشخص (بدنه سپس هشتگ) ← خانواده‌ی غالبِ غیرهمپوشان.

    اگر بدنه‌ی متن (بدون هشتگ) پستِ غیرمحصولی یا دارای خانواده‌ی متضاد است، هشتگِ پراکنده
    دسته را تحمیل نمی‌کند.
    """
    if is_non_product_post(text):
        return None
    body = re.sub(r"#\S+", " ", text or "")
    folded_body = _mask_lip_care_modifiers(_fold_fa(body.replace("\u200c", " ")))
    for fa, en in sorted(CATEGORY_MAP.items(), key=lambda kv: -len(kv[0])):
        if _key_hits(folded_body, _fold_fa(fa)):
            return en
    body_counts, _ = count_category_signals(body)
    folded_full = _mask_lip_care_modifiers(_fold_fa((text or "").replace("\u200c", " ")))
    if not body_counts:
        for fa, en in sorted(CATEGORY_MAP.items(), key=lambda kv: -len(kv[0])):
            if _key_hits(folded_full, _fold_fa(fa)):
                return en
    counts, _ = count_category_signals(text)
    if not counts:
        return None
    ranked = counts.most_common()
    if len(ranked) >= 2 and ranked[0][1] == ranked[1][1]:
        return None  # خانواده‌های هم‌سطح — «آرایشی و پوستی» — بدون غالب
    return ranked[0][0]
