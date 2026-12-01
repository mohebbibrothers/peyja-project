"""ویترین زنده و کنسول تأیید کاتالوگ پیجا (/catalog)."""

from __future__ import annotations

import html
from typing import Any

from peyja.ui.theme import category_svg, render_shell_page

_STOREFRONT_CSS = """
.hero-bar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-end;
  gap: 1rem;
  margin-bottom: 1.1rem;
}
.hero-bar h1 {
  margin: 0;
  font-size: 1.38rem;
  font-weight: 800;
  letter-spacing: -0.01em;
}
.kpi-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  align-items: center;
}
.filter-dock {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.85rem 1rem;
  margin-bottom: 1.15rem;
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem;
  align-items: center;
}
.filter-dock input[type="search"] { flex: 1; min-width: 210px; }
.catalog-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 1rem;
}
.prod-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.05rem;
  display: flex;
  flex-direction: column;
  gap: 0.58rem;
  box-shadow: var(--card-shadow);
  transition: transform 0.16s ease, border-color 0.16s ease;
}
.prod-card:hover {
  transform: translateY(-2px);
  border-color: var(--border-hi);
}
.prod-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.prod-head {
  display: flex;
  align-items: flex-start;
  gap: 0.7rem;
}
.prod-art {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: center;
}
.prod-title {
  margin: 0 0 0.18rem;
  font-size: 1rem;
  font-weight: 700;
  line-height: 1.45;
  color: var(--text);
}
.spec-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
}
.spec-chip {
  font-size: 0.72rem;
  padding: 0.15rem 0.52rem;
  border-radius: 6px;
  background: var(--pill-bg);
  border: 1px solid var(--border);
  color: var(--text-2);
  text-decoration: none;
}
.prod-price-row {
  margin-top: auto;
  padding-top: 0.5rem;
  border-top: 1px dashed var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}
.price {
  font-size: 1.04rem;
  font-weight: 800;
  color: var(--emerald);
}
.price.missing { color: var(--amber); font-size: 0.86rem; font-weight: 600; }
.acts {
  display: flex;
  gap: 0.35rem;
  align-items: center;
  flex-wrap: wrap;
}
.pinp {
  flex: 1;
  min-width: 95px;
  padding: 0.38rem 0.55rem;
  font-size: 0.8rem;
}
.badge.ok { background: var(--pill-ok-bg); border: 1px solid var(--pill-ok-bd); color: var(--pill-ok-fg); padding: 0.16rem 0.55rem; border-radius: 999px; font-size: 0.72rem; }
.badge.rev { background: var(--pill-warn-bg); border: 1px solid var(--pill-warn-bd); color: var(--pill-warn-fg); padding: 0.16rem 0.55rem; border-radius: 999px; font-size: 0.72rem; }
.badge.rej { background: var(--pill-bad-bg); border: 1px solid var(--pill-bad-bd); color: var(--pill-bad-fg); padding: 0.16rem 0.55rem; border-radius: 999px; font-size: 0.72rem; }
"""


def _source_label(it: dict[str, Any]) -> tuple[str, str]:
    ch = str(it.get("source_channel") or "")
    evs = it.get("evidence") or []
    src_types = {str(e.get("source_type") or "") for e in evs}
    methods = {str(e.get("method") or "") for e in evs}
    if ch == "dm_forward" or "dm_forward" in src_types:
        return ("📨 فوروارد دایرکت", "rose")
    if "seller_declared" in src_types or any(
        m in ("voice_note", "declared_text", "vlm_photo") for m in methods
    ):
        return ("🎙️ مسیر B", "sky")
    return ("📸 پست پیج", "")


def render_storefront_html(
    items: list[dict[str, Any]],
    *,
    page_title: str = "ویترین و کنسول تأیید پیجا",
    connected_pages: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> str:
    """ویترین + کنسول تأیید مستقل RTL بدون درخواست بیرونی (سازگار با مرورگر و sandbox)."""
    confirmed = sum(1 for i in items if i.get("verified"))
    priced = sum(1 for i in items if i.get("price_toman"))
    pending_priced_ids = [
        {"product_id": int(i["id"]), "price_toman": int(i["price_toman"])}
        for i in items
        if not i.get("verified") and i.get("price_toman") and i.get("id")
    ]
    fwd_count = sum(1 for i in items if _source_label(i)[0].startswith("📨"))
    cats = sorted({str(i.get("category") or "بدون دسته") for i in items})
    cat_opts = ['<option value="all">همه دسته‌ها</option>'] + [
        f'<option value="{html.escape(c)}">{html.escape(c)}</option>' for c in cats
    ]
    active_pid = (
        int(items[0]["page_id"])
        if items and items[0].get("page_id")
        else (int(connected_pages[0]["id"]) if connected_pages else 1)
    )

    cards: list[str] = []
    for idx, it in enumerate(items):
        pid = int(it.get("id") or 0)
        vid = int(it.get("variant_id") or 0)
        title_raw = str(it.get("title_fa") or it.get("product_name") or "محصول")
        title = html.escape(title_raw)
        cat_raw = str(it.get("category") or "بدون دسته")
        cat = html.escape(cat_raw)
        brand = html.escape(str(it.get("brand") or "—"))
        seller = html.escape(str(it.get("seller") or "فروشگاه"))
        status = html.escape(str(it.get("status") or "candidate"))
        price_val = int(it["price_toman"]) if it.get("price_toman") else 0
        price_str = (
            f"{price_val:,} تومان"
            if price_val
            else (
                "استعلام قیمت در دایرکت"
                if it.get("stock_state") == "on_request"
                else "نیاز به قیمت‌گذاری"
            )
        )
        badge_cls = "ok" if it.get("verified") else ("rej" if status == "rejected" else "rev")
        badge_txt = (
            "تأییدشده"
            if it.get("verified")
            else ("ردشده" if status == "rejected" else "در صف بررسی")
        )
        conf = round(float(it.get("confidence") or 0) * 100)
        src_txt, src_cls = _source_label(it)
        src_key = (
            "dm_forward" if src_cls == "rose" else ("declared" if src_cls == "sky" else "media")
        )

        spec_pills: list[str] = []
        vol_ml = it.get("volume_ml")
        sizes = [str(s) for s in (it.get("sizes") or []) if s]
        if vol_ml:
            spec_pills.append(f'<span class="spec-chip">حجم: {int(vol_ml)} میل</span>')
        elif sizes:
            spec_pills.append(
                f'<span class="spec-chip">سایز/حجم: {html.escape("، ".join(sizes[:3]))}</span>'
            )
        if it.get("pack_unit"):
            pk_cnt = f" {int(it['pack_count'])} عددی" if it.get("pack_count") else ""
            spec_pills.append(
                f'<span class="spec-chip">بسته‌بندی: {html.escape(str(it["pack_unit"]))}{pk_cnt}</span>'
            )
        shades = [str(s) for s in (it.get("shades") or []) if s]
        colors = [str(s) for s in (it.get("colors") or []) if s]
        if shades:
            spec_pills.append(
                f'<span class="spec-chip">شید: {html.escape("، ".join(shades[:3]))}</span>'
            )
        if colors:
            spec_pills.append(
                f'<span class="spec-chip">رنگ: {html.escape("، ".join(colors[:3]))}</span>'
            )
        if it.get("on_hand") is not None:
            spec_pills.append(f'<span class="spec-chip">موجودی: {int(it["on_hand"])}</span>')
        if it.get("source_permalink"):
            plink = html.escape(str(it["source_permalink"]))
            spec_pills.append(
                f'<a class="spec-chip" href="{plink}" target="_blank" rel="noopener">لینک پست اینستاگرام ↗</a>'
            )
        specs_html = f'<div class="spec-chips">{"".join(spec_pills)}</div>' if spec_pills else ""

        actions = ""
        if pid > 0:
            buy_btn = (
                f'<button type="button" class="primary" data-vid="{vid}" data-title="{title}" data-price="{price_val}" '
                f'onclick="openBuyFromBtn(this)">🛒 خرید</button>'
                if it.get("verified") and price_val and vid > 0
                else ""
            )
            actions = (
                f'<div class="acts">'
                f'<input type="number" min="1000" step="1000" placeholder="قیمت تومان" '
                f'value="{price_val if price_val else ""}" class="pinp" id="p-{pid}">'
                f'<button type="button" class="ok" onclick="rev({pid},\'confirm\')">✓ تأیید</button>'
                f'<button type="button" class="no" onclick="rev({pid},\'reject\')">✗</button>'
                f"{buy_btn}"
                f"</div>"
            )
        price_cls = "price" if price_val else "price missing"
        art_svg = category_svg(cat_raw)
        cards.append(
            f'<article class="prod-card card" data-idx="{idx}" data-id="{pid}" data-cat="{cat}" data-status="{status}" '
            f'data-price="{price_val}" data-src="{src_key}" data-q="{title} {brand} {cat} {seller}">'
            f'<div class="prod-top">'
            f'<div style="display:flex;gap:.35rem;flex-wrap:wrap">'
            f'<span class="pill">{cat}</span>'
            f'<span class="pill {src_cls}">{src_txt}</span>'
            f"</div>"
            f'<span class="badge {badge_cls}" id="b-{pid}">{badge_txt} ({conf}٪)</span>'
            f"</div>"
            f'<div class="prod-head">'
            f'<div class="prod-art">{art_svg}</div>'
            f'<div style="min-width:0;flex:1">'
            f'<h3 class="prod-title">{title}</h3>'
            f'<div class="muted">@{seller} · برند: <b>{brand}</b></div>'
            f"</div></div>"
            f"{specs_html}"
            f'<div class="prod-price-row">'
            f'<div class="{price_cls}" id="pr-{pid}">{html.escape(price_str)}</div>'
            f'<span class="muted" style="font-size:.73rem">#{pid}</span>'
            f"</div>"
            f"{actions}"
            f"</article>"
        )

    if cards:
        cards_html = "\n".join(cards)
    else:
        diag_lines = "".join(
            f'<div style="display:flex;justify-content:space-between;align-items:center;padding:.55rem .8rem;'
            f'border-bottom:1px solid var(--border);gap:.6rem;flex-wrap:wrap">'
            f"<span><code>@{html.escape(str(pg['username']))}</code> "
            f'<span class="pill">{html.escape(str(pg["source"]))}</span></span>'
            f'<span class="muted">{int(pg["raw_media_count"])} پست خام · {int(pg["product_count"])} محصول</span>'
            f'<a class="btn btn-sec" href="/dashboard?page_id={int(pg["id"])}">باز کردن داشبورد ↗</a>'
            f"</div>"
            for pg in connected_pages
        )
        diag_block = (
            f'<div style="margin:.9rem auto;max-width:640px;background:var(--code-bg);border:1px solid var(--border);border-radius:12px;overflow:hidden">{diag_lines}</div>'
            if diag_lines
            else "<p class='muted'>هنوز هیچ صفحه‌ای به پایگاه داده متصل نشده است.</p>"
        )
        cards_html = (
            '<div class="card" style="grid-column:1/-1;text-align:center;padding:2.1rem 1.4rem">'
            '<h3 style="margin-top:0;font-size:1.15rem">هنوز محصولی در کاتالوگ این نما ثبت نشده است</h3>'
            '<p class="muted" style="max-width:620px;margin:.4rem auto">'
            "اگر پیج اینستاگرام شما پست منتشرشده ندارد یا محصولات را در دایرکت فوروارد کرده‌اید، "
            "از همگام‌سازی فورواردها استفاده کنید یا در ۲ دقیقه با ویس/متن در مسیر B ثبت کنید:</p>"
            f"{diag_block}"
            '<div style="display:flex;gap:.65rem;justify-content:center;flex-wrap:wrap;margin-top:1.1rem">'
            f'<a class="btn btn-ok" href="/dashboard?page_id={active_pid}#t-catalog">🎙️ ثبت سریع ویس / عکس / متن (Path B) و فورواردها</a>'
            '<a class="btn btn-primary" href="/marketplace">✨ بازارچه عمومی پیجا</a>'
            '<a class="btn btn-sec" href="/.well-known/ucp">UCP / API</a>'
            "</div></div>"
        )

    bulk_btn = (
        f'<button type="button" class="ok" onclick="bulkConfirmPriced()">✓ تأیید {len(pending_priced_ids)} کالای قیمت‌دار</button>'
        if pending_priced_ids
        else ""
    )
    repair_btn = (
        '<button type="button" class="sec" onclick="repairCatalog()">🧹 پاکسازی عناوین و قیمت‌ها</button>'
        if items
        else ""
    )

    body = f"""
<section class="hero-bar">
  <div>
    <h1>🛍️ {html.escape(page_title)}</h1>
    <div class="muted">کاتالوگ مدرک‌محور (قانون صفر) — بررسی، ویرایش قیمت، تأیید فوری و فروش مستقیم</div>
  </div>
  <div class="kpi-strip">
    <span class="pill">کل اقلام: <b>{len(items)}</b></span>
    <span class="pill ok">تأییدشده: <b>{confirmed}</b></span>
    <span class="pill sky">قیمت‌دار: <b>{priced}</b></span>
    <span class="pill rose">فوروارد دایرکت: <b>{fwd_count}</b></span>
    {bulk_btn}
    {repair_btn}
  </div>
</section>

<section class="filter-dock">
  <input id="q" type="search" placeholder="جستجو در نام محصول، برند، دسته یا فروشنده..." oninput="flt()">
  <select id="fc" onchange="flt()">{"".join(cat_opts)}</select>
  <select id="fs" onchange="flt()">
    <option value="all">همه وضعیت‌ها</option>
    <option value="confirmed">تأییدشده</option>
    <option value="candidate">در صف بررسی</option>
    <option value="rejected">ردشده</option>
  </select>
  <select id="fsrc" onchange="flt()">
    <option value="all">همه منابع</option>
    <option value="dm_forward">📨 فوروارد دایرکت</option>
    <option value="declared">🎙️ مسیر B</option>
    <option value="media">📸 پست پیج</option>
  </select>
  <select id="fsort" onchange="sortCards()">
    <option value="default">ترتیب پیش‌فرض</option>
    <option value="price_asc">ارزان‌ترین</option>
    <option value="price_desc">گران‌ترین</option>
    <option value="unpriced">نیازمند قیمت اول</option>
  </select>
</section>

<section class="catalog-grid" id="grid">{cards_html}</section>

<div class="modal-backdrop" id="buyModal">
  <div class="modal-box">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h3 id="bmTitle" style="margin:0;font-size:1.05rem">ثبت سفارش سریع</h3>
      <button type="button" class="sec" onclick="closeBuy()" style="padding:.25rem .55rem">✕</button>
    </div>
    <div class="pill sky" id="bmPrice" style="width:fit-content"></div>
    <input id="bmName" placeholder="نام و نام خانوادگی خریدار">
    <input id="bmPhone" placeholder="شماره تماس (مثلاً 09120000000)">
    <div style="display:grid;grid-template-columns:1fr 90px;gap:.5rem">
      <select id="bmCity">
        <option value="تهران">تهران</option>
        <option value="مشهد">مشهد</option>
        <option value="اصفهان">اصفهان</option>
        <option value="شیراز">شیراز</option>
        <option value="سایر">سایر شهرها</option>
      </select>
      <input id="bmQty" type="number" min="1" max="10" value="1" title="تعداد">
    </div>
    <div style="display:flex;gap:.5rem;margin-top:.25rem">
      <button type="button" class="ok" style="flex:1;padding:.6rem" onclick="submitBuy()">رزرو امانی و ثبت سفارش</button>
      <button type="button" class="sec" onclick="closeBuy()">انصراف</button>
    </div>
    <div id="bmRes" class="muted"></div>
  </div>
</div>
"""

    pending_json = repr(pending_priced_ids).replace("'", '"')
    scripts = f"""<script>
var _buyVid = 0;
var _sfPid = {active_pid};
function flt() {{
  var q = (document.getElementById('q').value || '').toLowerCase();
  var c = document.getElementById('fc').value;
  var s = document.getElementById('fs').value;
  var src = document.getElementById('fsrc').value;
  document.querySelectorAll('.prod-card').forEach(function(el) {{
    var ok = (!q || el.dataset.q.toLowerCase().indexOf(q) >= 0)
      && (c === 'all' || el.dataset.cat === c)
      && (s === 'all' || el.dataset.status === s)
      && (src === 'all' || el.dataset.src === src);
    el.style.display = ok ? 'flex' : 'none';
  }});
}}
function sortCards() {{
  var mode = document.getElementById('fsort').value;
  var grid = document.getElementById('grid');
  var cards = Array.prototype.slice.call(grid.querySelectorAll('.prod-card'));
  cards.sort(function(a, b) {{
    var pa = parseInt(a.dataset.price || '0', 10);
    var pb = parseInt(b.dataset.price || '0', 10);
    if (mode === 'price_asc') return (pa || 9e12) - (pb || 9e12);
    if (mode === 'price_desc') return pb - pa;
    if (mode === 'unpriced') return (pa > 0 ? 1 : 0) - (pb > 0 ? 1 : 0);
    return parseInt(a.dataset.idx || '0', 10) - parseInt(b.dataset.idx || '0', 10);
  }});
  cards.forEach(function(c) {{ grid.appendChild(c); }});
}}
function openBuyFromBtn(btn) {{
  openBuy(parseInt(btn.dataset.vid || '0', 10), btn.dataset.title || '', parseInt(btn.dataset.price || '0', 10));
}}
function openBuy(vid, title, price) {{
  _buyVid = vid;
  document.getElementById('bmTitle').textContent = title;
  document.getElementById('bmPrice').textContent = 'قیمت واحد: ' + Number(price).toLocaleString('en-US') + ' تومان';
  document.getElementById('bmRes').textContent = '';
  document.getElementById('buyModal').classList.add('open');
}}
function closeBuy() {{
  document.getElementById('buyModal').classList.remove('open');
}}
async function submitBuy() {{
  var out = document.getElementById('bmRes');
  out.textContent = 'در حال رزرو موجودی و محاسبه ارسال...';
  try {{
    var qty = parseInt(document.getElementById('bmQty').value || '1', 10);
    var city = document.getElementById('bmCity').value;
    var buyer = document.getElementById('bmPhone').value || ('web_' + Date.now());
    var rr = await fetch('/api/v1/reservations', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{variant_id: _buyVid, quantity: qty, buyer_ref: buyer, channel: 'storefront'}})
    }});
    if (!rr.ok) throw new Error(await rr.text());
    var rsv = await rr.json();
    var cr = await fetch('/api/v1/checkout', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{
        reservation_id: rsv.reservation_id,
        buyer_id: buyer,
        buyer_name: document.getElementById('bmName').value,
        buyer_phone: document.getElementById('bmPhone').value,
        buyer_city: city,
        channel: 'storefront',
        agent_initiated: false
      }})
    }});
    if (!cr.ok) throw new Error(await cr.text());
    var ord = await cr.json();
    out.textContent = 'سفارش ثبت شد: ' + ord.order_no + ' | مبلغ کل (با ارسال): ' + Number(ord.total_toman).toLocaleString('en-US') + ' تومان';
    pjToast('سفارش ' + ord.order_no + ' با موفقیت ثبت شد ✓');
  }} catch (e) {{
    out.textContent = 'خطا: ' + e.message;
  }}
}}
async function rev(id, act) {{
  var pEl = document.getElementById('p-' + id);
  var pv = pEl && pEl.value ? parseInt(pEl.value, 10) : null;
  try {{
    var r = await fetch('/api/catalog/' + id + '/review', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{action: act, price_toman: pv}})
    }});
    if (!r.ok) throw new Error(r.status);
    var d = await r.json();
    var b = document.getElementById('b-' + id);
    var pr = document.getElementById('pr-' + id);
    var card = b.closest('.prod-card');
    card.dataset.status = d.item.status;
    b.className = 'badge ' + (d.item.verified ? 'ok' : 'rej');
    b.textContent = d.item.verified ? 'تأییدشده (100٪)' : 'ردشده';
    if (d.item.price_toman) {{
      card.dataset.price = d.item.price_toman;
      pr.className = 'price';
      pr.textContent = Number(d.item.price_toman).toLocaleString('en-US') + ' تومان';
    }}
    pjToast(d.item.verified ? 'محصول تأیید و منتشر شد ✓' : 'محصول رد شد');
  }} catch (e) {{
    pjToast('خطا در ذخیره تغییر (' + e.message + ')');
  }}
}}
async function bulkConfirmPriced() {{
  var list = {pending_json};
  if (!list.length) return;
  var decs = list.map(function(x) {{
    return {{product_id: x.product_id, action: 'confirm', price_toman: x.price_toman}};
  }});
  var r = await fetch('/api/seller/catalog/bulk-verify', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{page_id: _sfPid, decisions: decs}})
  }});
  if (r.ok) {{
    pjToast('همه محصولات قیمت‌دار تأیید و منتشر شدند ✓');
    setTimeout(function() {{ location.reload(); }}, 600);
  }}
}}
async function repairCatalog() {{
  var r = await fetch('/api/seller/catalog/repair', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{page_id: _sfPid}})
  }});
  if (r.ok) {{
    var d = await r.json();
    pjToast('پاکسازی انجام شد: ' + (d.titles_cleaned || 0) + ' عنوان و ' + (d.prices_repaired || 0) + ' قیمت اصلاح‌شده');
    setTimeout(function() {{ location.reload(); }}, 700);
  }}
}}
</script>"""

    return render_shell_page(
        title=page_title,
        active_nav="catalog",
        page_id=active_pid,
        body_html=body,
        extra_css=_STOREFRONT_CSS,
        script_html=scripts,
    )
