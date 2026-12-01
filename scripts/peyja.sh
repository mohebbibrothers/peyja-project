#!/usr/bin/env bash
# ── ورودی واحد و بدون‌خطای CLI پیجا ─────────────────────────────────────
# فعال‌سازی venv (روی هر هاست cPanel با هر نسخه پایتون) و ورود به ریشه‌ی اپ را
# «خودکار» می‌کند تا هیچ‌وقت خطای «python: command not found» یا دیتابیس اشتباه پیش نیاید.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ۱) جست‌وجوی خودکار virtualenv: دستی → venv فعال جاری → هر اپ cPanel (۳.۱۳/۳.۱۲/۳.۱۱) → .venv محلی
FOUND_VENV=""
if [ -n "${PEYJA_VENV:-}" ] && [ -f "${PEYJA_VENV}" ]; then
  FOUND_VENV="${PEYJA_VENV}"
elif [ -n "${VIRTUAL_ENV:-}" ] && [ -f "${VIRTUAL_ENV}/bin/activate" ]; then
  FOUND_VENV="${VIRTUAL_ENV}/bin/activate"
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
else
  echo "هشدار: محیط مجازی پیدا نشد (PEYJA_VENV، ~/virtualenv/*/3.*/bin/activate یا .venv)." >&2
fi

PY_BIN="$(command -v python || command -v python3 || true)"
if [ -z "$PY_BIN" ]; then
  echo "خطا: مفسر python یا python3 در PATH پیدا نشد." >&2
  exit 1
fi

cd "$REPO_ROOT"   # دیتابیس/داده‌ها نسبی‌اند؛ اجرا باید از ریشه‌ی اپ باشد
exec "$PY_BIN" -m peyja "$@"
