"""درگاه اصلی سیستم‌عامل عرضه پیجا (GET / — در نمای مرورگر)."""

from __future__ import annotations

import html
from typing import Any

from peyja.ui.theme import render_shell_page

_HOME_CSS = """
.home-hero {
  background:
    radial-gradient(650px 300px at 90% 10%, rgba(16, 185, 129, 0.2), transparent 65%),
    radial-gradient(550px 280px at 10% 90%, rgba(56, 189, 248, 0.16), transparent 65%),
    rgba(17, 24, 39, 0.84);
  border: 1px solid rgba(52, 211, 153, 0.25);
  border-radius: 22px;
  padding: 2rem 1.8rem;
  margin-bottom: 1.35rem;
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 1.5rem;
  align-items: center;
}
.home-hero h1 {
  margin: 0.45rem 0 0.65rem;
  font-size: clamp(1.45rem, 2.5vw, 2.05rem);
  font-weight: 800;
  line-height: 1.35;
}
.hero-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-top: 1.1rem;
}
.stat-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 0.75rem;
}
.stat-tile {
  background: rgba(6, 9, 19, 0.65);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.9rem 1rem;
}
.stat-num { font-size: 1.45rem; font-weight: 800; color: var(--emerald-2); display: block; }
.cols-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1.15rem;
  margin-bottom: 1.25rem;
}
.cols-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1rem;
  margin-bottom: 1.25rem;
}
.store-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.65rem;
  padding: 0.72rem 0;
  border-bottom: 1px solid rgba(148, 163, 184, 0.1);
}
.store-row:last-child { border-bottom: 0; }
.proto-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
.proto-chip {
  text-decoration: none;
  background: rgba(6, 9, 19, 0.75);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0.42rem 0.75rem;
  font-size: 0.78rem;
  color: var(--sky);
}
.proto-chip:hover { border-color: var(--sky); }
@media (max-width: 900px) {
  .home-hero, .cols-2, .cols-3 { grid-template-columns: 1fr; }
}
"""


def render_home_html(
    *,
    stats: dict[str, Any],
    pages: list[dict[str, Any]],
) -> str:
    """صفحه‌ی فرود هوشمند و زنده برای مرورگرها بدون هیچ وابستگی خارجی."""
    default_pid = int(pages[0]["id"]) if pages else 1
    page_opts = (
        "".join(
            f'<option value="{int(p["id"])}">@{html.escape(str(p["username"]))}</option>'
            for p in pages
        )
        or '<option value="1">فروشگاه پیش‌فرض</option>'
    )

    store_rows = (
        "".join(
            f'<div class="store-row">'
            f'<div><b style="font-size:.94rem">@{html.escape(str(p["username"]))}</b> '
            f'<span class="pill">{html.escape(str(p["source"]))}</span>'
            f'<div class="muted">'
            f"{int(p.get('raw_media_count') or 0)} پست · "
            f"{int(p.get('dm_forward_count') or 0)} فوروارد دایرکت · "
            f"{int(p.get('product_count') or 0)} محصول</div></div>"
            f'<div style="display:flex;gap:.4rem;flex-wrap:wrap">'
            f'<a class="btn btn-sec" href="/catalog?page_id={int(p["id"])}">ویترین</a>'
            f'<a class="btn btn-primary" href="/dashboard?page_id={int(p["id"])}">مدیریت</a>'
            f"</div></div>"
            for p in pages[:8]
        )
        or '<p class="muted">هنوز فروشگاهی متصل نشده است. از دکمه‌ی ورود سریع یا CLI `sync-official` استفاده کنید.</p>'
    )

    body = f"""
<section class="home-hero">
  <div>
    <span class="pill ok">قانون صفر · مدرک‌محور · آماده ایجنت‌های خرید (UCP / MCP / A2A)</span>
    <h1>تبدیل فروشگاه اینستاگرامی به کاتالوگ تأییدشده، ویترین زنده و شبکه فروش ایجنتیک</h1>
    <p class="muted" style="font-size:.92rem;margin:0">
      پیجا از پست‌های پیج، <b>فورواردهای دایرکت (حتی برای پیج‌های بدون پست)</b>، ویس و عکس فروشنده (مسیر B) کاتالوگ ساخت‌یافته می‌سازد، قیمت و موجودی را به سند وصل می‌کند و آماده فروش مستقیم یا ایجنتی می‌شود.
    </p>
    <div class="hero-actions">
      <a class="btn btn-ok" href="/dashboard?page_id={default_pid}">🚀 ورود به کنسول فروشنده</a>
      <a class="btn btn-primary" href="/catalog?page_id={default_pid}">🛍️ ویترین و تأیید کاتالوگ</a>
      <a class="btn btn-sec" href="/marketplace">✨ بازارچه عمومی پیجا</a>
    </div>
  </div>
  <div class="stat-grid">
    <div class="stat-tile"><span class="stat-num">{int(stats.get("pages", 0))}</span><span class="muted">فروشگاه متصل</span></div>
    <div class="stat-tile"><span class="stat-num">{int(stats.get("products", 0))}</span><span class="muted">کل محصولات کاتالوگ</span></div>
    <div class="stat-tile"><span class="stat-num" style="color:var(--sky)">{int(stats.get("confirmed_products", 0))}</span><span class="muted">محصول تأییدشده (قانون صفر)</span></div>
    <div class="stat-tile"><span class="stat-num" style="color:var(--rose)">{int(stats.get("dm_forwards", 0))}</span><span class="muted">آیتم فوروارد دایرکت</span></div>
  </div>
</section>

<section class="cols-2">
  <div class="card">
    <h2 class="card-title">🎙️ تست فوری مسیر B (ثبت هوشمند متن یا ویس بدون نیاز به پست)</h2>
    <p class="muted" style="margin-top:0">جمله‌ی واقعی فروشنده را امتحان کنید — قیمت، حجم (میل)، نوع بسته‌بندی (کارتن/بسته) و نام تمیز محصول خودکار جدا می‌شوند:</p>
    <div style="display:flex;gap:.5rem;margin-bottom:.6rem;flex-wrap:wrap">
      <select id="hm-page">{page_opts}</select>
      <input id="hm-txt" style="flex:1;min-width:220px" value="یه کارتون ضد آفتاب 220 میل دونه ای ۴۵۰ تومن" placeholder="مثلاً: یه کارتون ضد آفتاب 220 میل دونه ای ۴۵۰ تومن">
      <button type="button" class="ok" onclick="quickTry()">استخراج و ثبت تست</button>
    </div>
    <div id="hm-out" class="muted">نتیجه ساختاریافته اینجا نمایش داده می‌شود.</div>
  </div>

  <div class="card">
    <h2 class="card-title">
      <span>📸 فروشگاه‌های متصل و فورواردها</span>
      <a class="btn btn-sec" style="padding:.3rem .65rem;font-size:.76rem" href="/dashboard?page_id={default_pid}">همگام‌سازی فورواردها ↗</a>
    </h2>
    {store_rows}
  </div>
</section>

<section class="cols-3">
  <div class="card">
    <h3 class="card-title">۱. مسیر A و فورواردهای دایرکت</h3>
    <p class="muted">دریافت خودکار پست‌های پیج (<code>action.list_posts</code>)، اشتراک‌گذاری و فورواردهای دایرکت/ریلز/echo حتی برای پیج‌های با ۰ پست منتشرشده، آرشیو مدیا و استخراج با Qwen-VL-30B.</p>
  </div>
  <div class="card">
    <h3 class="card-title">۲. مسیر B صوتی/تصویری ۲ دقیقه‌ای</h3>
    <p class="muted">پشتیبانی از اعداد گفتاری فارسی (<i>پونصد، یک میلیون و دویست، چهارصد و پنجاه هزار تومن</i>) و جداسازی دقیق نام کالا از قیمت، حجم و تعداد در کارتن.</p>
  </div>
  <div class="card">
    <h3 class="card-title">۳. معماری ۴سویه + قانون صفر</h3>
    <p class="muted">هیچ قیمتی بدون مدرک (<code>Evidence</code>) تأیید نمی‌شود. اتصال زنده به باسلام/ترب، رزرو امانی و پروتکل‌های رسمی ایجنت‌های خرید.</p>
  </div>
</section>

<section class="card">
  <h3 class="card-title">🤖 درگاه‌های استاندارد ماشین و ایجنت‌های خرید</h3>
  <div class="proto-strip">
    <a class="proto-chip" href="/docs">OpenAPI / Swagger (/docs)</a>
    <a class="proto-chip" href="/.well-known/ucp">UCP Manifest (/.well-known/ucp)</a>
    <a class="proto-chip" href="/.well-known/agent.json">A2A Agent Card (/.well-known/agent.json)</a>
    <a class="proto-chip" href="/.well-known/mcp">MCP Discovery (/.well-known/mcp)</a>
    <a class="proto-chip" href="/llms.txt">LLM Discovery (/llms.txt)</a>
    <a class="proto-chip" href="/feeds/products.xml">Torob XML Feed (/feeds/products.xml)</a>
    <a class="proto-chip" href="/api/catalog">Catalog JSON (/api/catalog)</a>
  </div>
</section>
"""

    scripts = """<script>
async function quickTry() {
  var pid = parseInt(document.getElementById('hm-page').value || '1', 10);
  var txt = document.getElementById('hm-txt').value.trim();
  if (!txt) return;
  var out = document.getElementById('hm-out');
  out.textContent = 'در حال تحلیل و جداسازی مشخصات محصول...';
  try {
    var r = await fetch('/api/seller/ingest-declared', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({page_id: pid, items_text: txt, auto_confirm: false, use_llm: false})
    });
    var d = await r.json();
    if (!r.ok) throw new Error(JSON.stringify(d));
    var items = d.items || [];
    if (!items.length) {
      out.textContent = 'محصولی استخراج نشد — لطفاً نام کالا یا قیمت را شفاف‌تر وارد کنید.';
      return;
    }
    out.innerHTML = items.map(function(it) {
      var pr = it.price_toman ? Number(it.price_toman).toLocaleString('en-US') + ' تومان' : 'بدون قیمت (نیاز به تعیین قیمت)';
      var badges = [];
      if (it.volume_ml) badges.push('<span class="pill sky">حجم: ' + it.volume_ml + ' میل</span>');
      if (it.pack_unit) badges.push('<span class="pill">بسته‌بندی: ' + it.pack_unit + '</span>');
      if (it.brand) badges.push('<span class="pill">' + it.brand + '</span>');
      return '<div style="margin-top:.5rem;padding:.65rem .8rem;background:rgba(6,9,19,.6);border:1px solid rgba(52,211,153,.35);border-radius:10px">'
        + '<div style="display:flex;justify-content:space-between;align-items:center;gap:.5rem;flex-wrap:wrap">'
        + '<b style="color:#f8fafc">نام تمیز: ' + it.title_fa + '</b>'
        + '<span class="pill ok">' + pr + '</span></div>'
        + '<div style="display:flex;gap:.35rem;flex-wrap:wrap;margin-top:.4rem">' + badges.join('') + '</div></div>';
    }).join('');
  } catch (e) {
    out.textContent = 'خطا: ' + e.message;
  }
}
</script>"""

    return render_shell_page(
        title="پیجا · سیستم‌عامل هوشمند عرضه لوازم آرایشی",
        active_nav="home",
        page_id=default_pid,
        body_html=body,
        extra_css=_HOME_CSS,
        script_html=scripts,
    )
