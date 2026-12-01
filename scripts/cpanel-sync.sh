#!/usr/bin/env bash
# ── همگام‌سازی خودکار روی هاست cPanel (CloudLinux / Passenger) ──────────────
# بدون نیاز به حدس زدن مسیر خانه یا نسخه پایتون:
#   bash scripts/cpanel-sync.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# ۱) یافتن و فعال‌سازی virtualenv خودکار (مسیرهای استاندارد CloudLinux یا .venv)
FOUND_VENV=""
if [ -n "${PEYJA_VENV:-}" ] && [ -f "${PEYJA_VENV}" ]; then
  FOUND_VENV="${PEYJA_VENV}"
elif [ -d "${HOME:-}/virtualenv" ]; then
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
git pull --ff-only origin main

# ۲) نصب خودکار وابستگی‌های missing (مثل pillow) دقیقاً داخل همین virtualenv فعال
if ! python -c "import PIL, a2wsgi, httpx, sqlalchemy" >/dev/null 2>&1; then
  echo "📦 نصب/تکمیل وابستگی‌ها داخل virtualenv فعال..."
  python -m pip install -q --no-build-isolation -e . || python -m pip install -q pillow a2wsgi httpx
fi

# ۳) ریستارت خودکار Passenger تا کش تنظیمات (.env) و کد جدید بارگذاری شوند
mkdir -p "$REPO_ROOT/tmp"
touch "$REPO_ROOT/tmp/restart.txt"
echo "🔄 tmp/restart.txt لمس شد (Passenger reload)."

# ۴) بررسی کامل سلامت، تست متن+تصویر Qwen-VL-30B و گزارش آمادگی فروشگاه
echo "🩺 اجرای doctor ..."
bash "$REPO_ROOT/scripts/peyja.sh" doctor

echo "🧠 تست زنده Qwen-VL-30B (متن + تصویر ۶۴×۶۴) ..."
bash "$REPO_ROOT/scripts/peyja.sh" vlm-probe --chat-test --vision-test --no-think

echo "📊 گزارش ممیزی فروشنده (انتخاب خودکار صفحه) ..."
bash "$REPO_ROOT/scripts/peyja.sh" seller-audit --page-id 0
