# مغزِ هوشمندِ پیجا — مدلِ محلیِ Qwen (`qwen-local`)

> این API «مغزِ هوشمندِ سرور و هوشِ مصنوعیِ اصلی» ماست: **رایگان، روی سرورِ خودمان،
> بدونِ وابستگیِ بیرونی**. همه‌ی لایه‌های AI پیجا (استخراجِ VLM، و بعدتر ایجنت‌های
> پاسخ/DM) از یک دروازه‌ی واحد می‌گذرند: `peyja.provider.llm.get_ai_provider()`.

## ۱. مشخصات

| مورد | درگاه عمومی HTTPS (فعال روی cPanel و همه‌جا) | شبکهٔ داخلی WireGuard (پیش‌فرض کُد) |
|---|---|---|
| endpoint | `https://ai.aigrant.ir/v1` (باز برای همه بدون WireGuard) | `http://10.1.231.22:8000/v1` |
| مدل | `Qwen-VL-30B` (مدل بینایی-زبانی / چندوجهی) | `qwen3.6-35b-a3b` (`qwen-local`) |
| context | متغیر بر اساس درگاه | ۱۳۱٬۰۷۲ توکن |
| کلید (`QWEN_API_KEY`) | توکن Bearer در `.env` سرور (هرگز در Git ذخیره نشود) | خالی |

## ۲. معماری (چرا این‌طور)

```
apps (CLI/worker/loop) ──► get_ai_provider()  ──► QwenLocalProvider  ──► 10.1.231.22:8000/v1
                                │                       (OpenAICompatProvider)
                                └──► BoxApiAiProvider (پشتیبانِ خطِ ③)
```

- **`OpenAICompatProvider`** (`provider/llm.py`):
  - timeout سخت + retry نمایی برای 408/429/5xx/قطعی + احترام به Retry-After
  - **ضدِ تله‌ی پراکسی + WireGuard:** برای IPهای خصوصی/محلی (`10.x.x.x`, `127.0.0.1`)
    خودکار `trust_env=False` می‌شود تا `HTTP_PROXY`/`HTTPS_PROXY` سیستم ترافیکِ
    تونلِ WireGuard را نرباید
  - **مقاوم در برابر مدل‌های تفکرمحور (`<think>...</think>`):** بخشِ `<think>` حذف و شیءِ JSON با `JSONDecoder.raw_decode` از متنِ واقعی جدا می‌شود (حتی اگر داخل `<think>` علامت `{...}` باشد).
  - **مقاوم در برابر درگاه‌های مختلف (`chat_template_kwargs` / `response_format`):** اگر درگاهی (مانند `https://ai.aigrant.ir/v1` با `Qwen-VL-30B`) پارامتر غیرمتعارفِ `chat_template_kwargs` یا `response_format` را با کد `400/422` رد کند، کلاینت به‌طور خودکار آن را حذف و برای کل نشست بازتلاش موفق انجام می‌دهد.
  - **پشتیبانی یکپارچه از تست Vision (`--vision-test` / `vision_test=true`):** بررسی خودکار با تصویر ۶۴×۶۴ استاندارد (سازگار با انکودر پچ ۲۸×۲۸ مدل‌های `Qwen-VL`) برای راستی‌آزمایی واقعی چندوجهی.
  - تصویر با data URI داخلی (بدون URL منقضی‌شونده)
- **ایزولاسیونِ خرابی:** اگر مغز قطع باشد، `_vlm_extract_safe` بی‌صدا None برمی‌گرداند
  و خطِ استخراج با موتورِ regex ادامه می‌دهد — «شکستِ مغز ≠ شکستِ محصول».
- **تنظیمات** (env یا `.env`):

| متغیر | پیش‌فرض | معنا |
|---|---|---|
| `VLM_PROVIDER` | `qwen-local` | `qwen-local` \| `boxapi` |
| `QWEN_BASE_URL` | `http://10.1.231.22:8000/v1` | endpoint |
| `QWEN_MODEL` | `qwen3.6-35b-a3b` | نامِ مدل |
| `QWEN_API_KEY` | خالی | Bearer در صورت نیاز |
| `QWEN_TIMEOUT` | `120` | ثانیه |
| `QWEN_MAX_RETRIES` | `3` | تعدادِ retry |
| `QWEN_MAX_TOKENS` | `8192` | سقف توکن تا مدل روی چندمحصوله‌های شلوغ وسطِ `<think>` قطع نشود |
| `QWEN_JSON_MODE` | `false` | `response_format=json_object` (اگر سرور پشتیبانی کند) |
| `QWEN_ENABLE_THINKING` | خالی | `false` برای غیرفعال‌کردن تفکر در سرورهای vLLM/SGLang |
| `QWEN_VERIFY_SSL` | `true` | برای گواهی‌های SSL خودامضا موقتاً `false` |
| `QWEN_CUSTOM_HEADERS` | خالی | هدرهای اضافه برای پراکسی/کلودفلر به شکل JSON یا `K:V;K2:V2` |
| `WORKER_BRIDGE_TOKEN` | خالی | توکن امنیتی مسیرهای `/api/worker/bridge/*` برای حالت بدون تونل |

## ۲.۵. استقرار هاست اشتراکی cPanel و ابزار تشخیص و پل بدون تونل

- از آن‌جا که `10.1.231.22` روی WireGuard خصوصی قرار دارد، سرور اشتراکی cPanel (فاقد `root` و `TUN/TAP`) نمی‌تواند مستقیماً به آن وصل شود.
- تابع **`diagnose_llm_connectivity()`** در `packages/peyja/provider/llm.py` به‌طور خودکار محیط CageFS/Passenger را شناسایی و علت دقیق خطا را با کد مشخص (`private_ip_on_shared_cpanel`, `auth_failed`, `tls_error`, `timeout`, `model_missing`, `ok`) گزارش می‌کند.
- **مسیرهای API تست زنده روی خودِ سرور cPanel:**
  - `GET /api/system/llm-probe?chat_test=true` — تست شبکه، `/models` و در صورت فعال‌بودن `chat_test` یک درخواست واقعی `/chat/completions` همراه با تاخیر (`latency_ms`) و توصیه‌گر رفع خطا.
  - `POST /api/system/llm-test` — تست مستقیم هر پرامپت دلخواه از سمت سرور cPanel علیه مدل Qwen فعال.
  - `GET /api/worker/bridge/pending` و `POST /api/worker/bridge/submit` — پل ایمن و توکن‌محور برای اجرای `peyja bridge-worker` روی دستگاه محلیِ متصل به `qwen-local` بدون نیاز به بازکردن پورت ورودی (جزییات Nginx و راه‌اندازی کامل در `docs/DEPLOY-cpanel.md`).
  - فرمان‌های ارتقایافتهٔ CLI: `peyja vlm-probe --chat-test --base-url ... --insecure` (با بررسی هم‌زمان TCP/DNS و TLS/Auth) و دستور **`peyja configure-llm`** برای تنظیم ایمن `.env` + ریستارت خودکار Passenger (`tmp/restart.txt`) بدون آسیب به کلیدهای BoxAPI و اجرای **`peyja bridge-worker`** برای حالت بدون تونل.

## ۳. اثبات‌ها (قانون ۱، ۲، ۴، ۵)

- **۲۲ تستِ اختصاصی** (`tests/test_qwen_provider.py`) با **HTTP سرورِ زنده‌ی سازگار
  با OpenAI**: قراردادِ سیم، `<think>` حاوی `{...}`، قطعِ `<think>`، `reasoning_content`،
  خطای فوری 400، دورزدنِ پراکسی روی IP خصوصی، `enable_thinking`، امتناعِ آگاهانه
  بدونِ خطای بقاء (survivorship bias)، ازسرگیری‌پذیری، و اجرای سرتاسریِ CLI بدون `.env`.
- **`python -m peyja doctor --vlm`** سلامتِ مغز، تأخیر و انطباقِ نام مدل را بدون نیاز
  به کلیدهای `.env` می‌سنجد.

## ۴. بنچ‌مارکِ زنده — با اتصالِ WireGuard روی سیستمِ خودتان

> IPِ `10.1.231.22` داخلی است؛ **نیازی به ارسالِ فایل کانفیگ WireGuard نیست** (آن فایل
> کلیدِ خصوصیِ VPN شما را دارد). کافی است در کلاینت WireGuard سیستمِ خودتان متصل شوید
> و فرمان زیر را اجرا کنید:

### لینوکس / مک (Bash)

```bash
git clone https://github.com/mohebbibrothers/peyja-project.git ~/peyja-project 2>/dev/null || true
cd ~/peyja-project && git pull -q && \
python3 -m venv .venv && . .venv/bin/activate && pip install -q -e ".[dev]" && \
python3 -m peyja doctor --vlm && \
python3 -m peyja vlm-gold --fresh --no-think -j 2
```

### ویندوز (PowerShell)

```powershell
if (!(Test-Path "$HOME\peyja-project")) { git clone https://github.com/mohebbibrothers/peyja-project.git "$HOME\peyja-project" }
cd "$HOME\peyja-project"; git pull -q
python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -q -e ".[dev]"
python -m peyja doctor --vlm
python -m peyja vlm-gold --fresh --no-think -j 2
```

> نکته‌ی میدانی از بنچ‌مارک ۶۴تایی زنده روی `10.1.231.22`:
> - بدون `--no-think`، ۶۳/۶۳ فراخوانی وارد `<think>` شد (~۱٬۸۰۰ توکن تفکر در هر نمونه، `total_s=1912s`، `p50=13.3s` و شکست `gold-009` در سقف `4096`). با `--no-think -j 2` و سقف پیش‌فرض `8192` زمان اجرا به ۶۷–۷۲ ثانیه (`p50=1.8s`, خطای فنی `0`) رسید.
> - **دور ۴ (`spine-v0.4`):** پرامپت v4 (حذف امتناعِ غلطِ روتین پوستی + حفظ نام سری لاتین مثل `Rose Done`) + تلفیق غیرهمپوشان `hybrid_fuse_dict` (رسیدن به **۹۸.۴۴٪ دسته و ۱۰۰٪ قیمت/نام/برند/ویژگی** در بازپخش روی کش‌های دور ۲ و ۳) + اتصال خودکار تصاویر محلی `MediaFile` (تا ۲ تصویر زیر ۴ مگابایت) در `_vlm_extract_raw` با fallback خودکار به متنِ خالص در صورت پشتیبانی‌نکردن مدل از ورودی چندوجهی.
> - گزارش خروجی (`out/vlm-report.md`) هر سه ستون **آفلاین (Regex)**، **VLM خالص** و **پایپ‌لاین ترکیبی (Regex + VLM)** را هم‌زمان نشان می‌دهد.

خروجی:
- `out/vlm-predictions.json` — پیش‌بینیِ مغز + زمان و توکن هر نمونه (کشِ ازسرگیری‌پذیر؛
  نمونه‌های ناموفق در اجرای بعدی بدون `--fresh` خودکار دوباره تلاش می‌شوند)
- `out/vlm-report.md` — **گزارشِ مقایسه‌ایِ کامل + p50/p95 تأخیر + اختلاف‌های نقطه‌به‌نقطه**
- گزینه‌های مفید:
  - `--limit 5` — تستِ سریعِ ۵ نمونه‌ی اول در چند ثانیه پیش از اجرای کامل
  - `--no-think` — اگر پاسخ‌دهی کُند بود، حالت تفکر را خاموش می‌کند (در سرورهای vLLM/SGLang)
  - `-j 2` — اجرای ۲ درخواست هم‌زمان برای سرعت بیشتر
  - `--base-url` / `--model` — اگر در `/models` نامِ دیگری ثبت شده باشد

**کافی است** `out/vlm-report.md` (و در صورت امکان `out/vlm-predictions.json`) را
برای من بفرستید تا تحلیلِ منتقدِ بی‌رحم (قانون ۵) روی خروجیِ واقعیِ مدل انجام شود.

## ۵. عیب‌یابی

| نشانه | معنا | کار |
|---|---|---|
| `مغزِ هوشمند در دسترس نیست: ConnectError` | تونلِ WireGuard وصل نیست یا مسیر بسته است | اتصال WireGuard را چک کنید و `curl --noproxy '*' -s http://10.1.231.22:8000/v1/models` بزنید |
| با وجود اتصال WireGuard، timeout/502 می‌دهد | `HTTP_PROXY` سیستم مزاحم است | کدِ ما خودکار دور می‌زند؛ در `curl` هم `--noproxy '*'` بدهید |
| `مدل در /models نیست` / HTTP 404/400 | نامِ ثبت‌شده روی سرور فرق دارد | از خروجی `doctor --vlm` نام دقیق را بردارید و با `--model <id>` بدهید |
| مدل وسطِ `<think>` قطع شد | بودجه‌ی `max_tokens` کم بوده | `--max-tokens 8192` یا `--no-think` بگذارید |

## ۶. نقشه‌ی آینده (همین مغز)
- ایجنتِ پاسخِ خودکارِ DM (`loop/reply.py`) — همین provider
- طبقه‌بندِ «پستِ بدون محصول» (v0.3) — همین provider
- استخراجِ تصویرمحور (مدلِ vision در همان endpoint اگر اضافه شود — `extract_from_image` آماده است)
