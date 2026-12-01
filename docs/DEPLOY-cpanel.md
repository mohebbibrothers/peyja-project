# استقرار قطعی روی هاست cPanel (پارس‌هاست) — بر اساس مستندات رسمی

> بازنویسی‌شده پس از مطالعه‌ی کامل مستندات cPanel «Setup Python App» (CloudLinux/Passenger)
> و آموزش‌های رسمی هاست پایتون — دیگر حدسی در کار نیست.

## 🔑 یک حقیقت کلیدی (ریشه‌ی همه‌ی خطاهای قبلی)
در هاست‌های اشتراکی CloudLinux، پایتون **فقط از طریق virtualenv خودِ اپ** در ترمینال در دسترس است:
- پوشه‌های `/opt/alt/pythonXXX` دیده می‌شوند ولی باینری‌هایشان داخل قفس امنیتی (CageFS) اجرایی نیستند.
- مسیر **مستند و پشتیبانی‌شده**: ابتدا در cPanel اپ بسازید → cPanel دستور فعال‌سازی virtualenv را
  نشان می‌دهد (شکل: `source /home/USER/virtualenv/APP/3.x/bin/activate && cd /home/USER/APP`) →
  همان را Paste کنید. هرگز مسیر virtualenv را حدس نزنید — از صفحه‌ی اپ کپی کنید.

## گام ۱ — ساخت اپ (cPanel UI)
**Software → Setup Python App → Create Application**

| فیلد | مقدار |
|---|---|
| Python version | بالاترین موجود (۳.۱۲ یا ۳.۱۱) |
| Application root | `peyja` |
| Application URL | خالی (ریشه‌ی دامنه‌ی اصلی) یا kaveh185.n-cpanel.xyz |
| Application startup file | `passenger_wsgi.py` |
| Application Entry point | `application` |
| Passenger Log File | `logs/passenger.log` (توصیه‌شده) |

→ **CREATE** · سپس دستور «فعال‌سازی» بالای صفحه را **کپی** کنید.

## گام ۲ — ترمینال (دستور کپی‌شده از صفحه‌ی اپ!)
```bash
# ۱) دقیقاً همان دستوری که صفحه‌ی اپ نشان داد (مثال):
source /home/kavehncp/virtualenv/peyja/3.12/bin/activate && cd /home/kavehncp/peyja
# ✅ نشانه‌ی موفقیت: ابتدای prompt می‌شود (peyja:3.12)

# ۲) اگر cPanel فایل ورودی را جایگزین کرده بود، نسخه‌ی ما را برگردانید:
git checkout -- passenger_wsgi.py

# ۳) فایل تنظیمات (.env) — بلوک cat heredoc طبق progress-report

# ۴) نصب وابستگی‌ها
pip install -e .
# (جایگزین بدون ترمینال: دکمه‌ی «Run Pip Install» با requirements.txt)

# ۵) همگام‌سازی ۱دستوری پس از هر تغییر کد روی cPanel (قابل اجرا حتی مستقیم از ~؛ بدون هیچ مسیر ثابت):
bash /home/kavehncp/peyja/scripts/cpanel-sync.sh
# (خودکار وارد ریشه مخزن می‌شود، virtualenv را فعال می‌کند، git pull می‌زند،
#  شیمِ `peyja` را در ~/bin و ~/.local/bin می‌سازد، tmp/restart.txt را لمس می‌کند،
#  و doctor + vlm-probe --chat-test --vision-test + seller-audit را اجرا می‌کند.
#  با پرچم‌های `--rehydrate` و `--gold` می‌توانید هم‌زمان بنچمارک را هم اجرا کنید.)
```

## گام ۳ — راه‌اندازی و آزمون
1. در صفحه‌ی اپ: **Restart** (آیکون دایره‌ای) — Passenger اپ را با virtualenv خودش بالا می‌آورد.
2. `https://kaveh185.n-cpanel.xyz/health` → باید `{"status":"ok"...}` بدهد.

## عیب‌یابی (از مستندات)
| خطا | معنا | راه‌حل |
|---|---|---|
| `python3: command not found` | virtualenv فعال نیست | دستور فعال‌سازی صفحه‌ی اپ را Paste کنید |
| ۵۰۳ Service Unavailable | اپ Start نشده یا import خطا | Setup Python App → Start/Restart؛ لاگ Passenger |
| ۵۰۲/ImportError | اشتباه در passenger_wsgi.py | `git checkout -- passenger_wsgi.py` سپس Restart |
| `No module named ...` | بسته خارج از virtualenv نصب شده | حتماً بعد از activate نصب کنید |
| `no such table` | جداول ساخته نشده | `python -m apps.cli.main doctor` یک بار اجرا شود |
| `ERR_CONNECTION_CLOSED` / باز نشدن دامنه | معمولاً **DNS دامنه ثبت نشده (NXDOMAIN)** یا SSL | اول `curl -sk -H "Host: DOMAIN" https://127.0.0.1/health` روی خود سرور؛ اگر پاسخ داد = فقط DNS/SSL دامنه خراب است → تیکت میزبان یا دامنه‌ی اختصاصی + AutoSSL |

## تشخیص DNS از بیرون (تجربه‌ی واقعی ۲۰۲۶-۱۱)
دامنه‌ی موقت `kaveh185.n-cpanel.xyz` هنگام استقرار، **NXDOMAIN** بود (تأیید با Google/Cloudflare DoH).
آزمون محلی روی سرور (`curl -k -H "Host: ..." https://127.0.0.1/health`) سلامت اپ را از خرابی DNS جدا می‌کند.
برای وب‌هوک BoxAPI حتماً HTTPS معتبر لازم است ← دامنه‌ی اختصاصی + AutoSSL مسیر پایدار است.

## سناریوی «۴۰۴ استاتیک cPanel» (تجربه‌ی واقعی)
اگر آزمون محلی، صفحه‌ی ۴۰۴ استاندارد cPanel برگرداند (نه JSON):
- ⚠️ **اول منفی کاذب را حذف کنید:** نام‌های مجازی cPanel روی IP عمومی سرور bind می‌شوند؛
  آزمون با `127.0.0.1` ممکن است به vhost پیش‌فرض بخورد و ۴۰۴ کاذب بدهد.
  آزمون معتبر از **بیرون** (بدون نیاز به DNS — روی سیستم خودتان؛ IP را از Shared IP بگیرید):
  `curl -k --resolve kaveh185.n-cpanel.xyz:80:85.198.13.88 http://kaveh185.n-cpanel.xyz/health`
- اگر آزمون بیرونی هم ۴۰۴ داد: وب‌سرور به اپ **نمی‌رساند** — مراحل رفع:
  Setup Python App → Edit اپ → فیلد **Application URL** = دامنه (+ مسیر `/` به‌صورت صریح) → Save → Restart.
  سپس `~/public_html/.htaccess` را ببینید: باید حاوی `PassengerAppRoot`/`PassengerBaseURI` باشد؛
  اگر نبود، خودتان بنویسید (الگو در همین سند) و دوباره Restart کنید.

## رفع DNS بدون تیکت (بدون خرید دامنه)
> ⚠️ **درس طلایی (تجربه‌ی واقعی):** IP رکورد مادر (`n-cpanel.xyz` → 85.158.145.202) **IP وبِ حساب نیست!**
> vhost هر حساب cPanel روی **IP اشتراکی خودش** bind می‌شود (در این هاست: `85.198.13.88` — از PTR هم مشخص است: `mail.client.nitrocpanel.ir`).
> مرجع قطعی: cPanel → **General Information → Shared IP Address**. اگر DNS به IP اشتباه اشاره کند، همیشه ۴۰۴ می‌گیرید
> حتی وقتی اپ کاملاً سالم است (دقیقاً همان چیزی که برای ما اتفاق افتاد!).

1. **Zone Editor** (cPanel → Domains → Zone Editor): اگر زون `kaveh185.n-cpanel.xyz` هست،
   رکورد **A** اضافه کنید: مقدار = **Shared IP** (`85.198.13.88`).
2. اگر زون نبود: **دامنه‌ی رایگان `nip.io`** — هر زیردامنه‌ی شکل-IP به همان IP resolve می‌شود:
   `85.198.13.88.nip.io` را در cPanel → Domains → Create a New Domain اضافه کنید،
   Application URL را روی آن بگذارید، سپس **SSL/TLS Status → Run AutoSSL**.
3. راه پایدار بلندمدت: دامنه‌ی اختصاصی + AutoSSL.
4. نکته‌ی AutoSSL: صدور Let's Encrypt نیاز به تأیید مالکیت (DCV) دارد؛ اگر اعتبارسنجی HTTP از خارجِ ایران
   به سرور نرسد، cPanel برای زون‌های روی NS خود هاست معمولاً **DCV از طریق DNS** را جایگزین می‌کند؛
   اگر AutoSSL خطا داد، خروجی «SSL/TLS Status → Certificate Status» را بفرستید.

## ⏰ سناریوی پنجم: انحراف ساعت سرور (Clock Skew)
اگر در صفحه‌ی خطای سرور تاریخ میلادی متفاوتی با امروز دیدید (مثلاً چند روز جلو)، یعنی **ساعت میزبان منحرف است**.
این برای تأیید HMAC وب‌هوک BoxAPI (پنجره‌ی ۳۰۰ ثانیه) کشنده است: همه‌ی رویدادها reject می‌شوند.
`doctor` انحراف را در ردیف «ساعت سرور» گزارش می‌کند. رفع (بدون تیکت — ساعت هاست اشتراکی قابل تغییر نیست):

```bash
cd /home/kavehncp/peyja
echo 'WEBHOOK_TOLERANCE_SECONDS=604800' >> .env   # ۷ روز؛ ≥ انحراف + ۳۰۰
```

سپس Setup Python App → **Restart**. هزینه‌ی امنیتی: بازپخش رویدادهای قدیمی در همان بازه ممکن می‌شود؛
در production با سرور اختصاصی، ساعت را با `chrony` همگام و مقدار را به ۳۰۰ برگردانید.

## سناریوی ششم: زون درست، ولی «تفویض» در زون مادر خراب (تجربه‌ی واقعی — مهم‌ترین درس)
علائم: Zone Editor زون دامنه را با رکورد A درست نشان می‌دهد، ولی دامنه در DNS عمومی **NXDOMAIN** است.
تشخیص قطعی (بدون تیکت — با کوئری خام UDP به خود سرور DNS مرجع):

```python
# کوئری مستقیم به NS مرجع زون مادر — اگر NXDOMAIN داد یعنی تفویض (NS) برای زیردامنه وجود ندارد
# (نمونه‌ی واقعی: زون مادر n-cpanel.xyz روی ns1.85-158-145-202.cprapid.com میزبانی می‌شود
#  اما زون مشتری روی ir1/ir2.main-dns-cloud.xyz (= IP وب خود حساب) — و تفویض بین این دو ثبت نشده)
```

- **رکورد A شما ممکن است بی‌نقص باشد** (`kaveh185.n-cpanel.xyz.` ← IP اشتراکی)؛ مقصر فقط نبودِ
  رکوردهای NS (تفویض) در زون مادر است که **فقط مدیر هاست** می‌تواند اضافه کند.
- رکوردهای NS داخل زونِ خودتان (مثل `ir1/ir2.main-dns-cloud.xyz`) را با NSهای ثبت‌شده در **رجیستریِ دامنه‌ی مادر** مقایسه کنید؛
  اگر متفاوت باشند و تفویضی در کار نباشد، هیچ‌کس در دنیا به سرور DNS شما نمی‌رسد.
- **دامنه‌ی رایگان هاستی (`*.n-cpanel.xyz`) با این ساختار قابل‌رفع نیست** ← مسیر پایدار:
  دامنه‌ی اختصاصی با NS = `ir1.main-dns-cloud.xyz` / `ir2.main-dns-cloud.xyz` (مقدارها در همان صفحه‌ی Zone Editor).

### خطای XID هنگام افزودن دامنه‌ی nip.io
cPanel هنگام «Create a New Domain» (حالت Registered Domain) بررسی می‌کند NS دامنه به سرور خودش اشاره کند؛
`nip.io`/`sslip.io` این شرط را رد می‌کنند. راه‌های دور زدن:
1. رادیوی **«Choose a domain later»** (دامنه‌ی موقت) — بدون بررسی NS؛ نام موقتِ ساخته‌شده معمولاً
   از DNS خود هاست resolve می‌شود (برای تست/راه‌اندازی اولیه عالی است).
2. دامنه‌ی اختصاصی با NSهای `ir1/ir2.main-dns-cloud.xyz` ← بررسی cPanel پاس می‌شود + AutoSSL
   با DCV از DNS (ثبت TXT روی همان سرور DNS) کار می‌کند — حتی اگر HTTP از خارج مسدود باشد.
3. در production جلوی همه‌چیز **Cloudflare (رایگان)** بگذارید — دقیقاً الگوی خودِ سایت هاست (`nitrocpanel.ir`).

## سناریوی هفتم: صفحه‌ی «428 Technical Domain» روی دامنه‌های موقت cpanel.site
دامنه‌های موقت (`*.cpanel.site`) در مرورگر یک صفحه‌ی هشدار cPanel نشان می‌دهند
(«این دامنه فنی است و هرگز برای سایت‌های زنده استفاده نمی‌شود»). رفع برای انسان:
تیک «Dismiss this warning for 90 days» + دکمه‌ی **Continue** (URL و query حفظ می‌شود).
نکته‌ی حیاتی: این هشدار مخصوص **مرورگرها** است؛ ترافیک سرور-به-سرور (curl / وب‌هوک BoxAPI)
باید مستقیم به اپ برسد — با آزمون POST با امضای نادرست تأیید کنید (انتظار: JSON خطای ۴۰۱ اپ، نه HTML).
برای production هرگز روی دامنه‌ی موقت نمانید ← دامنه‌ی اختصاصی + AutoSSL (سناریوی ۶).

## نکات معماری
- Passenger فقط WSGI می‌فهمد ← `a2wsgi.ASGIMiddleware` در `passenger_wsgi.py` پل ASGI است.
- دیتابیس: SQLite (فایل `data/app.db` داخل ریشه‌ی اپ) — مناسب هاست اشتراکی؛ بعداً Postgres.
- بعد از هر `git pull` روی هاست: `pip install -e .` (اگر وابستگی عوض شده) + **Restart**.
- ⚠️ **قانون فرمان‌ها:** هر نشست SSH تازه = venv غیرفعال؛ اگر پرامپت `(peyja:3.12)` را نمی‌بینید،
  `python` در دسترس نیست (`command not found`) و ممکن است دیتابیس اشتباه (از `~`) خوانده شود.
  **راه بدون‌خطا:** فقط اسکریپت واحد را بزنید (فعال‌سازی venv و `cd` خودکار):
  `bash /home/kavehncp/peyja/scripts/peyja.sh doctor` — و مثلاً
  `bash /home/kavehncp/peyja/scripts/peyja.sh selftest-webhook --url https://<دامنه>/webhooks/boxapi`.
  ⚠️ **هرگز placeholder (مثل `<شناسه>`) داخل فرمان واقعی نگذارید** — شل آن را ریدایرکت می‌خواند
  (`bash: شناسه‌ی: No such file` — تجربه‌ی ۱۴۰۵/۰۹/۰۵). فرمان‌ها یا مقدار قطعی دارند
  (مثلاً `--to 1644835217375880`) یا مقدار را خودشان استخراج می‌کنند.

---

## چک‌لیست «پیش از تست دی‌ام واقعی» (جمع‌بندی ۱۴۰۵/۰۹/۰۵ — درس‌های گیت حلقه‌ی رسمی)

قبل از فرستادن دی‌ام واقعی، این ۴ مورد حتماً سبز باشند وگرنه «پاسخ خودکار» نمی‌رود:

1. **ورودی CLI:** `python -m peyja --help` باید کار کند (`packages/peyja/__main__.py` — قبلاً نبود و
   «No module named peyja.__main__» می‌داد). تست رگرسیون: `tests/test_cli_entry.py`.
۲. **`BOXAPI_WEBHOOK_SECRET`** (یا `WEBHOOK_SECRET`) در `.env` باید مو‌به‌مو مقدار «نمایش Webhook Secret» پنل BoxAPI باشد؛
   توکن ارسال (`BOXAPI_API_KEY`) هم باید «توکن دسترسی» پنل باشد (X-Api-Key)، و `APP_URL` و `BOXAPI_DOMAIN` باید به آدرس واقعی cPanel شما (نه آدرس قبلی `ngrok-free.dev`) اشاره کنند.
۳. **`AUTO_REPLY_TEXT` و `CATALOG_AUTO_REPLY`** در `.env` باید تنظیم شوند — **خالی/False = فقط پیش‌نویس در لاگ (بدون ارسال واقعی)**:
   - `CATALOG_AUTO_REPLY=true` برای پاسخ مدرک‌محور از کاتالوگ (در DM و `private_reply` روی کامنت)
   - `AUTO_REPLY_TEXT="سلام 🌸 پیام شما ثبت شد؛ برای قیمت و سفارش همینجا راهنمایی‌تان می‌کنیم."` برای پیام‌های عمومی
   بعد از هر تغییر `.env` → در cPanel حتماً **Restart** بزنید.
۴. **selftest با شکل واقعی:** `bash /home/kavehncp/peyja/scripts/peyja.sh selftest-webhook --url https://<دامنه>/webhooks/boxapi`
   باید HTTP 200 + event + message + window بدهد (payload آن حالا انولوپ واقعی `data.messaging[]` است).
۵. **کرالر سبک اینستاگرام با اکانت تستی برای بچ ۲:** برای جمع‌آوری داده‌ی اینستاگرام فروشگاه‌های جدید از `scripts/ig_lite_browser.js` (در مرورگر) یا `bash /home/kavehncp/peyja/scripts/peyja.sh crawl-ig-lite --sessionid "..."` و سپس `ingest-ig-raw ig-batch2-raw.json --build-holdout` استفاده کنید.

نکته‌ی عملیاتی: بعد از selftest ممکن است در لاگ «ارسال پاسخ خودکار ناموفق» ببینید — برای گیرنده‌ی
مصنوعیِ selftest طبیعی و بی‌اهمیت است؛ مهم HTTP 200 و ثبت event/message است.

---

## اتصال هاست اشتراکی cPanel به مدل Qwen و تست از داخل سرور

### مسیر اصلی (درگاه عمومی HTTPS — مثل `https://ai.aigrant.ir/v1` با مدل `Qwen-VL-30B`)
اگر مدل شما از اینترنت با HTTPS روی پورت ۴۴۳ در دسترس است (بدون نیاز به WireGuard یا راه‌اندازی پروکسی):

۱. با دستور امن `configure-llm` در ترمینال cPanel تنظیمات را بنویسید، Passenger را ریستارت کنید و همان لحظه تست چت + Vision بگیرید (بدون آسیب به کلیدهای BoxAPI):

```bash
bash /home/kavehncp/peyja/scripts/peyja.sh configure-llm \
  --base-url "https://ai.aigrant.ir/v1" \
  --model "Qwen-VL-30B" \
  --api-key "YOUR_QWEN_API_KEY" \
  --no-think
```

*(توضیح: از آن‌جا که برخی درگاه‌های عمومی OpenAI-compat پارامتر `chat_template_kwargs` را نمی‌پذیرند، `OpenAICompatProvider` در صورت دریافت `400/422` به‌طور خودکار آن را حذف و درخواست را بی‌صدا بازتلاش می‌کند. اگر درگاه فقط روی شبکه داخلی شرکت با IP خصوصی `10.1.231.22` باشد، راهنمای Reverse Proxy روی پورت ۴۴۳ یا پل بدون تونل در بخش بعدی آورده شده است.)*

### مسیر جایگزین (در صورت استفاده از IP خصوصی `10.1.231.22:8000` بدون اینترنت): Reverse Proxy روی `:443`
۱. روی سرور/ریلیِ دارای دسترسی به `10.1.231.22:8000` یک reverse proxy Nginx روی پورت استاندارد **۴۴۳** بگذارید:

```nginx
server {
    listen 443 ssl http2;
    server_name llm.yourdomain.ir;
    # ssl_certificate ...; ssl_certificate_key ...;

    # محدودیت IP به سرور cPanel (اختیاری ولی بسیار امن)
    allow 85.198.13.88;
    deny all;

    location /v1/ {
        if ($http_authorization != "Bearer CHANGE_ME_STRONG_SECRET") { return 401; }
        proxy_pass http://10.1.231.22:8000/v1/;
        proxy_http_version 1.1;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
```

۲. در ترمینال cPanel یا با فایل `.env` به شکل خودکار (بدون دست‌کاری دستی و بدون آسیب به کلیدهای BoxAPI) تنظیم و هم‌زمان ریستارت و تست کنید:

```bash
bash /home/kavehncp/peyja/scripts/peyja.sh configure-llm \
  --base-url "https://llm.yourdomain.ir/v1" \
  --api-key "CHANGE_ME_STRONG_SECRET" \
  --no-think
```

یا اگر می‌خواهید دستی در `/home/USER/peyja/.env` بگذارید، این خط‌ها را اضافه کنید:

```env
VLM_PROVIDER=qwen-local
QWEN_BASE_URL=https://llm.yourdomain.ir/v1
QWEN_API_KEY=CHANGE_ME_STRONG_SECRET
QWEN_MODEL=qwen3.6-35b-a3b
QWEN_ENABLE_THINKING=false
QWEN_TIMEOUT=90
QWEN_VERIFY_SSL=true
```

۳. **گام حیاتی (هرگز فراموش نشود):** پس از ویرایش `.env`، حتماً Passenger را ریستارت کنید تا کشِ تنظیمات (`@lru_cache` روی `get_settings()`) پاک شود:

```bash
touch /home/USER/peyja/tmp/restart.txt
# یا در پنل cPanel → Setup Python App → Restart
```

۴. **تست مستقیم از داخل سرور cPanel (۳ روش فوری):**
   - از ترمینال cPanel:
     ```bash
     bash /home/USER/peyja/scripts/peyja.sh doctor
     bash /home/USER/peyja/scripts/peyja.sh vlm-probe --chat-test
     ```
   - از مرورگر / `curl` روی دامنه‌ی خود اپ:
     - بررسی وضعیت و کد عیب‌یابی: `GET https://YOUR_CPANEL_DOMAIN/api/system/llm-probe?chat_test=true`
     - تست پرامپت واقعی استخراج/چت روی مدل محلی از داخل cPanel:
       ```bash
       curl -s -X POST https://YOUR_CPANEL_DOMAIN/api/system/llm-test \
         -H "Content-Type: application/json" \
         -d '{"prompt":"قیمت این سرم ۵۵۰ تومنه؛ فقط JSON برگردون","json_mode":true}'
       ```

### مسیر دوم (بدون باز کردن هیچ پورت ورودی و بدون پراکسی): پل کارگر بدون تونل (`Zero-Tunnel Split-Brain Bridge`)
اگر اصلاً نمی‌خواهید به سرور GPU یا شبکهٔ شرکت آدرس اینترنتی بدهید:
۱. در `.env` هاست cPanel یک توکن امنیتی بسازید و Passenger را ریستارت کنید:
   ```env
   WORKER_BRIDGE_TOKEN=CHANGE_ME_BRIDGE_SECRET
   ```
   (اگر `WORKER_BRIDGE_TOKEN` خالی باشد، کلید `BOXAPI_WEBHOOK_SECRET` پس از حذف پیشوند `whsec_` و در غیر این صورت `QWEN_API_KEY` به‌عنوان توکن پل پذیرفته می‌شود؛ اگر هیچ‌کدام تنظیم نشود، مسیر پل برای امنیت با کد `401` قفل می‌ماند.)
۲. روی کامپیوتر/سرورِ محلیِ خودتان (که به `10.1.231.22:8000` وصل است) فقط یک بار اجرا کنید:
   ```bash
   python -m peyja bridge-worker \
     --server https://YOUR_CPANEL_DOMAIN \
     --token CHANGE_ME_BRIDGE_SECRET \
     --limit 10 \
     --once
   ```
   در این حالت کامپیوتر محلی خودش اتصال خروجی HTTPS به cPanel باز می‌کند (`GET /api/worker/bridge/pending`)، پست‌های استخراج‌نشده را از cPanel می‌گیرد، با `qwen-local` تحلیل می‌کند و نتیجهٔ دقیق را به `POST /api/worker/bridge/submit` روی cPanel تحویل می‌دهد تا عیناً از فیلتر `ExtractionPipeline` و `Evidence` عبور کند.

---

## همگام‌سازی خودکار، آرشیو تصاویر چندوجهی (`batch2` / `batch3`) و ورود سریع بدون پست (`Path B`)

۱. **به‌روزرسانی، تست زنده Qwen و گزارش وضعیت در هر لحظه (از هر پوشه حتی `~`):**
   ```bash
   bash /home/kavehncp/peyja/scripts/cpanel-sync.sh
   ```
۲. **اجرای بنچمارک چندوجهی با تصویر (`batch2` توسعه و `batch3` تست روز ۲):**
   فایل‌های رسانه‌ی اینستاگرام به‌دلیل حجم و کپی‌رایت در مخزن Git نیستند.
   - فایل‌های `out/peyja-gold-dev-media.tar.gz` (`dev` شامل `samples.json` + `batch2`) و `out/peyja-batch3-test-media.tar.gz` (`test` روز ۲، با `۰` همپوشانی با `dev`) را از محیط workspace در مسیر `/home/kavehncp/peyja/out/` آپلود کنید (از طریق File Manager پنل cPanel یا `scp`).
   - سپس همین دستور ساده آن‌ها را خودکار باز و بنچمارک زنده را اجرا می‌کند:
     ```bash
     bash /home/kavehncp/peyja/scripts/cpanel-sync.sh --gold
     # و سپس برای ارزیابی یک‌بارهٔ روز ۲ روی Batch-3 با تصویر:
     bash /home/kavehncp/peyja/scripts/peyja.sh vlm-gold --gold evals/gold-100/batch3-gold.json --no-think -j 4 --fresh --out out/vlm-batch3-test.json
     ```
۳. **اگر صفحهٔ اینستاگرام هنوز ۰ پست دارد (مثل `@mmohebbi111` با `media_count=0`):**
   - مستقیم وارد **`https://YOUR_CPANEL_DOMAIN/dashboard`** شوید و در تب **«کاتالوگ ۱۰ثانیه‌ای + ورود اعلامی»** لیست متنی، عکس قفسه یا فایل صوتی (ویس) را با تیک **«انتشار فوری در `/catalog`»** ثبت کنید تا در جا وارد `/catalog`، `/marketplace` و `/.well-known/ucp` شود.

