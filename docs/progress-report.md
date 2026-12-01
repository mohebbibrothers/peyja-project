# 📊 گزارش وضعیت پروژه «پیجا» + نقشه‌ی راه گام‌به‌گام

**تاریخ:** ۱۵ نوامبر ۲۰۲۶ · **وضعیت:** `v0.9.8-sota` — تحلیل کامل لاگ‌های زندهٔ `0430a24` + **خودکارسازی یک‌دستوری cPanel از هر مسیر (حتی `~` با شیم خودکار `~/bin/peyja` و `~/.local/bin/peyja` + بازاجرای ایمن `cpanel-sync.sh`) + ارتقای `stock_accuracy` روی `dev` به `96.97%` (`32/33`, رفع `gold-009`) + سخت‌سازی اعتبارسنجی A2A سمت ۴ (`400 invalid_params` به‌جای `500` + ممیزی `accept_quote`) + ادغام چندمحصوله‌ایِ بدون افت (`hybrid_fuse_products`) + ۱۶ اسلاید با تله‌متری `images_missing` + `100.0%` روی `dev (n=97)`** با **۲۰۳ تست سبز** و **`mypy` ۰ خطا روی ۶۹ فایل** (جزئیات در بخش‌های «دور ۱۵» و `docs/ALGO-CRITIQUE.md`)

---

## نگاه کلان — کجای نقشه‌ایم (قانون ۳)

**پیجا چیست؟** یک «سیستم‌عامل عرضه» (Supply-Side OS) برای فروشندگان اینستاگرام در عصر «تجارت عامل‌محور» — با رابط **دوگانه‌ی کاربرپسند (انسان) + ایجنت‌نیتیو (`MCP` + `A2A`) روی تمام سرویس‌ها** و چرخه‌ی درآمدی **۴-سمتی** (۱: سرویس فروشنده، ۲: غرفه‌سازی/سندیکاسیون برای پلتفرم‌هایی مثل باسلام و ترب، ۳: مارکت‌پلیس مستقیم خریداران در پیجا، ۴: دسترسی متری ایجنت‌های بیرونی). نیچ آغازین: **لوازم آرایشی بهداشتی** 🧴

**مسیر کلی و جایگاه امروز (هم‌تراز با `FINAL-PROPOSAL.md` و گیت‌های `F0`–`F4`):**

```
[🔄] F0. طراحی و ابزارسنجی کامل است — اما پایلوت میدانی واقعی (۵–۲۰ فروشنده‌ی پولی + برچسب‌زنی انسانی کور بچ ۳) روی زمین هنوز باقی مانده است.
[✅] F1-Data & Path A/B. ستون فقرات داده + استخراج کامل هر ۸ پیج در data/app.db (۱۱۷/۱۱۷ پست با M1) + مسیر B + آماده‌سازی کور Batch-3 (۲۰ نمونه، ۷ فروشنده، ۰٪ نشت با dev)
[✅] F1-F3 Core OS + 4-Sided Dual Engine (v0.8-dev):
      L3 (Ask-Once + Policy-as-Code + حافظه ۴لایه: working/episodic/semantic/procedural)
      L4 (Verifier + A0-A4 + ضد-تزریق + TokenVault + RLS + Cascade 4-مرحله‌ای + SemanticCache + PII Vault)
      L5 (UCP v0.4 + MCP متری + A2A با RFC 9421 HMAC + /.well-known/agent.json + سمت ۲ سندیکاسیون باسلام/ترب + سمت ۳ /marketplace)
      L6 (ماشین حالت سفارش + قفل موجودی on_hand/version + رزرو Idempotent + IPG زرین‌پال/HMAC + کارمزد سمت ۳ + دفترکل ۴-سمتی M7)
      L7 (Outbox + SmartPoller تاب‌آور قطعی اینترنت + Alembic migration 0001_supply_os_rls + ارزیابی Red-Team ۴لایه)
[🔄] Live Field & Infra Activation (گیت ورود به تولید روی سرور هدف):
      برچسب‌زنی انسانیِ کور Batch-3 روی batch3-verification-sheet.html · اتصال زنده به Qwen ویندوز (vlm-probe / vlm-bench)
      ارتقای RFC 9421 به کلید Ed25519 و اتصال زنده به Postgres/Redis/Postex روی هاست/سرور تولیدی
```

---

## بخش ۱ — چه کارهایی انجام شد (گزارش کامل، به زبان ساده)

### گام ۱ — تحقیق و استراتژی ✅
- **پژوهش بازار:** ۴۴ میلیون کاربر اینستاگرام ایران، ~۴۱۵ هزار فروشگاه، گردش مالی ~۱۵۰ هزار میلیارد تومان.
- **سند اول (Blueprint):** نقشه‌ی اولیه‌ی تجارت عامل‌محور برای بازار ایران.
- **سند دوم (FINAL-PROPOSAL — سند بالادستی):** معماری ۷ لایه‌ای «رستا»، فلسفه‌ی agent-native،
  مدل کسب‌وکار (اشتراک ۵۹۰ هزار تا ۴.۹ میلیون تومانی)، نقشه‌ی راه A0–A4 و گیت‌های F0–F4.

### گام ۲ — تسلط کامل به BoxAPI («از حفظ» ✅)
سه خط محصولی این سرویس را ریزبه‌ریز خواندیم و سپس **با پروب زنده تأیید کردیم**:

| خط محصول | چیست | برای چه |
|---|---|---|
| ① Official DM/Comment API | دسترسی رسمی متا (بدون ریسک بن) | حلقه‌ی فروش: دایرکت، کامنت، کارت محصول |
| ② Instagram Data API | داده‌ی عمومی پیج‌ها (کرال) | ایندکس بازار، استخراج کاتالوگ رقبا |
| ③ AI API | مدل‌های هوش مصنوعی | استخراج از تصویر (VLM) |

**کشف‌های طلایی از پروب واقعی:**
- میزبان واقعی خط ① سایت `api.sendbox.chat` است (نه خود boxapi.ir).
- اکشن‌ها **async** هستند: درخواست می‌دهید → «۲۰۲ پذیرفته شد» → نتیجه از **وب‌هوک** می‌آید.
- `GET /service/accounts` فهرست پیج‌های متصل را می‌دهد → صفحه‌ی تست شما: **@mmohebbi111**.
- **`is_echo` را روشن کردیم** ✅ — یعنی پیام‌های خود فروشنده هم به سیستم برمی‌گردد
  («قیمتی که فروشنده در چت می‌گوید = قیمت نهایی» — سیگنال طلایی!).

### گام ۳ — طراحی فنی فاز ۱ (سند phase-1-plan) ✅
«ستون فقرات داده»: موتوری که از دل محتوای اینستاگرام (کپشن/تصویر/کامنت)، **کاتالوگ ساخت‌یافته** بیرون می‌کشد:
محصول، ویژگی، قیمت — هرکدام با «مدرک» (Evidence) و «سطح اطمینان» (confidence).

### گام ۴ — پیاده‌سازی کد (مخزن peyja-project) ✅
**معماری — به زبان ساده:**

| لایه | کار | مثال ملموس |
|---|---|---|
| **پارسر قیمت فارسی** | قیمت‌های شکل ایرانی را می‌فهمد | «۴/۸۰» = ۴٬۸۰۰٬۰۰۰ تومان · «۴۸۰» = ۴۸۰ هزار · «توافقی» = قیمت در دایرکت |
| **موتور استخراج** | کپشن/تصویر → محصول + قیمت | regex سریگ و رایگان ← فقط برای موارد مبهم، هوش مصنوعی (VLM) |
| **Evidence** | هر قیمت «مدرک» دارد | از کجا آمد؟ چقدر مطمئنیم؟ «استخراج‌شده ≠ تأییدشده» |
| **بازه‌های اطمینان** | تصمیم خودکار/انسانی | ≥۰.۷ ذخیره خودکار · ۰.۴–۰.۷ صف تأیید انسان · <۰.۴ رد |
| **آرشیو رسانه** | دانلود فوری فایل‌ها | URL اینستاگرام منقضی می‌شود؛ ما با sha256 نگه می‌داریم |
| **کرالر بودجه‌دار** | مصرف کنترل‌شده | سقف درخواست + ادامه از همان‌جا که ماند (resume) |
| **وب‌هوک امن** | دریافت رویدادها | HMAC-SHA256 + جلوگیری از replay + حذف تکراری |
| **تاریخچه قیمت** | دارایی اطلاعاتی | «هشدار افت قیمت رقیب» — قابل فروش به فروشنده! |

**استاندارد کد (قانون ۱ — قله‌ی تکنولوژی):**
- پژوهش روز دنیا اعمال شد: Structured Outputs با «مسیر فرار» (مدل هرگز حدس نمی‌زند)،
  اعتبارسنجی Pydantic، retry با بازخورد خطا، temperature=0 [منابع: ۵ مقاله‌ی ۲۰۲۶].
- ابزار استاندارد ۲۰۲۶: `uv` + `Ruff` + `mypy` + ماتریس تست پایتون ۳.۱۱–۳.۱۳.
- **۳۴ تست** (پارسر، امنیت وب‌هوک، schema، آرشیو رسانه، تاریخچه قیمت) — همه سبز.
- **GitHub Actions:** هر push → بررسی خودکار؛ **۲ بار اجرا → ۲ بار SUCCESS** (قانون ۲).

### گام ۵ — اثبات زنده با داده‌ی واقعی ✅ (مهم‌ترین بخش!)
- توکن Data API فعال شد و **راستی‌آزمایی** شد.
- جستجوی هشتگ `#لوازم_آرایشی` → **۲۹ پیج واقعی بازار** کشف شد.
- **اولین کاتالوگ واقعی** از `@farmashop_aras`:
  - ۶۰ رسانه کرال و پردازش شد در **۴۵ ثانیه** (گیت: کمتر از ۵ دقیقه ✅)
  - ۶۰ محصول استخراج شد — **۱۴ تأییدشده** (اطمینان بالا)، بقیه در صف انسانی
  - دسته‌بندی واقعی: آرایش ۸ · مراقبت پوست ۷ · عطر ۵ · بهداشتی ۱۶
  - قیمت‌ها: این پیج اغلب «قیمت در دایرکت» می‌گذارد؛ موتور **درست حدس نزد** (۲ قیمت صریح پیدا شد).
    این رفتار واقعی بازار است و دقیقاً چیزی است که ماژول «قیمت در دایرکت» برایش ساخته شده.
- **درس مهم عملیاتی:** سهمیه‌ی رایگان Data API فقط **۱۰ درخواست** بود (همان‌طور که سیستم بودجه‌بندی طراحی شده بود).
  وضعیت: `request_used: 10/10` — برای کرال گسترده باید بسته‌ی ۲٬۰۰۰ درخواستی (۶۰۰ هزار تومان) خریداری شود.

### گام ۶ — آماده‌سازی هاست شما (تحلیل) ✅
از روی اسکرین‌شات‌ها: **هاست پایتون ایران (پارس‌هاست) + cPanel با ترمینال** · دامنه `kaveh185.n-cpanel.xyz` ·
فضا ۱ گیگابایت · بدون دسترسی root (هاست اشتراکی). **نتیجه‌ی مهندسی:** استقرار با سازوکار
«Setup Python App» (Passenger) + پل `a2wsgi` که همین الان به کد اضافه و push شد. دیتابیس: SQLite (همان ۱ گیگ کافی است).

---

## بخش ۲ — وضعیت فعلی در یک نگاه

| آیتم | وضعیت |
|---|---|
| کد (مخزن GitHub) | ✅ `v0.8-dev` — **۱۸۸ تست سبز** · **پوشش ۷۷٫۸۷٪** (گیت CI ≥۷۵٪) · `ruff` + `mypy` ۰ خطا روی ۶۷ فایل · **gold-100 dev (n=97): ۱۰۰٪ قیمت/نام/برند/ویژگی/بازیابی/دقت · ۹۸٫۹۷٪ دسته · ۹۳٫۹۴٪ موجودی · `Brier=0.0182` · `ECE=0.1289` · p95=9.69ms** · `dead_keys == []` |
| زیرساخت سخت‌سازی تولید (`v0.8-dev`) | ✅ `alembic` (`0001_supply_os_rls.py` + تست upgrade/downgrade) · `runtime/{tenancy,memory,cascade,queue}.py` · `apps/worker/tasks.py` (`extract-pending`, `worker-cycle`) · ۱۰۰٪ استخراج ۸ پیج واقعی در `data/app.db` (`۱۱۷/۱۱۷` پست) |
| پلتفرم ۴-سمتی دوگانه‌ی انسان/ایجنت | ✅ سمت ۱: SaaS فروشنده (`/dashboard`, M7 P&L) · سمت ۲: غرفه‌سازی باسلام/ترب/ایمالز (`POST /api/syndication/booths`, `peyja syndicate`, `partner-report`) · سمت ۳: مارکت‌پلیس خریدار پیجا (`GET /marketplace`, `/api/marketplace/search`, `buyer_fee_toman`) · سمت ۴: `POST /a2a`, `/.well-known/agent.json`, RFC 9421 HMAC + Metering (`POST /api/v1/agents/register`, `/api/v1/agents/usage`, `POST /mcp`) |
| توکن Official API | ✅ فعال روی `@mmohebbi111` (اعتبار تا `2027-01-18` · `is_active: true`, `is_echo: true`) |
| داده‌ی بچ ۲ و بچ ۳ (قانون ۵) | ✅ ۱۱۷/۱۱۷ پست هر ۸ پیج `data/app.db` استخراج شدند + `evals/gold-100/batch3-candidates.json` (`۲۰` نمونه `split=test`, ۷ فروشنده، ۰٪ نشت با `dev` — قفل در CI) + `batch3-verification-sheet.html` آماده برای برچسب‌زنی انسانی |
| وب‌هوک و Qwen محلی | ⏳ `/webhooks/boxapi` آماده با HMAC + `session.commit()` + `ActionLog`؛ دستور `peyja vlm-probe` آماده برای پایش تانل به `10.1.231.22:8000` |

---

## بخش ۳ — نقشه‌ی گام‌به‌گام برای شما 👇

> **به‌روزرسانی نقشه (تصمیم جدید):** کرال دیتای رقبا (Data API) به **فازهای آخر** موکول شد؛
> فعلاً بسته‌ای خریداری نمی‌شود. «عدد سرنوشت» با ابزار آفلاین `peyja extract-text`
> (کپشن‌های دستی/مرورگری) قابل‌اندازه‌گیری است. تمرکز فعلی: **استقرار هاست + حلقه‌ی رسمی**.

> هر استپ = «چه کار کنید» + «دستور ترمینال». هرجا کاری با من (کد/تست/پایش) داشته باشد مشخص شده.

### استپ ۱ — ورود به ترمینال و بررسی محیط
در cPanel: **Tools → Terminal**. سپس:

```bash
python3 --version
which python3
git --version
```

- باید پایتون **۳.۱۱ به بالا** نشان دهد. اگر کمتر بود به من اطلاع دهید (کد را سازگار می‌کنم).
- اگر `git` نصب نبود، از File Manager آپلود می‌کنیم (بگویید).

### استپ ۲ — کلون مخزن روی هاست

```bash
cd ~
git clone https://<YOUR_GITHUB_TOKEN>@github.com/mohebbibrothers/peyja-project.git peyja
cd peyja
ls
```

باید فایل‌هایی مثل `README.md`، `pyproject.toml`، `passenger_wsgi.py` را ببینید.

### استپ ۳ — ساخت محیط مجازی و نصب

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .
```

### استپ ۴ — ساخت فایل تنظیمات (`.env`) — کاملاً کپی‌پیست

```bash
cat > .env <<'EOF'
BOXAPI_API_KEY=b979043ac1da790b67689fe76f2c0d0d6ce9ef1c1afdfadf6602539379c1e557
BOXAPI_LOGIN_TOKEN=2427a3dd76185d04badfbabc9bfd7d83e81cd3621b6aab1c93d628d427f0aecd
BOXAPI_BASE_URL=https://api.sendbox.chat/api/v1
BOXAPI_LOGIN_URL=https://api.sendbox.chat
BOXAPI_DOMAIN=https://kaveh185.n-cpanel.xyz
APP_URL=https://kaveh185.n-cpanel.xyz
BOXAPI_WEBHOOK_SECRET=whsec_a584a85e3e4716e9d1b43f4076d4cf5afa36c848a52298a376a83888ad6f4d8d
BOXAPI_DATA_TOKEN=MDk5Njc4MDY5NTk6TW9oZWJiaS4xMzg2
DEMO_MODE=false
ENABLE_TEST_PAGE=true
DB_PATH=./data/app.db
MEDIA_DIR=./data/media
EOF
```

### استپ ۵ — معاینه‌ی سلامت سیستم (دکتر)

```bash
python -m apps.cli.main doctor
```

باید ✅ برای API رسمی و دیتابیس ببینید. خروجی را برایم بفرستید.

### استپ ۶ — استقرار اپ پایتون در cPanel
1. در cPanel: **Tools → Setup Python App** (یا «Python App»).
2. دکمه‌ی **Create Application**:
   - **Python version:** بالاترین نسخه‌ی موجود (۳.۱۱ یا ۳.۱۲).
   - **Application root:** `/home/kavehncp/peyja`
   - **Application startup file:** `passenger_wsgi.py`
   - **Application Entry point:** `application`
3. **Create** بزنید؛ بعد از ساخت، دکمه‌ی **Reload** را بزنید.
4. حالا باید `https://kaveh185.n-cpanel.xyz/health` پاسخ `{"status":"ok"...}` بدهد.

> اگر Setup Python App وجود نداشت، بگویید — روش جایگزین (uvicorn + پروکسی) را می‌فرستم.

### استپ ۷ — اتصال وب‌هوک (حلقه‌ی رسمی)
1. در داشبورد BoxAPI (همان‌جایی که API گرفتید) بخش **Webhook** را باز کنید.
2. آدرس را تنظیم کنید: `https://kaveh185.n-cpanel.xyz/webhooks/boxapi`
3. سکرت را همان `whsec_a584...` بگذارید (با همان مقدار داخل `.env`).
4. ذخیره کنید. — **کار من از این طرف:** صحت امضا و دریافت رویدادها را پایش می‌کنم.

### استپ ۸ — تست حلقه‌ی کامل
1. با یک اکانت دیگر به پیج **@mmohebbi111** دایرکت بدهید (یک جمله‌ی ساده).
2. به من اطلاع دهید → من رویداد دریافتی را بررسی و **پاسخ خودکار** را آزمایش می‌کنم.
   (این همان «حلقه‌ی رسمی وب‌هوک + ارسال + echo» — یکی از گیت‌های موفقیت فاز ۱.)

### استپ ۹ — تکمیل داده‌ها (عملیات واقعی)
- **خرید بسته‌ی Data API** (۲٬۰۰۰ درخواست ≈ ۶۰۰ هزار تومان) — برای کرال گسترده‌ی بازار لوازم آرایشی.
- سپس من اجرا می‌کنم: کرال ۱۰–۱۵ پیج → ساخت **gold-100** (شما نمونه‌ها را با دست تأیید می‌کنید)
  → اجرای «عدد سرنوشت» (هدف: قیمت ≥۸۵٪، دسته ≥۷۵٪).

---

## گزارش جلسه — دور ۲ (تأیید انسانی + ۴ نکته‌ی حیاتی)

- **۱۶ اصلاحِ JSON شما** اعمال شد (سایز gold-007، دسته‌ی «خوشبو کننده»ای‌ها، برندها،
  طلایی‌های چندمحصوله، «صورتی»، «اسکین‌کر، آرایش») — `HUMAN_FIXES` در `build_batch1.py`
  با ذکرِ منبع.
- **۴ نکته:** ① موتورِ چندمحصوله (همه‌ی محصولاتِ یک پست، بازیابی ۱۰۰٪) ② نامِ محصول
  در gold + استخراج (دقت ۱۰۰٪ روی ۲۶ نمونه) ③ معنای شفافِ موجودی + «تأییدنشده» تا دورِ
  بعد ④ دسته‌ی جدیدِ `deo_fragrance` («بادی اسپلش» = بهداشتیِ تأییدشده).
- **عددِ سرنوشت:** قیمت ۱۰۰٪ · دسته ۹۵٪ · ویژگی ۱۰۰٪ · محصولات ۱۰۰٪ · نام ۱۰۰٪ · برند ۱۰۰٪؛
  ۱۰۲ تست (شاملِ ۲۰ پرتگاهِ `adversarial` + قفلِ کیفیتِ CI) سبز.
- ۳ خطای دسته‌ی باقی‌مانده (پست‌های بدون محصولِ تأییدشده توسط شما) = خطای صادقانه‌ی موتور
  برای v0.3 («آیا اصلاً محصولی تبلیغ شده؟»).

## گزارش جلسه — دور ۳ (قانون ۵ + تصحیحِ بادی اسپلش + سپرِ خطای انسانی)

- **بادی اسپلش → دئو** (تصحیحِ بازبینیِ انسانیِ شما؛ خطایِ تأییدِ دور ۱) — در نقشه‌ی
  دسته، lexicon، طلایی، پرتگاه‌ها و تست‌ها اعمال شد.
- **سپرِ خطای انسانی** (`consistency_report`): تضادِ خانواده/واژه‌ایِ برچسب‌ها حالا
  validate_gold را سرخ می‌کند — همان سازوکاری که «بادی اسپلش=بهداشتی» را لو می‌داد.
- **قانون ۵ ثبت شد** (`docs/PROJECT-LAWS.md`): جداسازی dev/test + بهداشتِ تست +
  منتقدِ بی‌رحم. زیرساخت: فیلدِ `split`، نمره‌ی جداگانه‌ی test، گیتِ خودکارِ holdout،
  `lexicon_audit` (ضدِ بیش‌برازش)، `calibration_report`، فازینگِ ۴۰۰تایی،
  پرتگاه‌ها ۲۸تایی. اسناد: `EVAL-PROTOCOL.md` + `ALGO-CRITIQUE.md`.
- عددِ dev: قیمت ۱۰۰٪ · دسته ۹۵٪ · ویژگی/نام/برند/بازیابی/دقتِ محصول ۱۰۰٪ —
  **اعتراف:** تا holdout (بچ ۲ پس از تمدیدِ Data API) این‌ها «عددِ dev»‌اند.

## گزارش جلسه — دور ۴ (مغزِ هوشمند: مدلِ محلیِ Qwen)

- **اتصالِ VLM به مدلِ محلیِ Qwen** (`qwen3.6-35b-a3b` @ `10.1.231.22:8000/v1` —
  رایگان، داخلی): کلاینتِ یکپارچه‌ی `provider/llm.py` (سازگار با OpenAI؛ retry/
  timeout/JSONِ مقاوم/تصویر)، کارخانه‌ی `get_ai_provider()` (پیش‌فرض: qwen-local،
  پشتیبان: BoxAPI)، تزریق به CLI/worker، ایزولاسیونِ خرابی (مغز خاموش ← regex).
- **۱۵ تستِ اختصاصی** با HTTP سرورِ زنده‌ی سازگار با OpenAI (قراردادِ سیم، retry،
  timeout، تصویر، سقوطِ نرم، ازسرگیریِ بنچ‌مارک) + `doctor` بخشِ سلامتِ مغز.
- **بنچ‌مارکِ زنده** (`python -m peyja vlm-gold`): مقایسه‌ی مغز با موتورِ آفلاین روی
  gold + `out/vlm-report.md` — از داخلِ شبکه‌ی سرورِ مدل اجرا می‌شود (IP داخلی است).
- مستند: `docs/QWEN-LOCAL.md`.

## گزارش جلسه — دور ۵ و ۶ (پایدارسازی v0.4.1 + بنچ‌مارک زنده‌ی دور ۴ + مسیر بدون هزینه‌ی Data API)

- **پایدارسازی `spine-v0.4`:** محافظت از رکوردهای `human_review`/`echo_dm` در `--reprocess`، حذفِ چندمحصوله‌سازی کاذب روی سطرهای تمام‌هشتگ (`۱۶۷ → ۸۲` محصول در `@farmashop_aras`)، قانون ۰ (`route_conf <= 0.65` برای کالاهای بی‌قیمت)، preflight سریع ۵ ثانیه‌ای سلامتِ `Qwen` در اجرای آفلاین، پاسخ خودکارِ امنِ دایرکت و کامنت (`private_reply` + `build_catalog_cards`) و تست‌های کامل (`۱۴۶` تست سبز).
- **نتایج بنچ‌مارک زنده‌ی VLM دور ۴ (`qwen3.6-35b-a3b` روی WireGuard):** ۶۴/۶۴ نمونه بدون خطای فنی در `۶۸.۸۷s` (`p50=1728ms`، `thinking=0`):
  - **VLM خالص:** دسته‌بندی به **۸۴.۳۸٪** (از ۷۸.۱۲٪) و نام محصول به **۹۶.۱۵٪** (از ۸۸.۴۶٪) جهش کرد؛ قیمت، ویژگی، برند و بازیابی/دقتِ محصول **۱۰۰٪**.
  - **موتور ترکیبی (Regex + VLM) پس از اصلاحِ تساوی هشتگ‌های عمومی در `choose_hybrid_category`:** **۹۸.۴۴٪ دسته‌بندی (۶۳/۶۴)** و **۱۰۰٪ در هر ۶ معیار دیگر** (۰ خطای مشترک؛ تنها اختلاف باقی‌مانده `gold-055` با دو برچسب مجاز).
- **وضعیت سرویس‌ها و مسیرِ بدون هزینه‌ی Data API:**
  - حساب رسمی `@mmohebbi111` (`api.sendbox.chat`) تمدید شده و تا **۲۰۲۷-۰۱-۱۸** فعال است (`is_active=True`، `is_echo=True`).
  - پلن آزمایشی Data API (`boxapi.ir`) ۱۰/۱۰ مصرف شده و در این مرحله خریداری نمی‌شود؛ بنابراین مسیرِ دریافت داده‌ی واقعی بدون هزینه شامل ① همگام‌سازی پست‌های پیج‌های متصل با `peyja sync-official` و ② ورود داده‌ی واقعیِ چند پیج عمومی آرایشی با `peyja import-holdout` و `peyja ingest-ig-raw` (بدون هیچ پرداخت اضافه) است.

---

## گزارش جلسه — دور ۷ و ۸ (`v0.5` چندوجهی/خودیادگیری + برش عمودی `F1`–`F3` Supply-Side OS `v0.6-dev`)

### ۱) موتور چندرسانه‌ای، خودیادگیری و خطاهای ریشه‌ای (`v0.5`)
- جمع‌آوری و بایگانی **۵۶/۵۶ پست بچ ۲ + ۷۹ اسلاید رسانه** با `ig_lite` (`batch2-multimodal-gold.json` با ۳۵ نمونه‌ی چندرسانه‌ای) و پیاده‌سازی ۴ حلقه‌ی خودیادگیری (`peyja/learn/engine.py`, `docs/SELF-LEARNING-ARCHITECTURE.md`): استخراج کاندیداهای OOV، صف یادگیری فعال، گیت ارتقای واژگان و ثبت خودکار `ExperienceSample(source="active_verified")` هنگام تأیید محصول.
- ارتقای پارسر گفتاری/ریال، کالیبراسیون اطمینان (`Brier: ۰٫۶۵۷۲ → ۰٫۱۱۸۱`, `ECE: ۰٫۶۸۷۶ → ۰٫۳۰۱۲`), گره‌زدن پاسخ کامنت به `media_id` پست مبدأ، کارت گالری DM، رصد تغییر/افت قیمت، `_infer_stock_state` (`stock_accuracy = ۹۳٫۹۴٪`), پایپ‌لاین ویدیو/ASR (`ingest/video.py` + `asr_*`) و قفل گیت‌های `p95 < 25ms` (`p95 = ۶٫۶۸ms`) و `--cov-fail-under=75` در CI.

### ۲) برش عمودی سیستم‌عامل عرضه (`v0.6-dev` — لایه‌های `L3`–`L7` و ماژول‌های `M2`–`M8`)
- **لایه `L3` (`runtime/knowledge.py` + `loop/reply.py`):** پروتکل **«یک‌بار بپرس، همیشه بدان»** (`KnowledgeRequest` تجمیع‌شده بر اساس `blocking_conversations`) + `SellerPolicy` (`Policy-as-Code`) + بستن حلقه‌ی کامل دایرکت: پرسش‌های سیاستی (ارسال، مرجوعی، اصالت، خرید حضوری) یا مستقیم از `SellerPolicy` پاسخ داده می‌شوند یا شکاف دانش باز می‌کنند تا فروشنده **فقط یک بار** پاسخ دهد و در مراجعات بعدی به‌صورت خودکار پاسخ داده شود.
- **لایه `L4/L7` (`runtime/{verifier,governor}.py` + `loop/reply.py`):** محافظت ضد prompt-injection (`sanitize_untrusted_text`), نردبان خودمختاری **`A0`–`A4`** و **Kill-Switch** هم در پاسخ خودکار و هم در `create_order` (`A0` بلاک ایجنت، `A1` حالت `draft` پیش‌نویس)، دروازه‌ی **Verifier/Critic** برای ممنوعیت ادعای قیمت تأییدنشده/منقضی، ثبت ممیزی تغییرناپذیر `AgentActionAudit` (`P0`–`P3`), پایش **False Promise (>۰٫۳٪ ← تنزل خودکار به `A1`)** و بودجه‌بان سهمیه (`4800 * impressions_24h`) و هزینه‌ی AICO (`CostGovernor`).
- **لایه `L6` (`commerce/orders.py`):** ماشین حالت قطعی سفارش (`draft → reserved → awaiting_payment → paid → packed → shipped → delivered / returned / disputed / cancelled`), رزرو موجودی با TTL و `idempotency_key` و کنترل تطابق واریانت، محاسبه‌ی کد-محور سبد خرید/تخفیف کریدوری/ارسال رایگان (صفر محاسبه‌ی ریاضی توسط LLM)، تطبیق مبلغ ضد رسید جعلی و تسویه/آزادسازی امانی (Escrow).
- **لایه `L5` و `L7` (`commerce/channels.py`, `agentic/mcp_server.py`, `apps/api/catalog.py`):** استانداردهای **`ucp-v0.4`**, `/.well-known/ucp`, `/.well-known/mcp`, **`POST /mcp`** (JSON-RPC 2.0 + `ping` + ۶ ابزار `P0`–`P3` + `dry_run` + **Web Bot Auth** RFC 9421 + تفکیک خطای مشروع `blocked` از قول غلط `fail`), **`/llms.txt`**, **`/feeds/products.{json,xml}`** با قیمت کانال‌آگاه (`compute_channel_price`) و **JSON-LD schema.org** روی `/catalog`.
- **ماژول‌های `M3/M4` و کنسول فروشنده (`commerce/trust.py`, `analytics/intelligence.py`, `apps/api/seller.py`):** **پاسپورت اعتماد قابل‌حمل** (`/api/v1/trust/{page_id}`), **امتیاز آمادگی ایجنتی ۱۰۰ امتیازی** (`/api/v1/readiness/{page_id}`), **بازیابی فروش ۲۴ ساعته** (`window_state`), **استخراج صدای مشتری (VoC)**، **بریف صبحگاهی** (حداکثر ۳ تصمیم + ۱ سؤال)، کنسول RTL مستقل **`/dashboard`** و دستورهای CLI (`readiness`, `briefing`, `orders`, `mcp-tools`).

### ۳) به‌روزرسانی `v0.7-dev` (بستن شکاف‌های ساختاری نسبت به `FINAL-PROPOSAL.md` و `PROJECT-LAWS.md`)
- **یکتاسازی M1 (`extract/pipeline.py` + `models.py` + `db.py`):** افزودن `canonical_key` و ادغام خودکار پست‌های تکراری یک کالا درون پیج به‌جای تکثیر محصول + مهاجرت خودکار و ایمن ستون‌های جدید SQLite/Postgres در `ensure_schema()`.
- **مسیر B اعلام‌محور و Voice-First (`ingest/declared.py`, `POST /api/seller/ingest-declared`, `peyja ingest-declared`):** ثبت مستقیم کاتالوگ از متن چندسطری، عکس یا فایل صوتی فروشنده بدون وابستگی به API متا.
- **قفل موجودی واقعی و پرهیز از بیش‌فروشی (`commerce/orders.py`):** ستون `on_hand` و `version` (قفل خوش‌بینانه) روی `Variant`، بررسی `on_hand - active_reserved` در رزرو و کسر اتمیک هنگام ثبت سفارش + `/api/v1/reservations/sweep` + پشتیبانی قیمت `per-agent` با محدودیت کریدوری در `get_offer`.
- **لایه پرداخت IPG، مرجوعی MCP و دفترکل M7 (`commerce/payments.py`, `agentic/mcp_server.py`):** آداپتر `ZarinpalGateway` + امضای HMAC در `POST /api/v1/orders/{order_no}/payment-intent` و `/api/v1/payments/callback`، ابزار هفتم `request_return(evidence[])` در MCP و مسیر `/api/v1/orders/{order_no}/return`، و گزارش سود و کارمزد خالص `/api/seller/finance`.
- **حفاظت حریم خصوصی، پاسخ‌گویی، خروج آزاد و آژانس (`runtime/verifier.py`, `loop/dispatcher.py`, `apps/api/seller.py`):** `redact_pii` پیش از ارسال متن به LLM، مسیریاب نیت `<1ms` (`route_intent`)، طبقه‌بندی رویداد `handoff` از Meta Business Agent، بازپخش کامل ممیزی `/api/seller/audit/{replay_ref}`، خروجی کامل بدون قفل‌شدگی `/api/seller/export`، نمای آژانس `/api/agency/overview` و سبد خرید/ثبت سفارش تعاملی در `/catalog` (`M2`).

### ۴) به‌روزرسانی `v0.8-dev` (تراکم A + B: سخت‌سازی تولید، پلتفرم ۴-سمتی دوگانه و بهداشت قانون ۵)
- **امنیت و چندمستاجری تولید (`runtime/tenancy.py`, `alembic/`):** رمزنگاری واقعی `TokenVault`، نگاشت PII Vault، ایزوله‌سازی سطرهای PostgreSQL با **Row-Level Security (`tenant_isolation`)** و اسکریپت‌های `alembic` (`0001_supply_os_rls.py` تأییدشده با `upgrade/downgrade`).
- **حافظه‌ی ۴لایه و Cascade هوش مصنوعی (`runtime/{memory,cascade}.py`):** جداسازی حافظه‌ی کاری/اپیزودیک/معنایی/رویه‌ای (`/api/seller/memory`)، پاسخ از **`SemanticCache`** پیش از مدل، محافظت PII (`redact_pii`) و آبشار ۴مرحله‌ای هزینه.
- **صف تاب‌آور و زمان‌بند هوشمند (`runtime/queue.py`, `apps/worker/tasks.py`):** الگوی Outbox بادوام برای قطعی اینترنت (`GET /api/seller/outbox`)، زمان‌بند تطبیقی پولیگ (`compute_sync_priority`) و فرمان‌های `extract-pending` و `worker-cycle`.
- **پروتکل `A2A` واقعی + سمت ۴ درآمدی (`agentic/a2a.py`, `agentic/mcp_server.py`):** `/.well-known/agent.json` (`a2a-v1`), مذاکره و خرید دوتایی `Buyer↔Seller` روی `POST /a2a`, امضای کامل **RFC 9421 HMAC-SHA256** با جلوگیری از **Replay Nonce**، کنترل پنجره‌ی زمانی (پس از کشف و رفع باگ `OrderError(ValueError)` روی `ts_offset`), Rate-Limit و دفترکل متری `AgentUsageLedger` (`/api/v1/agents/register`, `/api/v1/agents/usage`, `peyja agent-usage`).
- **سندیکاسیون سمت ۲ و مارکت‌پلیس سمت ۳ (`commerce/syndication.py`, `commerce/{orders,payments}.py`):** غرفه‌سازی و همگام‌سازی خودکار کاتالوگ در باسلام/ترب/ایمالز (`POST /api/syndication/booths`, `peyja syndicate`, `GET /api/syndication/partner-report`)، ویترین و جستجوی خریداران `/marketplace` + کارمزد شفاف حمایت از خریدار (`buyer_fee_toman`) و محاسبه‌ی سود ۴-سمتی در `compute_seller_finance_pnl`.
- **تراک B — قانون ۵ و داده‌های واقعی:** استخراج ۱۰۰٪ همه‌ی ۸ پیج `data/app.db` (`۱۱۷/۱۱۷` پست با ادغام M1)، جداسازی اعتماد از `route` قیمتِ صفر و قفل **`Brier = 0.0182` / `ECE = 0.1289`** در CI، یکتاسازی IDهای هم‌پوشان `samples + batch2`، آماده‌سازی **`batch3-candidates.json`** (`۲۰` نمونه `split=test` کاملاً کور بین ۷ فروشنده، ۰٪ نشت با `dev`) و تست‌های Red-Team ۴-لایه و ۴-سمتی (`۱۸۸` تست سبز).

### ۵) نقشه‌ی ادامه‌ی مسیر تا مقیاس (`F0`–`F4`)
1. **گیت حقیقت و عملیات میدانی (`F0`):** برچسب‌زنی انسانی کور روی `evals/gold-100/batch3-verification-sheet.html`، اجرای `peyja vlm-probe` و `vlm-bench` مقابل سرور Qwen کاربر روی شبکه، و پایلوت میدانی با ۵ فروشنده‌ی واقعی.
2. **استقرار تولید (`F1`–`F2`):** اجرای مهاجرت PostgreSQL RLS + Redis روی سرور هدف، ارتقای RFC 9421 به گواهی Ed25519 و اتصال آداپتر زنده‌ی پستکس/تیپاکس.
3. **رشد ۴-سمتی (`F3`–`F4`):** فعال‌سازی غرفه‌های زنده باسلام/ترب (`M5`), ترافیک مستقیم خریداران روی `/marketplace` و نرخ‌گذاری متری سیستم‌های ایجنتی (`A2A` / `MCP`).

---

## گزارش جلسه — دور ۹ (`v0.9-sota`: موتور تخصصی خدمات فروشندگان + پل `cPanel ↔ qwen-local` + نقشهٔ ۵روزهٔ SOTA قانون‌محور)

### ۱) آنچه همین الان پیاده‌سازی، اجرا و با دادهٔ واقعی راستی‌آزمایی شد (۰ ادعای بدون مدرک — قانون ۱ و ۵)
1. **ارتقای استخراج و تقسیمِ بدون‌نشتِ روز ۲ (`data/day1_dev_vs_batch4_partition.json`):**
   - رفع باگِ باقی‌ماندنِ املای هم‌ارزِ برند داخل نام محصول در `clean_product_name()` (`packages/peyja/extract/pipeline.py` — پشتیبانی خودکار از `BRAND_ALIASES` و `BRANDS` زیر چتر محافظِ هم‌نامی).
   - حفظِ دقیقِ معیارهای `peyja gold-report` روی `Batch-3 test` (`n=20`, کاملاً دست‌نخورده برای آموزش/تیونینگ) و تعریفِ تقسیمِ بدون اشتراکِ فروشنده برای روز ۲ (`۴` پیج در `day1_dev` در برابر `۴` پیجِ قفل‌شده در `Batch-4 holdout` با `۴۸` پست و `۳۵` ریلزِ ویدیویی).
2. **اتصالِ قطعی هاست cPanel به `qwen-local` + ابزارهای تست و پل کارگر بدون تونل:**
   - افزودنِ `QWEN_VERIFY_SSL`, `QWEN_CUSTOM_HEADERS`, `WORKER_BRIDGE_TOKEN` و تشخیصِ خودکارِ CageFS/Passenger روی IP خصوصی (`diagnose_llm_connectivity`) در `config.py` و `provider/llm.py`.
   - مسیرهای API زنده: `GET /api/system/llm-probe` (`?chat_test=true`), `POST /api/system/llm-test`, و مسیرهای توکن‌محورِ `GET /api/worker/bridge/pending` و `POST /api/worker/bridge/submit` (`runtime/bridge.py` + `apps/api/agentic.py`).
   - دستورهای ارتقایافته و جدیدِ CLI: رفع باگِ ارسال `api_key` در `doctor`, افزودن `--chat-test` و `--base-url` به `vlm-probe`, و افزودن **`peyja bridge-worker`** و **`peyja seller-audit`**.
3. **پنج سرویسِ تخصصیِ فروشندهٔ SOTA (همسو با `PROJECT-LAWS.md` و `FINAL-PROPOSAL.md`):**
   - **رادار هوشمند قیمت بازار (`benchmark_seller_catalog` در `analytics/intelligence.py`):** مقایسهٔ هم‌محصول/هم‌برند (با پرهیزِ صریح از مقایسهٔ نامرتبطِ دسته‌ای پس از بررسیِ خطایِ واقعیِ `Page 8` در `data/app.db`)، تشخیص گران‌فروشی/زیرقیمتی، برآورد نشتِ ماهانهٔ «قیمت دایرکت» و پیشنهادِ قیمت بهینه؛ نتیجهٔ واقعی روی `@farmashop_aras` (`Page 1`): **`۱۰,۸۰۰,۰۰۰` تومان نشتِ ماهانهٔ برآوردی** از ۶۰ کالای بی‌قیمت/دایرکت و ۱ کالای بالاتر از میانهٔ بازار.
   - **نقشهٔ عملیاتیِ ارتقای امتیازِ آمادگیِ ایجنتی (`compute_readiness_plan` در `commerce/trust.py`):** تفکیکِ دقیق ۶ شاخصِ ۱۰۰ امتیازی و رتبه‌بندیِ اکشن‌های مشخص همراه با امتیازِ قابل‌کسب و لینکِ مستقیمِ اقدام (مثلاً در `data/app.db`: `Page 1` از **۱۴ (C) ← ۷۸ (B)**؛ `Page 8` از **۷۳ (B) ← ۹۳ (A)**).
   - **تأییدِ دسته‌ایِ ۱۰ثانیه‌ای کاتالوگ با ایزولاسیونِ کاملِ مستأجر (`bulk_verify_catalog` + `on_hand` در `catalog_query.py`):** تأیید/ردِ گروهی + ثبتِ موجودی + تازه‌سازی TTLِ ۳۰روزهٔ قیمت برای جبرانِ `stale_offers`.
   - **موتورِ اجراییِ بازیابیِ فروشِ ۲۴ساعته (`dispatch_sales_recovery` در `analytics/intelligence.py`):** بازرسیِ پیام‌های قیمت‌گرفته در پنجرهٔ `window_state`, احترام به قانون ۳ (`A0`/`A1` پیش‌نویس، `A2+` ارسالِ واقعی)، عبورِ اجباری از Verifier/Critic سه‌لایه و ثبتِ `AgentActionAudit`.
   - **دستیارِ مالی و کسب‌وکاریِ ضدتوهم (`SellerBusinessCopilot` در `analytics/copilot.py`):** پاسخ‌گویی به پرسش‌های تحلیلی فروشنده با لنگراندازیِ قطعی در کوئری‌های SQL و قفلِ **ضدتوهمِ عددی** (`_verify_copilot_grounding`: هر عددِ جعلی که در دادهٔ واقعی نباشد مسدود و پاسخ قطعیِ قابل‌اتکا جایگزین می‌شود) + ثبتِ مستقیم کالا با زبان طبیعی (مسیر B) + سپر ضدتزریق.
   - **کاکپیتِ ۵تبهٔ RTL فروشنده روی `/dashboard` (`apps/api/seller.py`):** تب‌های خانه/بریف و دستورات سریع (`t-home`)، دستیار هوشمند (`t-copilot`)، تأیید کاتالوگِ ۱۰ثانیه‌ای (`t-catalog`)، رادار قیمتِ بازار (`t-market`) و سیاست‌ها/مدیریتِ سیستم + اتصالِ Qwen (`t-ops`) با صفر CDN بیرونی و فرارِ کامل از XSS (`html.escape`) و بدون خطای سینتکسی در پایتون ۳.۱۱–۳.۱۳.

### ۲) نقشهٔ ۵روزهٔ SOTA و قانون‌محور (تکمیل‌کننده تا مقیاس با محوریتِ خدماتِ فروشندگان)

| روز | تمرکزِ اصلی و دستاوردِ قابل‌سنجش | گیتِ قانون ۵ / معیارِ قبولی |
|---|---|---|
| **روز ۱ (تکمیل‌شده ✅)** | موتورِ ویدیو Shot-Plateau+MMR (`video.py`)، بهداشتِ Note-5/6 و `Batch-3 test`، تقسیمِ `day1_dev` vs `Batch-4`، پل `cPanel ↔ qwen-local` و `bridge-worker`، و هر ۵ سرویسِ تخصصیِ فروشنده + کاکپیت `/dashboard` + `tests/test_seller_os_sota.py` | تمام تست‌ها، `ruff`، `mypy` (۶۹ فایل)، `peyja gold-report` و `peyja seller-audit` واقعی روی `data/app.db` سبز و تأییدشده |
| **روز ۲ (در حال اجرا 🔄 — فراخوانیِ زندهٔ Qwen + چندوجهیِ فروشنده)** | اتصال زندهٔ cPanel به `https://ai.aigrant.ir/v1` (`Qwen-VL-30B`) تأیید شد (`311ms`، `11/11 doctor`، `selftest-webhook=200`)؛ `vision_test` بدون وابستگی Pillow حل و آمادهٔ اجرای چندوجهی `day1_dev` (`۴` فروشنده، `۲۴` ریلز) و سرویسِ کاتالوگ صوتی/ویدیویی است | `vision_test_ok=true` روی cPanel + جهشِ بازیابیِ `Batch-3 test` از `0.1481` به **`≥۰.۷۵`** و دقتِ ویژگی/موجودی **`≥۰.۸۵`** بدون دست‌زدن به `Batch-4` |
| **روز ۳ (پیش‌ساخته و تست‌شده ✅ در `v0.9.1-sota`)** | اکشن‌های ایمن `P1/P2` کوپایلوت (`bulk_confirm`, `price_update`, `campaign`, `caption_optimize` + تشخیص نیت LLM)، پاسخ‌گوی فروشنده با `Qwen-VL-30B` زیر نگهبان Verifier (`loop/reply.py` + `webhook.py`)، کمپین‌ساز هوشمند + بهینه‌ساز کپشن و کارت عمومی پاسپورت اعتماد `/trust/{page_id}` | `۱۹۶` تست سبز (`۷۷٫۰۲٪` پوشش) + ممیزی ۱۰۰٪ `AgentActionAudit` + تست محافظت از توهم قیمت |

---

## گزارش جلسه — دور ۱۰ (`v0.9.1-sota`: تست زنده روی cPanel + ارتقای SOTA لایه‌های پاسخ‌گویی و استودیو رشد)

- **راستی‌آزمایی زنده روی cPanel (`helpful-ruby-sloth.85-198-13-88.cpanel.site`):**
  - اتصال زنده به `https://ai.aigrant.ir/v1` با `Qwen-VL-30B` (`2.5ms` TCP، `311–367ms` پاسخ JSON)، هر ۱۱ بررسی `doctor` سبز، `selftest-webhook` HTTP `200`، و رندر کامل `/dashboard`.
  - کشف و رفع ۲ نقص واقعی از لاگ و اسکرین‌شات زنده: ① جایگزینی تولید PNG ۶۴×۶۴ با stdlib (`zlib`/`struct`) در `_probe_png_data_uri` (رفع خطای `No module named 'PIL'` در `vision_test`) + افزودن بررسی بسته‌های پایتون به `doctor`؛ ② رفع باگ `total_p = max(1, ...)` در `compute_readiness_plan` که در فروشگاه ۰محصوله اکشن اشتباه «۱ محصول» نشان می‌داد.
- **ارتقای SOTA بر پایهٔ قوانین ۱، ۴ و بند ۳ قانون ۵:**
  - **پاسخ‌گوی هوشمند فروش تحت قفل Verifier (`loop/reply.py` + `webhook.py`):** وقتی کاتالوگ فعال است، `Qwen-VL-30B` پاسخ مشاوره‌ای و دقیق فارسی می‌نویسد ولی خروجی فوراً از `verify_outgoing_reply` عبور می‌کند و در کوچک‌ترین توهم قیمتی خودکار به قالب قطعی برمی‌گردد (`ai_closer_verifier` fallback).
  - **استودیوی کمپین هوشمند و بهینه‌ساز کپشن (`analytics/intelligence.py`):** پیشنهاد آفرهای قیمت و باندل‌های دوتایی دقیقاً درون سقف `max_discount_pct` فروشنده + بازنویسی کپشن کالاهای «قیمت دایرکت» به فرمت Agent-Native.
  - **دستیار مدیر `v2` (`analytics/copilot.py`) و کاکپیت `/dashboard`:** پشتیبانی از تغییر قیمت امن با زبان طبیعی، تأیید گروهی کاتالوگ، طراحی کمپین، بهینه‌سازی کپشن، دکمهٔ ۱کلیکهٔ همگام‌سازی/استخراج از `/dashboard`، تست زنده متن+تصویر از تب `t-ops`، کارت عمومی پاسپورت اعتماد `GET /trust/{page_id}`، و پوشش چندوجهی VLM برای پست‌های تک‌تصویره‌ای بدون برند/نام در `pipeline.py`.
| **روز ۴ (همگام‌سازیِ زندهٔ ۴سمتی، هم‌زیستی متا و قفلِ پیش‌از-آزمون)** | همگام‌سازیِ دلتا با غرفه‌های باسلام/ترب/ایمالز (`UCP/MCP` + ردیابی UTM در `M4`)، هم‌زیستیِ امنِ Meta Business Agent (پاسخ بومی + هدایت به UCP/Direct با گاردِ `<۰.۳٪` قول غلط ← تنزل خودکار به `A1`) و **توقف کاملِ تغییرِ کدِ استخراج پیش از گشودن `Batch-4`** | گیتِ CI کامل (`coverage ≥ 75%`) + صفر تداخلِ واژگانِ قانون ۵ + قفلِ کدِ استخراج |
| **روز ۵ (آزمونِ کورِ یک‌بارهٔ `Batch-4`, استقرارِ نهایی cPanel و تحویل پایلوت)** | داوریِ انسانی و اجرایِ **نخستین و آخرین آزمونِ کورِ `Batch-4`** (`۴` فروشندهٔ دیده‌نشده، `۴۸` پست، `۳۵` ریلز — مطلقاً بدون تیونینگ پس از مشاهده)، استقرارِ زنده روی cPanel (`doctor` + `/api/system/llm-probe` + وب‌هوکِ واقعی)، گزارش ROI فروشندگان | عبورِ `Batch-4` با حفظِ قانون ۵ + تاییدِ زندهٔ cPanel ↔ Qwen + آماده‌سازی برای ۵–۲۰ فروشندهٔ پولی (`F0/F2`) |

---

## گزارش جلسه — دور ۱۱ (`v0.9.2–v0.9.3-sota`: ممیزی امنیتی، پروب بینایی زنده cPanel، رفع باگ همگام‌سازی و ورود چندوجهی صوتی/تصویری)

- **راستی‌آزمایی زنده روی cPanel (`helpful-ruby-sloth.85-198-13-88.cpanel.site`):** `bash scripts/cpanel-sync.sh` تا **`12/12 doctor` سبز** پیش رفت و `/api/system/llm-probe?chat_test=true&vision_test=true&reload_env=true` مقدار **`diagnosis_code="ok"`**, **`chat_test_ok=true`** (`306.8ms`) و **`vision_test_ok=true`** (`276.9ms`) را روی `Qwen-VL-30B` تأیید کرد.
- **ممیزی سخت‌گیرانهٔ امنیت، اسکیما و خطای کشف‌شده در لاگ زنده:**
  1. **رفع خطای `vlm-probe --no-think`:** افزودن `--think/--no-think` به `vlm-probe` و `enable_thinking` به `diagnose_llm_connectivity` و `/api/system/llm-probe` تا `scripts/cpanel-sync.sh` بدون خطا تا انتهای `seller-audit --page-id 1` اجرا شود.
  2. **شکار خطای زندهٔ «۵۰۰ تومن ← ۵۰۰» در `Qwen-VL-30B`:** در خروجی چت زنده، مدل روی «قیمت رژلب مای ۵۰۰ تومن» عدد `500` برگرداند. در `schema.py` همان گارد بازهٔ قیمت (`1,000 .. 5,000,000,000`) به `ProductItem` چندمحصوله اضافه شد، قانون صریح «۵۰۰ تومن = ۵۰۰٬۰۰۰» در `VLM_SYSTEM_PROMPT` تقویت شد و `format_validation_retry_reason` راهنمای سه-صفر را روی بازپرسی خودکار (`pipeline.py` و `vlm_bench.py`) قرار داد.
  3. **تکمیل زنجیرهٔ رسمی `@mmohebbi111` (`sync-official` ← `Qwen-VL`) + سپر امنیت و تولید:** `sync-official` اکنون قبل از فراخوانی `list_posts`, پیج رسمی (`username` + `account_id` + `ig_user_id`) را در SQLite ثبت می‌کند، وب‌هوک `action.list_posts` و دکمهٔ `sync-pending` عکس‌های پست را از URLهای عمومی (`_is_public_media_url` برای مسدودسازی کامل SSRF روی `127.0.0.1`/IPهای خصوصی/متادیتای ابری) دانلود و با `Qwen-VL-30B` استخراج می‌کنند، و بازاستخراج هرگز رکوردهای `seller_declared`/`voice_note`/`vlm_photo` را حذف نمی‌کند.
  4. **اندپوینت چندوجهی روز ۲ (`POST /api/seller/ingest-voice`) + سازگاری تولید Postgres:** ورود کاتالوگ از عکس محصول (تکی یا چندمحصوله) + ویس + متن از API و تب کاتالوگ `/dashboard` با تضمین وجود `Page` برای کلید خارجی و گارد سایز/پسوند فایل (`422`), همراه با انتخاب خودکار پیج در `seller-audit --page-id 0`.
  5. **ممیزی‌های قبلیِ `v0.9.2` (CI #53):** اسکریپت `scripts/cpanel-sync.sh`, قفل RFC 9421 روی کلاینت‌های ثبت‌شدهٔ A2A (`403` در امضای جعلی), تأیید سرور-به-سرور `ZarinpalGateway.verify_payment`, حذف هشدار `.getdata()` در Pillow 14 (`_img_pixels`), و گزارش صریح `lexicon_audit_law5_4` با **`dead_keys=[]` روی ۸۵ کلید**.

---

## گزارش جلسه — دور ۱۲ (`v0.9.4-sota`: تحلیل ریشه‌ای `ReadTimeout` روی `ai.aigrant.ir` + ردیابی `@mmohebbi111` و دستور `rehydrate-official`)

- **تحلیل خطای زنده cPanel روی `97b32c2`:** اجرای `bash scripts/cpanel-sync.sh` (`11/12` سبز), `sync-official` (`accepted: true, event_id=action_list_posts_93d7ce50-...`) و `vlm-gold` نشان داد:
  1. روی `https://ai.aigrant.ir/v1` اتصال TCP به `185.3.124.103:443` با `2.0ms` باز است، اما درخواست `GET /models` روی `ReadTimeout` گیر می‌افتد (`health()` قبلاً فقط ۵ ثانیه بدون بازتلاش صبر می‌کرد، `diagnose_llm_connectivity` خروجی خام `timeout_or_firewall` با `recommendations=[]` می‌داد و `vlm-gold` به اشتباه متن راهنمای WireGuard چاپ می‌کرد).
  2. همچنین لازم بود فرمت‌های تودرتوی وب‌هوک `action.list_posts` در Sendbox/Graph (`data.result.data`, `data.posts`, ...) از دست نروند و در `seller-audit` وضعیت واقعی صفحات/پست‌های خام/فایل‌های رسانه و آخرین وب‌هوک‌ها دیده شود.
- **اصلاحات مهندسی (`۲۰۰` تست سبز، `۷۷٫۹۰٪` پوشش، `۰` خطای `ruff`/`mypy`):**
  1. **`OpenAICompatProvider.health()` + `diagnose_llm_connectivity` (`packages/peyja/provider/llm.py`):** افزایش timeout پروب `/models` تا سقف ۱۲ ثانیه همراه با ۱ بار بازتلاش خودکار در `httpx.TimeoutException`؛ تشخیص دقیق `diagnosis_code="upstream_read_timeout"` هنگامی که `tcp_reachable=True` باشد ولی پاسخ HTTPS نرسد (با دستورهای مشخص تشخیص `curl -i --max-time 15`).
  2. **تفکیک راهنمای `vlm-gold` (`apps/cli/main.py`):** راهنمای WireGuard فقط برای آدرس‌های خصوصی/محلی نمایش داده می‌شود و برای دامنهٔ عمومی HTTPS راهنمای پروکسی/تونل بالادستی چاپ می‌گردد.
  3. **بازگشایی تودرتوی `action.list_posts` (`packages/peyja/loop/dispatcher.py`) + مشاهده‌پذیری و بازپخش (`apps/cli/main.py`):** افزودن `_extract_posts_list` بازگشتی در `ingest_official_posts_event`, افزودن بخش `db_observability` (تعداد `raw_items`، `media_files`، فهرست پیج‌ها و ۵ وب‌هوک اخیر) به `seller-audit`، و افزودن دستور **`rehydrate-official --page-id 0`** برای بازپخش وب‌هوک‌های ذخیره‌شدهٔ `action.list_posts`، دانلود عکس و استخراج کامل با `Qwen-VL-30B`.

---

## گزارش جلسه — دور ۱۳ (`v0.9.5-sota`: بنچمارک زنده `Qwen-VL-30B` روی ۹۷ نمونه + حذف رگرسیون ترکیبی + کالبدشکافی وب‌هوک `#42`)

- **نتیجه‌ی اجرای زنده روی cPanel (`3d3e14e`):**
  - `bash scripts/cpanel-sync.sh`: **`12/12 doctor` سبز**, `vlm-probe --chat-test --vision-test --no-think` هر دو موفق (`437.9ms` متن / `475.1ms` تصویر, `chat_price_toman_ok=true`).
  - `vlm-gold --gold evals/gold-100/samples.json --no-think -j 4`: **`۹۷/۹۷` کامل (`n_failed=0`, `coverage=100%`, `36.7s`, `p50=1275ms`, `thinking_calls=0`)**، اما دو نقص مهندسیِ مهم را آشکار کرد:
    1. **افت لایه‌ی ترکیبی (`hybrid_fuse_dict`):** با اینکه موتور آفلاین روی `dev (n=97)` به ۱۰۰٪ قیمت/نام/برند و ۹۹٪ دسته می‌رسید، در خروجی ترکیبی `category` به `95%` (`gold-020`, `gold-040`, `gold-058`, `gold-073`, `gold-022`), `name_accuracy` به `90%` و `brand_accuracy` به `97%` افت کرد.
    2. **دو ضعف در `Qwen-VL-30B` خالص + وب‌هوک `#42`:** VLM در ۲۹/۹۷ نمونه (از جمله `gold-093` برس فلکسی، `gold-095` ANTÉROS) امتناع کرد، ۳ قیمتِ ۲-۳ رقمی صریح (`قیمت محصول:۶۹`, `125`, `53`) را `null` برگرداند، و رویداد `WebhookEvent #42` (`action.list_posts`) بدون افشای خلاصهٔ `payload` در `rehydrate-official` به `0` پست ختم شد.
- **اصلاحات ریشه‌ای بر پایهٔ قوانین ۱ و ۴ و ۵ (`۲۰۱` تست سبز، `۷۸٫۰۱٪` پوشش، `۰` خطای `ruff`/`mypy`، کاملاً روی `dev` بدون دست‌زدن به `Batch-3`/`Batch-4`):**
  1. **ترکیب هوشمند ضدافت (`packages/peyja/extract/pipeline.py` & `catalog.py`):** افزودن `count_specific_category_signals`, `choose_hybrid_brand`, بهبود `choose_hybrid_category` و `prefer_product_name` (برقراری تعادل قطعی: واژگان صریح `CATEGORY_MAP`/`find_brand`/`find_product_name` و پست‌های غیرمحصولی بدون مشخصات توسط VLM خراب نمی‌شوند، ولی VLM برای عکس/محصولِ دیده‌نشده و سری لاتین کاملاً آزاد می‌ماند؛ همچنین افزودن `bb کرم`/`cc کرم` و `ساردل پاریس`/`کیکو`).
  2. **اصلاح ریشه‌ای پرامپت و اسکیمای `Qwen-VL-30B` (`schema.py` & `pipeline.py`):** تفکیک صریح `extraction_successful=false` (فقط غیرمرتبط، نه پستِ بدون قیمت)، rule شفاف اعداد ۲-۳ رقمی بعد از `قیمت محصول:` (×۱۰۰۰ ← `69000` / `125000` / `53000`), دسته‌بندیِ صریح ابزار مو (`haircare`) و دئوی بدن (`deo_fragrance` حتی زیر `#لوازم_بهداشتی`).
  3. **ردیابیِ رگرسیونِ هیبرید (`packages/peyja/vlm_bench.py`):** افزودن `_hybrid_regressions` در گزارش و `vlm-report.md` برای دیدبانی خودکار عدم افت لایهٔ ترکیبی نسبت به آفلاین.
  4. **کالبدشکافی کامل وب‌هوک `@mmohebbi111` (`dispatcher.py`, `crawler.py`, `apps/cli/main.py`):** افزودن `payload_summary` به `seller-audit`, لیست `skipped_webhooks` و پرچم اختیاری `--fallback-data-api` به `rehydrate-official`, پشتیبانی از ساختار گراف `edges/node` و بازیابی `ig_user_id` در `Crawler.crawl_page`.

---

## گزارش جلسه — دور ۱۴ (`v0.9.6-sota`: جهش `Qwen-VL-30B` + رفع ریشه‌ای کرالر Data-API PK + صفرشدن ۳ رگرسیون هیبرید + حفاظت چندرسانه‌ای)

- **نتیجه‌ی اجرای زنده روی cPanel (`610e78b`):**
  - `Qwen-VL-30B` خالص: قیمت **`100%`** (`+3.1%`), نام **`92.86%`** (`+11.9%`), دسته **`86.6%`** (`+3.1%`), برند **`79.49%`**, امتناع کاهش از `29` به `25`, کل بنچمارک ۹۷ نمونه در **`36.64s`** با **`0` شکست**؛ هیبرید به **`98%` دسته / `100%` برند / `100%` قیمت / `100%` بازیابی** رسید و تعداد افت‌های هیبرید از ۱۷ به فقط **۳ مورد (`gold-018`, `gold-080`, `gold-092`)** سقوط کرد.
  - **کشف ریشه‌ای کرالر `@mmohebbi111`:** در `--fallback-data-api` پروفایل با موفقیت ذخیره شد (`raw_items_count=1`) اما `fetched=0` ماند، چون `Crawler.crawl_page` به‌جای استفاده از `profile.ig_user_id` (`pk` واقعی Data API) از `page.ig_user_id` صفحهٔ رسمی (`17841429538161969` — شناسهٔ Graph API) برای درخواست `get_media_page` استفاده می‌کرد؛ و همچنین در وب‌هوک `#42` (`action_status=ok`, `posts_detected=0`) شکل داخلی `data.result` در خلاصه نمایش داده نمی‌شد.
- **اصلاحات مهندسیِ تکمیلی (`۲۰۱` تست سبز، `۷۸٫۴۵٪` پوشش، `۰` خطای `ruff`/`mypy`):**
  1. **`Crawler.crawl_page` (`packages/peyja/ingest/crawler.py`):** استفاده از `profile.ig_user_id` برای `get_media_page` بدون دست‌زدن به Graph `page.ig_user_id` رسمی + دو پشتیبان خودکار (`edge_owner_to_timeline_media.edges` داخل پروفایل و `get_media_by_username`) + گزارش `is_private`, `media_count`, `profile_pk` و `fallback_error`.
  2. **کالبدشکافی `data.result` و پروفایل (`dispatcher.py` & `apps/cli/main.py`):** افزودن `result_type`, `result_len`, `result_keys`, `result_preview` و `latest_profile` به `seller-audit`/`rehydrate-official`, افزایش عمق `_extract_posts_list` به ۸، و پشتیبانی از JSON-string تودرتو و فیلدهای `pk`/`code`/`caption_text`/`image_versions2`.
  3. **صفرشدن ۳ رگرسیون باقی‌مانده + حفاظت چنداسلایده (`catalog.py` & `pipeline.py`):**
     - رفع باگِ جداسازی پیشوند برندهای دوکلمه‌ای در `find_latin_series` با `_is_known_brand_phrase` (`Sardel Paris SPF 50+` دیگر `"Paris SPF"` نشت نمی‌دهد و `VERSACE DYLAN BLUE` همچنان `DYLAN BLUE` می‌ماند).
     - حفاظتِ `prefer_product_name` در برابر جمع محاوره‌ای/نبود فاصله (`اسپریای داو` → `اسپری`، `ضدآفتاب` → `ضد افتاب`) و در عین حال حفظ نام بصری اسلایدهای چندمحصوله (`gold-078` «ژل ابرو» به‌جای کلمهٔ «ادکلن» در کپشن معرفی، `gold-085` «سرم ضد جوش» به‌جای «عطر»).
     - رد قاطع مسابقات بدون قیمت حتی با ذکر نام برند در `choose_hybrid_category` (`gold-092` رمز آدرا → `None`)، و ارتقای شفافیت قواعد `VLM_SYSTEM_PROMPT` برای ریلزهای فروشگاهی و ابزار مو (`اتو مو / اتو موسافرتی`).

---

## گزارش جلسه — دور ۱۵ (`v0.9.7-sota`: کالبدشکافی لاگ‌های زندهٔ `0430a24`، چندوجهی بدون افت و ادغام چندمحصوله‌ای)

- **تحلیل ریشه‌ای لاگ‌های زندهٔ cPanel روی `0430a24` (`cpanel-sync`, `rehydrate-official`, `samples.json`, `batch2-multimodal-gold.json`):**
  1. **`batch2-multimodal-gold.json` روی cPanel کاملاً بدون تصویر اجرا شده بود (`prompt_tokens=270483` معادل دقیق بنچمارک متنی `7657` توکن/نمونه):** چون `data/` در `.gitignore` قرار دارد (و مخزن عمومی است و نباید تصاویر اسکرپ‌شده وارد git شوند)، پوشهٔ `data/media/` روی cPanel وجود نداشت و `_sample_image_paths` به‌طور خاموش `[]` برمی‌گرداند؛ علاوه‌بر این، سقف قبلی `max_images=8` روی کاروسل ۱۲اسلایدهٔ `gold-085` باعث ازدست‌رفتن ۴ اسلاید می‌شد.
  2. **افت لایهٔ هیبرید روی پست‌های چندمحصوله (`94%/88%` هیبرید vs `100%/100%` آفلاین):** در `hybrid_fuse_dict` و `process_raw_item` کافی بود VLM فقط ۱ آیتم جنریک برگرداند تا تمام فهرست دقیق آفلاین (مثلاً `32/32` آیتم روی `samples.json` و `gold-087`/`088`/`093`/`095`) بازنویسی شود؛ و `_hybrid_regressions` قبلاً افت `products_recall`/`products_precision` را گزارش نمی‌کرد.
  3. **خطای باقیماندهٔ `gold-055` + محافظِ `gold-022`/`073`/`083`:** `body_is_balanced_mixed` و `is_non_product_post` تنها بر اساس تعادل بدنه بدون بررسی نشانه‌های معرفی پیج یا تعادل کل کپشن عمل می‌کردند و ریلز تعاملی `gold-055` را حذف می‌کردند؛ از سوی دیگر در `hybrid_fuse_dict` آیتم placeholder مثل `{"name_fa": "محصول"}` باعث دورزدن سپر `1-1-1` در `gold-022` می‌شد.
  4. **۳ باگ واقعی مشاهده‌پذیری و داده از خروجی زندهٔ `@mmohebbi111`:**
     - صفحهٔ `@mmohebbi111` روی اینستاگرام واقعاً `0` پست دارد (`data.result={'data': [], 'paging': None}`, `follower_count=14`), اما `BoxApiDataProvider` با عملگر `or` مقدار `media_count=0` را به `None` تبدیل می‌کرد.
     - `_summarize_webhook_payload` روی وب‌هوک‌های `messaging` (`#47`) و `message_echoes` (`#49`) فیلد دیکشنری `data.message` را به‌عنوان `action_error` چاپ می‌کرد.
     - دستور `build` کل جدول `Product` را به‌جای فیلترکردن `Product.page_id == target_page.id` خروجی می‌داد و `_seller_report` کلید منسوخ `low_confidence` را می‌خواند.

- **اصلاحات مهندسی (همگی با تست اختصاصی و بدون هیچ دست‌زدن به `Batch-3`/`Batch-4` — `۲۰۲` تست سبز، `۷۸٫۵۴٪` پوشش، `۰` خطای `ruff`/`mypy`):**
  1. **محور چندمحصوله (`packages/peyja/extract/pipeline.py` & `vlm_bench.py`):** پیاده‌سازی `hybrid_fuse_products` (حفظ ستون فقرات قطعی آفلاین و غنی‌سازی ویژگی/قیمت از VLM، جایگزینی هوشمند در کاروسل بصری چندرسانه‌ای بدون قیمت متنی، فیلتر تکرار جنریک)، همگام‌سازی کامل با `process_raw_item`, و افزودن ردیابی افت `products_recall`/`products_precision` در `_hybrid_regressions` و `_to_pred`.
  2. **محور چندوجهی و تله‌متری تصاویر (`pipeline.py`, `vlm_bench.py`, `apps/cli/main.py`):** افزایش سقف نمونه‌برداری اسلایدها از `8` به `16` با رزولوشن تطبیقی `896px` برای >۸ اسلاید، ثبت آمار `samples_expecting_images` / `samples_with_images_attached` / `images_missing` + چاپ `warning` صریح هنگام نبود `data/media/` روی سرور، و ساخت بستهٔ gitignored فقط برای `dev` (`out/peyja-gold-dev-media.tar.gz`, `72` فایل، `11.12 MB`).
  3. **رفع ۱۰۰٪ `samples.json` (`97/97`) و محافظت غیرمحصولی (`pipeline.py`):** افزودن `_STORE_INTRO_CUE_RE` به `body_is_balanced_mixed` و `is_non_product_post` (نجات `gold-055` با حفظ `None` برای `gold-019`/`069`/`073`/`083`) و سخت‌گیرکردن `vlm_has_spec` در برابر `{"name_fa": "محصول"}` (`gold-022` → `None`).
  4. **اصلاحات مشاهده‌پذیری تولید (`boxapi_data.py`, `apps/cli/main.py`):** افزودن `_pick_int` برای حفظ `0` واقعی، جداسازی امن `dm_has_text`/`dm_is_echo` از `action_error`, افزودن `diagnosis_fa` در `rehydrate-official`, افزودن `--max-media` و اسکوپ `Product.page_id` در `build`, و اصلاح `human_review` در `_seller_report`.
  5. **تجربه‌ی بی‌نقص cPanel، موجودی ویدیویی و سخت‌سازی A2A (`v0.9.8-sota`):**
     - **همگام‌سازی خودکار از هر مسیر (`scripts/cpanel-sync.sh` و `scripts/peyja.sh`):** پشتیبانی از اجرا مستقیم از `~`، بازاجرای خودکار پس از `git pull` در صورت تغییر خود اسکریپت، نصب خودکار شیمِ سراسری `peyja` در `~/bin/peyja` و `~/.local/bin/peyja`، پشتیبانی از پرچم‌های `--rehydrate` و `--gold` و گزارش آمادهٔ وضعیت `data/media/`.
     - **ارتقای `stock_accuracy` روی `dev` به `96.97%` (`32/33`):** افزودن الگوی `محصولات ... ✅` (`gold-009` «محصولات داخل ویدیو✅» → `in_stock`).
     - **سخت‌سازی دروازهٔ `A2A` (`packages/peyja/agentic/a2a.py`):** تبدیل تمام ورودی‌های ناقص یا نامعتبر `negotiate_quote`/`accept_quote`/`discover_catalog` و `quantity <= 0` به `OrderError` تمیز (`HTTP 400`) به‌جای خطای ۵۰۰، سقفِ کریدور تخفیف و افزودن ممیزی `accept_quote` در `record_agent_audit`، به همراه همگام‌سازی `docs/ALGO-CRITIQUE.md`.

---

## گزارش جلسه — دور ۱۶ (`v0.9.9-sota`: ممیزی کامل روز ۲ + رفع باگ‌های استخراج، کش ویدیو، پل کارگر، ویترین `/catalog` و ورود صوتی Path B)

- **جمع‌بندی پیشرفت عملی روی cPanel (`4e9dc1c`):** `doctor` `12/12` سبز، اتصال زنده به `Qwen-VL-30B` (`264ms` متن / `260ms` تصویر)، `vlm-gold` روی `samples.json` در `38.8s` با **`100%` دقت ترکیبی در ۷ معیار کلیدی**؛ و تایید قطعی `@mmohebbi111` با `media_count=0` (`0` پست در اینستاگرام ← نیاز قطعی به Path B و راهنمای شفاف در ویترین).
- **ممیزی عمیق و اصلاحات ریشه‌ای روز ۲ (کاملاً تحت ایزولاسیون قانون ۵، صفر تماس با `Batch-3 test` و `Batch-4`):**
  1. **پایپ‌لاین استخراج و واژگان (`caption.py`, `price_parser.py`, `catalog.py`, `pipeline.py`):**
     - **حذف تداخل قیمت/تعداد عمده با `shades` (`caption.py`):** مسدودکردن پسوندهای `عددی`/`تایی`/`جین`/`بسته`/`تومن`/`تومنی` و پیشوندهای `حداقل خرید`/`قیمت عمده`/`قیمت تک`/`بسته` در `_extract_shades` (حذف کدهای کاذب مثل `24, 12, 63, 92, 37, 60`).
     - **اولویت قیمت تکیِ مصرف‌کننده + برچسب‌های عمده/تک (`price_parser.py`):** پشتیبانی از `قیمت تک / تکی / عمده / همکار` بدون نیاز اجباری به `:` و تقدم خودکار `قیمت تک` هنگام هم‌زمانی با قیمت بسته/جین چندتایی.
     - **رفع باگ موجودی و ترکیبیِ `"unknown"` (`pipeline.py`):** بررسی `_OUT_OF_STOCK_RE` (`❌اتمام موجودی❌`) پیش از `has_price` در `_infer_stock_state` و اصلاح باگ truthiness در `hybrid_fuse_dict` تا `"unknown"` از VLM روی `in_stock` قطعی غلبه نکند و `out_of_stock` حفظ شود.
     - **تفکیک مراقبت لب از مو و پوست (`pipeline.py` & `catalog.py`):** نگاشت عباراتی مثل `نرم کننده لب` / `لیپ بالم ... لباتونو آبرسانی میکنه` به `بالم لب` (`makeup`) در `_mask_lip_care_modifiers` بدون افزودن کلید مرده به `CATEGORY_MAP` (حفظ `dead_keys=[]` در قانون ۵.۴).
     - **پاک‌سازی کاراکترهای جهتی و برندهای ضدسانسور (`catalog.py` & `pipeline.py`):** نرمال‌سازی نقطه‌گذاری ضدسانسور فارسی (`شار.لوت تیلبری`، `د.یور`)، نگاشت `کیکو` ← `کیکو میلانو`، افزودن برندهای واقعی روز ۲ (`هدی موجی`, `آرتسکین`, `دودوگرل`, `مینی کویین`, `یانگمی`, `دیپ سنس`, `آیسول`, `آی پرایم`, ...) و حذف `\u2066–\u2069` در `_derive_title`.
  2. **چندوجهی بدون نیاز به `ffmpeg` + تکمیل `bridge-worker` و `vlm_bench`:**
     - افزودن کشف خودکار فریم‌ها و صوت پیش‌استخراج‌شده از `data/video_cache/raw_{id}/{frames,audio}` در `_collect_multimodal_inputs` (`pipeline.py`) و `fetch_pending_bridge_jobs` (`runtime/bridge.py`) و اتصال تصاویر به `bridge-worker` (`apps/cli/main.py`) + حل مسیرهای نسبی رسانه مستقل از CWD در `vlm_bench.py`.
     - آماده‌سازی بستهٔ ایزولهٔ تست (`out/peyja-batch3-test-media.tar.gz` با `118` فایل منحصربه‌فرد، `11.56 MB`، `۰` همپوشانی با `dev`) در کنار بستهٔ `out/peyja-gold-dev-media.tar.gz` (`72` فایل `dev`) و بازکردن خودکار در `scripts/cpanel-sync.sh`.
  3. **ویترین `/catalog`, `/marketplace` و کاکپیت `/dashboard` (Path B کامل):**
     - افزودن فیلتر `?page_id=` در `/catalog` و `/api/catalog` + نمایش تشخیصی دقیق صفحه‌های متصل (`@mmohebbi111 — ۰ پست خام · ۰ محصول`) و دکمهٔ مستقیم به Path B هنگام خالی بودن ویترین/بازارچه.
     - افزودن ورودی فایل صوتی (`dec-audio` → `audio_base64`) و کلید «انتشار فوری در `/catalog`» (`dec-confirm` → `auto_confirm`) در تب `t-catalog` داشبورد.
- **وضعیت گیت‌ها:** `ruff` و `mypy` (`69` فایل) سبز، تمام **`۲۰۵`** تست سبز (**`79.17%`** پوشش روی `peyja`)، و `dev` (`n=97`) با `100%` قیمت/دسته/ویژگی/بازیابی/نام/برند و `96.97%` موجودی (`dead_keys=[]` روی `۸۵` کلید).

---

## گزارش جلسه — دور ۱۷ (`v0.10.0-sota`: فوروارد دایرکت، Path B گفتاری تمیز و معماری ماژولار UI)

1. **استخراج Path B گفتاری، پاک‌سازی نام، حجم و بسته (`price_parser.py`, `pipeline.py`, `declared.py`, `media.py`):**
   - پارسر قیمت گفتاری فارسی کامل برای اعداد `۱..۹۹۹` + `و` پیوسته + ترکیب‌های میلیونی (`دویست`، `یک میلیون و دویست`)، پیشوندهای تک‌فروشی (`دونه ای`، `هر عدد`) و پسوند `تومنی`/`تومانی`.
   - استخراج ساختاریافته `pack_unit`/`pack_count`/`volume_ml` و پاک‌سازی نام محصول (`strip_price_pack_and_volume`، `build_clean_title_fa`) + fallback حجم از کپشن در `process_raw_item` و اتصال اختیاری `AI/Qwen` در مسیر متنی/صوتی Path B (`use_llm`، `_optional_healthy_ai`).
2. **کانال استخراج «فوروارد دایرکت» اینستاگرام (`dispatcher.py`, `boxapi_data.py`, `webhook.py`, `apps/api/seller.py`, `apps/cli/main.py`):**
   - کشف ریلز/پست/لینک فورواردشده در وب‌هوک‌های DM و `message_echoes` (`extract_forwarded_dm_items`، `ingest_forwarded_dm_events`)، آبرسانی با `get_media_by_shortcode`/`get_media_by_id`، ذخیره در `RawItem(kind="dm_forward")` و اتصال به کاتالوگ (`source_channel="dm_forward"`، `source_permalink`).
   - افزودن `POST /api/seller/sync-official-forwards`، بازپخش مکالمات رسمی در `peyja sync-official` / `peyja rehydrate-official` و ثبت شمارنده `dm_forward_count` در دیاگنوستیک صفحات.
3. **پکیج مستقل و ماژولار UI فارسی RTL (`packages/peyja/ui/*`):**
   - جداسازی تمام لایه‌های HTML از مسیرهای API به `peyja.ui.{theme,home,storefront,marketplace,dashboard,trust}` با تم `Obsidian & Jade`، سازگار با محیط بدون CDN/فونت بیرونی، مذاکره محتوای `GET /` (HTML در مرورگر و JSON برای کلاینت‌ها)، نشان «فوروارد دایرکت» و مشخصات بسته/حجم در `/catalog`، ضبط صدا و همگام‌سازی فوروارد در `/dashboard` و صفحات `/marketplace` و `/trust/{page_id}`.
4. **گیت کیفیت و پوشش تست (`tests/test_forwards_pathb_and_ui.py`):**
   - `ruff check`، `ruff format --check` (`108` فایل)، `mypy` (`76` فایل، `۰` خطا)، پوشش کل **`79.12%`** (بالاتر از کف `75%`) و ثبات `dev (n=97)` (`dead_keys=[]`).

---

## چه چیزی در هر مرحله با من است؟
- هر خطای ترمینال را بفرستید ← اصلاح و دستور اصلاحی می‌دهم.
- هر push جدید کد ← خودم CI را تا سبز شدن پیگیری می‌کنم (قانون ۲).
- نقشه‌ی کلی همیشه جلوی چشمم است (قانون ۳) — از مسیر خارج نمی‌شویم.

**مسیر بعد از این‌ها:** برچسب‌زنی کور بچ ۳ ← تست زنده‌ی Qwen و استقرار ← اولین فروشنده‌ی پایلوت پولی ← رشد چرخه‌ی ۴-سمتی. 💪
