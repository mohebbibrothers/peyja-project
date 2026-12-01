"""بازارچه‌ی تخصصی لوازم آرایشی پیجا (/marketplace)."""

from __future__ import annotations

import html
from typing import Any

from peyja.ui.theme import category_svg, render_shell_page

_MARKET_CSS = """
.mp-hero {
  background:
    radial-gradient(500px 220px at 90% 10%, rgba(16, 185, 129, 0.14), transparent 65%),
    var(--surface);
  border: 1px solid var(--border-hi);
  border-radius: var(--radius-lg);
  padding: 1.45rem 1.55rem;
  margin-bottom: 1.15rem;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  box-shadow: var(--card-shadow);
}
.mp-hero h1 { margin: 0 0 0.3rem; font-size: 1.42rem; font-weight: 800; }
.mp-bar {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.8rem 1rem;
  display: flex;
  flex-wrap: wrap;
  gap: 0.65rem;
  margin-bottom: 1.15rem;
}
.mp-bar input { flex: 1; min-width: 220px; }
.mp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(285px, 1fr));
  gap: 1rem;
}
.mp-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.05rem;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  box-shadow: var(--card-shadow);
  transition: transform 0.16s ease, border-color 0.16s ease;
}
.mp-card:hover { border-color: var(--border-hi); transform: translateY(-2px); }
.mp-head { display: flex; align-items: flex-start; gap: 0.65rem; }
.mp-price { font-size: 1.08rem; font-weight: 800; color: var(--emerald); margin-top: auto; }
"""


def render_marketplace_html(data: dict[str, Any]) -> str:
    """صفحه‌ی ویترین عمومی خریداران پیجا (چندفروشگاهی + حفاظت امانی + آماده تعامل ایجنت)."""
    items = data.get("items") or []
    cats = sorted({str(it.get("category") or "cosmetics") for it in items})
    cat_opts = ['<option value="all">همه دسته‌ها</option>'] + [
        f'<option value="{html.escape(c)}">{html.escape(c)}</option>' for c in cats
    ]
    sellers = sorted({str(it.get("seller") or "") for it in items if it.get("seller")})
    seller_opts = ['<option value="all">همه فروشگاه‌ها</option>'] + [
        f'<option value="{html.escape(s)}">@{html.escape(s)}</option>' for s in sellers
    ]

    cards: list[str] = []
    for idx, it in enumerate(items):
        pid = int(it.get("id") or 0)
        vid = int(it.get("variant_id") or 0)
        page_id = int(it.get("page_id") or 1)
        title_raw = str(it.get("title_fa") or "محصول")
        title = html.escape(title_raw)
        seller = html.escape(str(it.get("seller") or "فروشگاه تأییدشده"))
        cat_raw = str(it.get("category") or "cosmetics")
        cat = html.escape(cat_raw)
        brand = html.escape(str(it.get("brand") or ""))
        price = int(it.get("price_toman") or 0)
        price_str = f"{price:,} تومان" if price else "استعلام قیمت"

        tags: list[str] = []
        if brand:
            tags.append(f'<span class="pill">{brand}</span>')
        if it.get("volume_ml"):
            tags.append(f'<span class="pill sky">{int(it["volume_ml"])} میل</span>')
        elif it.get("sizes"):
            tags.append(
                f'<span class="pill sky">{html.escape("، ".join(str(x) for x in it["sizes"][:2]))}</span>'
            )
        if it.get("pack_unit"):
            tags.append(f'<span class="pill">{html.escape(str(it["pack_unit"]))}</span>')

        buy_btn = (
            f'<button type="button" class="ok" style="width:100%" '
            f'data-vid="{vid}" data-pid="{pid}" data-title="{title}" data-price="{price}" '
            f'onclick="openMpBuyBtn(this)">🛡️ خرید امن با ضمانت پیجا</button>'
            if price and vid
            else ""
        )
        cards.append(
            f'<article class="mp-card card" data-idx="{idx}" data-price="{price}" data-cat="{cat}" data-seller="{seller}" data-q="{title} {brand} {seller} {cat}">'
            f'<div style="display:flex;justify-content:space-between;align-items:center;gap:.4rem">'
            f'<a class="pill" style="text-decoration:none" href="/trust/{page_id}">🛡️ @{seller}</a>'
            f'<span class="pill ok">{cat}</span>'
            f"</div>"
            f'<div class="mp-head">{category_svg(cat_raw)}<h3 style="margin:.1rem 0;font-size:1rem">{title}</h3></div>'
            f'<div style="display:flex;gap:.35rem;flex-wrap:wrap">{"".join(tags)}</div>'
            f'<div class="mp-price">{price_str}</div>'
            f"{buy_btn}</article>"
        )

    cards_html = (
        "\n".join(cards)
        or '<div class="card" style="grid-column:1/-1;text-align:center;padding:2rem 1.2rem">'
        '<h3 style="margin-top:0">هنوز کالای تأییدشده در ویترین عمومی منتشر نشده است</h3>'
        '<p class="muted">فروشندگان می‌توانند کالاها را از صفحه اینستاگرام، فوروارد دایرکت یا در ۲ دقیقه با ویس/عکس/متن ثبت و تأیید کنند:</p>'
        '<div style="display:flex;gap:.65rem;justify-content:center;flex-wrap:wrap;margin-top:.85rem">'
        '<a class="btn btn-ok" href="/dashboard#t-catalog">🎙️ ورود سریع به داشبورد فروشنده</a>'
        '<a class="btn btn-sec" href="/catalog">🛍️ کنسول تأیید /catalog</a>'
        "</div></div>"
    )

    body = f"""
<section class="mp-hero">
  <div>
    <h1>✨ بازارچه‌ی لوازم آرایشی پیجا</h1>
    <div class="muted">خرید مستقیم از فروشگاه‌های اینستاگرامی با حفاظت امانی (Escrow) · تضمین قیمت مدرک‌محور · آماده خرید توسط ایجنت‌ها (<code>/mcp</code> · <code>/a2a</code>)</div>
  </div>
  <div style="display:flex;gap:.5rem;flex-wrap:wrap">
    <span class="pill ok">فروشگاه‌ها: <b>{data.get("active_shops", 0)}</b></span>
    <span class="pill sky">کالاهای تأییدشده: <b>{data.get("count", 0)}</b></span>
    <span class="pill">کارمزد حفاظت خریدار: <b>{data.get("buyer_protection_fee_pct", 1.5)}٪</b></span>
  </div>
</section>

<section class="mp-bar">
  <input id="mpQ" type="search" placeholder="جستجوی محصول، برند یا نام فروشگاه..." oninput="mpFilter()">
  <select id="mpCat" onchange="mpFilter()">{"".join(cat_opts)}</select>
  <select id="mpSeller" onchange="mpFilter()">{"".join(seller_opts)}</select>
  <select id="mpSort" onchange="mpSortCards()">
    <option value="default">مرتب‌سازی پیش‌فرض</option>
    <option value="asc">ارزان‌ترین</option>
    <option value="desc">گران‌ترین</option>
  </select>
</section>

<section class="mp-grid" id="mpGrid">{cards_html}</section>

<div class="modal-backdrop" id="mpModal">
  <div class="modal-box">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h3 id="mTitle" style="margin:0;font-size:1.05rem">خرید امن با ضمانت امانی</h3>
      <button type="button" class="sec" onclick="closeMp()" style="padding:.25rem .55rem">✕</button>
    </div>
    <div class="pill ok" id="mPrice" style="width:fit-content"></div>
    <input id="mPhone" placeholder="شماره موبایل خریدار (مثلاً 09120000000)">
    <div style="display:grid;grid-template-columns:1fr 90px;gap:.5rem">
      <select id="mCity">
        <option value="تهران">تهران</option>
        <option value="مشهد">مشهد</option>
        <option value="اصفهان">اصفهان</option>
        <option value="شیراز">شیراز</option>
        <option value="سایر">سایر شهرها</option>
      </select>
      <input id="mQty" type="number" min="1" max="10" value="1">
    </div>
    <div style="display:flex;gap:.5rem">
      <button type="button" class="ok" style="flex:1;padding:.6rem" onclick="submitMp()">پرداخت امانی و ثبت سفارش</button>
      <button type="button" class="sec" onclick="closeMp()">بستن</button>
    </div>
    <div id="mOut" class="muted"></div>
  </div>
</div>
"""

    scripts = """<script>
var _mpVid = 0;
function mpFilter() {
  var q = (document.getElementById('mpQ').value || '').toLowerCase();
  var c = document.getElementById('mpCat').value;
  var s = document.getElementById('mpSeller').value;
  document.querySelectorAll('.mp-card').forEach(function(el) {
    var ok = (!q || el.dataset.q.toLowerCase().indexOf(q) >= 0)
      && (c === 'all' || el.dataset.cat === c)
      && (s === 'all' || el.dataset.seller === s);
    el.style.display = ok ? 'flex' : 'none';
  });
}
function mpSortCards() {
  var mode = document.getElementById('mpSort').value;
  var grid = document.getElementById('mpGrid');
  var cards = Array.prototype.slice.call(grid.querySelectorAll('.mp-card'));
  cards.sort(function(a, b) {
    var pa = parseInt(a.dataset.price || '0', 10);
    var pb = parseInt(b.dataset.price || '0', 10);
    if (mode === 'asc') return (pa || 9e12) - (pb || 9e12);
    if (mode === 'desc') return pb - pa;
    return parseInt(a.dataset.idx || '0', 10) - parseInt(b.dataset.idx || '0', 10);
  });
  cards.forEach(function(c) { grid.appendChild(c); });
}
function openMpBuyBtn(btn) {
  openMpBuy(
    parseInt(btn.dataset.vid || '0', 10),
    parseInt(btn.dataset.pid || '0', 10),
    btn.dataset.title || '',
    parseInt(btn.dataset.price || '0', 10)
  );
}
function openMpBuy(vid, pid, title, price) {
  _mpVid = vid;
  document.getElementById('mTitle').textContent = title;
  document.getElementById('mPrice').textContent = 'قیمت واحد: ' + Number(price).toLocaleString('en-US') + ' تومان';
  document.getElementById('mOut').textContent = '';
  document.getElementById('mpModal').classList.add('open');
}
function closeMp() { document.getElementById('mpModal').classList.remove('open'); }
async function submitMp() {
  var phone = document.getElementById('mPhone').value.trim();
  if (!phone) { document.getElementById('mOut').textContent = 'شماره تماس الزامی است.'; return; }
  var out = document.getElementById('mOut');
  out.textContent = 'در حال ثبت سفارش امانی...';
  var qty = parseInt(document.getElementById('mQty').value || '1', 10);
  var city = document.getElementById('mCity').value;
  var r = await fetch('/api/v1/checkout', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      variant_id: _mpVid,
      quantity: qty,
      buyer_id: phone,
      buyer_phone: phone,
      buyer_city: city,
      channel: 'marketplace',
      agent_initiated: false,
      buyer_fee_pct: 1.5
    })
  });
  var d = await r.json();
  if (!r.ok) { out.textContent = 'خطا: ' + JSON.stringify(d); return; }
  out.textContent = 'سفارش ثبت شد: ' + d.order.order_no + ' | مبلغ کل (با حفاظت پیجا و ارسال): ' + Number(d.order.total_toman).toLocaleString('en-US') + ' تومان';
  pjToast('سفارش امانی ' + d.order.order_no + ' ثبت شد ✓');
}
</script>"""

    return render_shell_page(
        title="بازارچه‌ی تخصصی لوازم آرایشی پیجا",
        active_nav="marketplace",
        body_html=body,
        extra_css=_MARKET_CSS,
        script_html=scripts,
    )
