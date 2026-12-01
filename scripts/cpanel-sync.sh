#!/usr/bin/env bash
# ── همگام‌سازی خودکار روی هاست cPanel (CloudLinux / Passenger) ──────────────
# قابل اجرا از هر مسیر (حتی از ~):
#   bash ~/peyja/scripts/cpanel-sync.sh
# گزینه‌های اختیاری:
#   --rehydrate   اجرای خودکار rehydrate-official --page-id 0 --fallback-data-api
#   --gold        اجرای خودکار بنچمارک زندهٔ Qwen-VL-30B روی samples.json (+ batch2 اگر تصاویر موجود باشد)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

RUN_REHYDRATE=0
RUN_GOLD=0
ORIG_ARGS=("$@")
for arg in "$@"; do
  case "$arg" in
    --rehydrate) RUN_REHYDRATE=1 ;;
    --gold) RUN_GOLD=1 ;;
    *) ;;
  esac
done

# ۱) یافتن و فعال‌سازی virtualenv خودکار (مسیرهای استاندارد CloudLinux یا .venv)
FOUND_VENV=""
if [ -n "${PEYJA_VENV:-}" ] && [ -f "${PEYJA_VENV}" ]; then
  FOUND_VENV="${PEYJA_VENV}"
elif [ -n "${HOME:-}" ] && [ -d "${HOME}/virtualenv" ]; then
  for act in $(ls -1r "${HOME}"/virtualenv/*/3.*/bin/activate 2>/dev/null || true); do
    if [ -f "$act" ]; then
      FOUND_VENV="$act"
      break
    fi
  done
fi
if [ -z "$FOUND_VENV" ] && [ -f "$REPO_ROOT/.venv/bin/activate" ]; then
  FOUND_VENV="$REPO_ROOT/.venv/bin/activate"
fi

if [ -n "$FOUND_VENV" ]; then
  # shellcheck disable=SC1090
  source "$FOUND_VENV"
  echo "✅ محیط مجازی فعال شد: $FOUND_VENV"
else
  echo "⚠️ هشدار: محیط مجازی پیدا نشد؛ از python جاری استفاده می‌شود." >&2
fi

echo "📥 دریافت آخرین تغییرات از origin/main ..."
PREV_SHA="$(git rev-parse HEAD 2>/dev/null || true)"
if ! git pull --ff-only origin main; then
  echo "❌ خطا در git pull --ff-only origin main (لطفاً وضعیت git status را در $REPO_ROOT بررسی کنید)." >&2
  exit 1
fi
NEW_SHA="$(git rev-parse HEAD 2>/dev/null || true)"

# اگر خودِ cpanel-sync.sh در همین pull به‌روزرسانی شده باشد، یک بار با نسخهٔ جدید بازاجرا می‌کنیم
if [ -z "${PEYJA_SYNC_REEXEC:-}" ] && [ -n "$PREV_SHA" ] && [ "$PREV_SHA" != "$NEW_SHA" ]; then
  if git diff --name-only "$PREV_SHA" "$NEW_SHA" | grep -qx "scripts/cpanel-sync.sh"; then
    export PEYJA_SYNC_REEXEC=1
    exec bash "$REPO_ROOT/scripts/cpanel-sync.sh" "${ORIG_ARGS[@]}"
  fi
fi

# ۲) اطمینان از نصب editable پکیج و وابستگی‌های کلیدی داخل virtualenv فعال
if ! python -c "import pathlib, peyja; assert pathlib.Path(peyja.__file__).resolve().is_relative_to(pathlib.Path(r'$REPO_ROOT').resolve())" >/dev/null 2>&1; then
  echo "📦 نصب/به‌روزرسانی editable پکیج پیجا داخل virtualenv فعال..."
  python -m pip install -q --no-build-isolation --no-deps -e . || true
fi
if ! python -c "import PIL, a2wsgi, httpx, sqlalchemy" >/dev/null 2>&1; then
  echo "📦 نصب/تکمیل وابستگی‌ها داخل virtualenv فعال..."
  python -m pip install -q --no-build-isolation -e . || python -m pip install -q pillow a2wsgi httpx
fi

# ۳) نصب خودکار شیمِ سراسری `peyja` در ~/bin و ~/.local/bin تا دستور peyja حتی از ~ کار کند
if [ -n "${HOME:-}" ]; then
  for bindir in "$HOME/bin" "$HOME/.local/bin"; do
    if mkdir -p "$bindir" 2>/dev/null && [ -w "$bindir" ]; then
      cat > "$bindir/peyja" <<EOF || true
#!/usr/bin/env bash
exec bash "$REPO_ROOT/scripts/peyja.sh" "\$@"
EOF
      chmod +x "$bindir/peyja" 2>/dev/null || true
    fi
  done
fi

# ۴) ریستارت خودکار Passenger تا کش تنظیمات (.env) و کد جدید بارگذاری شوند
mkdir -p "$REPO_ROOT/tmp"
touch "$REPO_ROOT/tmp/restart.txt"
echo "🔄 tmp/restart.txt لمس شد (Passenger reload)."

# ۵) بررسی کامل سلامت، تست متن+تصویر Qwen-VL-30B و گزارش آمادگی فروشگاه
echo "🩺 اجرای doctor ..."
bash "$REPO_ROOT/scripts/peyja.sh" doctor

echo "🧠 تست زنده Qwen-VL-30B (متن + تصویر ۶۴×۶۴) ..."
bash "$REPO_ROOT/scripts/peyja.sh" vlm-probe --chat-test --vision-test --no-think

echo "📊 گزارش ممیزی فروشنده (انتخاب خودکار صفحه) ..."
bash "$REPO_ROOT/scripts/peyja.sh" seller-audit --page-id 0

if [ "$RUN_REHYDRATE" -eq 1 ]; then
  echo "🔄 اجرای rehydrate-official ..."
  bash "$REPO_ROOT/scripts/peyja.sh" rehydrate-official --page-id 0 --fallback-data-api --max-media 10
fi

# ۵.۵) بازکردن خودکار آرشیو تصاویر در صورت موجود بودن در out/ (بدون نیاز به دستور دستی tar)
for tgz in "$REPO_ROOT/out/peyja-gold-dev-media.tar.gz" "$REPO_ROOT/out/peyja-batch3-test-media.tar.gz"; do
  if [ -f "$tgz" ]; then
    echo "📦 بازکردن آرشیو رسانه روی سرور: $(basename "$tgz") ..."
    tar -xzf "$tgz" -C "$REPO_ROOT" || true
  fi
done

MEDIA_COUNT=0
if [ -d "$REPO_ROOT/data/media" ]; then
  MEDIA_COUNT="$(find "$REPO_ROOT/data/media" -type f 2>/dev/null | wc -l | tr -d ' ')"
fi

if [ "$RUN_GOLD" -eq 1 ]; then
  echo "🧪 اجرای بنچمارک Qwen-VL-30B روی samples.json ..."
  bash "$REPO_ROOT/scripts/peyja.sh" vlm-gold --gold evals/gold-100/samples.json --no-think -j 4 --fresh --out out/vlm-dev-latest.json
  if [ "$MEDIA_COUNT" -gt 0 ]; then
    echo "🖼 اجرای بنچمارک چندوجهی با تصویر روی batch2-multimodal-gold.json ($MEDIA_COUNT فایل رسانه) ..."
    bash "$REPO_ROOT/scripts/peyja.sh" vlm-gold --gold evals/gold-100/batch2-multimodal-gold.json --no-think -j 4 --fresh --out out/vlm-batch2-latest.json
  else
    echo "⚠️ data/media روی این سرور خالی است؛ batch2 بدون تصویر اجرا نمی‌شود. ابتدا out/peyja-gold-dev-media.tar.gz را در $REPO_ROOT/out/ آپلود کنید." >&2
  fi
fi

echo ""
echo "ℹ️ وضعیت تصاویر چندوجهی (data/media): $MEDIA_COUNT فایل محلی"
echo "📌 دستورهای آمادهٔ کپی (از هر مسیر در ترمینال cPanel):"
echo "  bash $REPO_ROOT/scripts/peyja.sh rehydrate-official --page-id 0 --fallback-data-api --max-media 10"
echo "  bash $REPO_ROOT/scripts/peyja.sh vlm-gold --gold evals/gold-100/samples.json --no-think -j 4 --fresh --out out/vlm-dev-latest.json"
if [ "$MEDIA_COUNT" -gt 0 ]; then
  echo "  bash $REPO_ROOT/scripts/peyja.sh vlm-gold --gold evals/gold-100/batch2-multimodal-gold.json --no-think -j 4 --fresh --out out/vlm-batch2-latest.json"
  echo "  bash $REPO_ROOT/scripts/peyja.sh vlm-gold --gold evals/gold-100/batch3-gold.json --no-think -j 4 --fresh --out out/vlm-batch3-test.json"
else
  echo "  # برای بنچمارک تصویری: peyja-gold-dev-media.tar.gz (و در مرحله تست batch3-test-media.tar.gz) را در $REPO_ROOT/out/ بگذارید و اجرا کنید:"
  echo "  bash $REPO_ROOT/scripts/cpanel-sync.sh --gold"
fi
