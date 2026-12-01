"""کارت پاسپورت اعتماد فروشگاه پیجا (/trust/{page_id})."""

from __future__ import annotations

import html
from typing import Any

from peyja.ui.theme import render_shell_page

_TRUST_CSS = """
.trust-wrap {
  max-width: 720px;
  margin: 1.2rem auto;
}
.trust-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 1.2rem;
  padding-bottom: 1.15rem;
  border-bottom: 1px solid var(--border);
}
.ring-box {
  position: relative;
  width: 116px;
  height: 116px;
  display: grid;
  place-items: center;
}
.ring-val {
  position: absolute;
  font-size: 1.6rem;
  font-weight: 800;
  color: var(--emerald);
}
.metric-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0.82rem 0;
  border-bottom: 1px solid var(--border);
}
.metric-row:last-child { border-bottom: 0; }
"""


def render_trust_passport_html(
    *,
    page_id: int,
    handle: str,
    passport: dict[str, Any],
) -> str:
    """صفحه‌ی عمومی گواهی اعتماد فروشگاه با نمودار دایره‌ای و تضمین قانون صفر."""
    safe_handle = html.escape(handle)
    badge = html.escape(str(passport.get("badge", "تأییدشده")))
    score = max(0, min(100, int(passport.get("seller_score", 0))))
    truth = round(float(passport.get("catalog_truth_rate", 0.0)) * 100, 1)
    on_time = round(float(passport.get("on_time_rate", 1.0)) * 100, 1)
    fp_rate = round(float(passport.get("false_promise_rate", 0.0)) * 100, 2)
    escrow = "فعال و تضمین‌شده ✓" if passport.get("escrow_enabled") else "عادی"
    circ = 2 * 3.14159 * 44
    dash_off = round(circ * (1.0 - score / 100.0), 2)

    body = f"""
<div class="trust-wrap">
  <div class="card">
    <div class="trust-head">
      <div>
        <span class="pill ok">گواهی رسمی زنجیره تأمین پیجا</span>
        <h1 style="margin:.48rem 0 .25rem;font-size:1.38rem">🛡️ پاسپورت اعتماد @{safe_handle}</h1>
        <div class="muted">نشان احرازشده: <b>{badge}</b></div>
      </div>
      <div class="ring-box" aria-label="امتیاز اعتماد">
        <svg width="116" height="116" viewBox="0 0 116 116">
          <circle cx="58" cy="58" r="44" fill="none" stroke="var(--border)" stroke-width="9"/>
          <circle cx="58" cy="58" r="44" fill="none" stroke="#10b981" stroke-width="9"
                  stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="{dash_off}"
                  transform="rotate(-90 58 58)"/>
        </svg>
        <div class="ring-val">{score}</div>
      </div>
    </div>

    <div style="margin-top:.55rem">
      <div class="metric-row"><span>صحت کاتالوگ مدرک‌محور (قانون صفر)</span><b class="pill ok">{truth}٪</b></div>
      <div class="metric-row"><span>نرخ ارسال به‌موقع سفارش‌ها</span><b class="pill sky">{on_time}٪</b></div>
      <div class="metric-row"><span>نرخ خطای قیمت/موجودی (False Promise)</span><b class="pill">{fp_rate}٪</b></div>
      <div class="metric-row"><span>پرداخت امن امانی (Escrow)</span><b class="pill ok">{escrow}</b></div>
    </div>

    <div style="display:flex;gap:.55rem;flex-wrap:wrap;margin-top:1.15rem">
      <a class="btn btn-primary" href="/catalog?page_id={page_id}">🛍️ مشاهده کاتالوگ زنده</a>
      <a class="btn btn-ok" href="/dashboard?page_id={page_id}">⚙️ کنسول فروشنده</a>
      <button type="button" class="sec" onclick="pjCopy(location.href, 'لینک پاسپورت اعتماد')">🔗 کپی لینک گواهی</button>
      <a class="btn btn-sec" href="/api/v1/trust/{page_id}">نسخه JSON ایجنت‌ها</a>
    </div>
  </div>
</div>"""
    return render_shell_page(
        title=f"پاسپورت اعتماد @{safe_handle}",
        active_nav="trust",
        page_id=page_id,
        body_html=body,
        extra_css=_TRUST_CSS,
    )
