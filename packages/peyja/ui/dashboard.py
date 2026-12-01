"""کنسول اجرایی سیستم‌عامل فروشنده پیجا (/dashboard)."""

from __future__ import annotations

import html
from typing import Any

from peyja.ui.theme import category_svg, render_shell_page

_DASH_CSS = """
.dash-header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.9rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 1.05rem 1.25rem;
  margin-bottom: 1rem;
  box-shadow: var(--card-shadow);
}
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 0.8rem;
  margin-bottom: 1rem;
}
.kpi {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0.9rem 1.05rem;
  position: relative;
  overflow: hidden;
  box-shadow: var(--card-shadow);
}
.kpi::after {
  content: "";
  position: absolute;
  inset-inline-start: 0;
  top: 0;
  bottom: 0;
  width: 3.5px;
  background: linear-gradient(180deg, var(--emerald), var(--sky));
}
.kpi b {
  font-size: 1.32rem;
  display: block;
  margin-top: 0.2rem;
  color: var(--text);
}
.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 0.42rem;
  margin-bottom: 1rem;
  padding: 0.42rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--card-shadow);
}
.tab {
  background: transparent;
  color: var(--text-2);
  border: 1px solid transparent;
  padding: 0.5rem 0.95rem;
  border-radius: var(--radius-sm);
}
.tab:hover { background: var(--surface-2); color: var(--text); }
.tab.active {
  background: var(--pill-ok-bg);
  border-color: var(--pill-ok-bd);
  color: var(--pill-ok-fg);
}
.panel { display: none; gap: 1rem; }
.panel.active { display: grid; }
.cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(365px, 1fr)); gap: 1rem; }
.row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.55rem;
  padding: 0.65rem 0;
  border-bottom: 1px solid var(--border);
}
.row:last-child { border-bottom: 0; }
.dec {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
  padding: 0.78rem 0.92rem;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  margin-bottom: 0.55rem;
}
.outbox {
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.85rem;
  white-space: pre-wrap;
  font-size: 0.84rem;
  min-height: 70px;
}
.studio-box {
  background:
    radial-gradient(450px 200px at 90% 0%, rgba(16, 185, 129, 0.08), transparent 70%),
    var(--surface);
  border: 1px solid var(--border-hi);
}
.rec-btn.recording {
  background: linear-gradient(135deg, #dc2626, #ef4444);
  color: #fff;
  animation: pulseRec 1.1s infinite;
}
@keyframes pulseRec {
  0%, 100% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0.5); }
  50% { box-shadow: 0 0 0 8px rgba(239, 68, 68, 0); }
}
.parsed-item {
  background: var(--code-bg);
  border: 1px solid var(--pill-ok-bd);
  border-radius: var(--radius-sm);
  padding: 0.7rem 0.85rem;
  margin-top: 0.5rem;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.chat-stream {
  display: flex;
  flex-direction: column;
  gap: 0.65rem;
  max-height: 460px;
  overflow-y: auto;
  padding: 0.75rem;
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
.msg-bubble {
  padding: 0.75rem 0.95rem;
  border-radius: 14px;
  max-width: 92%;
  font-size: 0.86rem;
  line-height: 1.7;
  white-space: pre-wrap;
}
.msg-user {
  align-self: flex-start;
  background: var(--pill-sky-bg);
  border: 1px solid var(--pill-sky-bd);
  color: var(--pill-sky-fg);
}
.msg-bot {
  align-self: flex-end;
  background: var(--surface-solid);
  border: 1px solid var(--border);
  color: var(--text);
}
.msg-acts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-top: 0.55rem;
}
.camp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.75rem;
  margin-top: 0.65rem;
}
.camp-card {
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.8rem;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
}
.sample-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.55rem;
}
.sample-btn { font-size: 0.74rem; padding: 0.28rem 0.62rem; border-radius: 999px; }
@media (max-width: 720px) {
  .cols { grid-template-columns: 1fr; }
}
"""


def _fmt_toman(val: Any, fallback: str = "—") -> str:
    return f"{int(val):,} ت" if val else fallback


def render_dashboard_html(
    *,
    briefing: dict[str, Any],
    recovery: dict[str, Any],
    orders: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    lstats: dict[str, Any],
    pages_list: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    catalog_items: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    benchmark: dict[str, Any] | None = None,
    readiness_plan: dict[str, Any] | None = None,
    finance_pnl: dict[str, Any] | None = None,
    booths: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    policy_data: dict[str, Any] | None = None,
) -> str:
    k = briefing["kpis"]
    pid = int(briefing["page_id"])
    ks = bool(briefing["kill_switch"])
    aut = html.escape(str(briefing["autonomy_level"]))
    shop_name = next(
        (
            str(pg.get("username") or "")
            for pg in pages_list
            if int(pg.get("id") or 0) == pid and pg.get("username")
        ),
        None,
    ) or str(briefing.get("username") or f"page-{pid}")
    bench = benchmark or {
        "summary": {
            "overpriced": 0,
            "underpriced": 0,
            "competitive": 0,
            "on_request": 0,
            "no_price": 0,
            "stale_offers": 0,
            "estimated_monthly_leakage_toman": 0,
        },
        "items": [],
    }
    plan = readiness_plan or {
        "current_score": k["agent_readiness_score"],
        "projected_score": k["agent_readiness_score"],
        "upgrade_actions": [],
    }
    pnl = finance_pnl or {
        "orders_settled_count": 0,
        "gross_gmv_toman": 0,
        "aico_gmv_toman": 0,
        "channel_fees_toman": 0,
        "gateway_fees_toman": 0,
        "peyja_fees_toman": 0,
        "escrow_held_toman": 0,
        "net_available_payout_toman": 0,
    }
    pol_d = policy_data or {
        "shipping_tehran_toman": 65000,
        "shipping_other_toman": 85000,
        "free_shipping_threshold_toman": 1500000,
        "return_window_days": 7,
        "max_discount_pct": 5.0,
        "escrow_enabled": True,
    }

    page_opts = (
        "".join(
            f'<option value="{int(pg["id"])}" {"selected" if int(pg["id"]) == pid else ""}>'
            f"@{html.escape(str(pg.get('username') or ('page-' + str(pg['id']))))}</option>"
            for pg in pages_list
        )
        or f'<option value="{pid}">فروشگاه #{pid}</option>'
    )

    decs = (
        "".join(
            f'<div class="dec"><div><b>{html.escape(d["title"])}</b>'
            f'<div class="muted">{html.escape(str(d.get("impact") or ""))}</div></div>'
            f'<a class="btn btn-primary" href="{html.escape(d["action_endpoint"])}">{html.escape(d["action_label"])}</a></div>'
            for d in briefing.get("decisions", [])
        )
        or '<p class="muted">همه تصمیم‌های کلیدی امروز رسیدگی شده‌اند.</p>'
    )
    gap_rows = (
        "".join(
            f'<div class="row"><span>{html.escape(g["question_fa"])} '
            f'<small class="pill warn">{g["blocking_conversations"]} مکالمه منتظر</small></span>'
            f'<input id="ka-{g["id"]}" placeholder="پاسخ قطعی فروشنده..." style="flex:1;min-width:160px">'
            f'<button class="ok" onclick="ansGap({g["id"]})">ذخیره و آموزش دائمی</button></div>'
            for g in gaps[:5]
        )
        or '<p class="muted">صف «یک‌بار بپرس، همیشه بدان» خالی است.</p>'
    )
    plan_rows = (
        "".join(
            f'<div class="row"><span><b>+{a["gain_points"]} امتیاز</b> · {html.escape(a["title"])}</span>'
            f'<small class="pill sky">{html.escape(a["effort"])}</small></div>'
            for a in plan.get("upgrade_actions", [])[:4]
        )
        or '<p class="muted">فروشگاه در سقف آمادگی ایجنتی است.</p>'
    )

    pending_priced = [
        {"product_id": int(it["id"]), "price_toman": int(it["price_toman"])}
        for it in catalog_items
        if not it.get("verified") and it.get("price_toman") and it.get("id")
    ]
    pending_json = repr(pending_priced).replace("'", '"')

    cat_rows_list: list[str] = []
    for it in catalog_items[:20]:
        iid = int(it["id"])
        src_evs = it.get("evidence") or []
        is_fwd = it.get("source_channel") == "dm_forward" or any(
            e.get("source_type") == "dm_forward" for e in src_evs
        )
        fwd_badge = '<span class="pill rose">📨 فوروارد</span> ' if is_fwd else ""
        vol_txt = f" · {int(it['volume_ml'])} میل" if it.get("volume_ml") else ""
        pack_txt = f" · {html.escape(str(it['pack_unit']))}" if it.get("pack_unit") else ""
        pr_val = int(it["price_toman"]) if it.get("price_toman") else ""
        oh_val = int(it["on_hand"]) if it.get("on_hand") is not None else ""
        art = category_svg(str(it.get("category") or ""))
        cat_rows_list.append(
            f'<div class="row" id="crow-{iid}">'
            f'<div style="display:flex;align-items:center;gap:.55rem;min-width:210px;flex:1">'
            f"{art}"
            f"<div><b>{html.escape(str(it['title_fa']))}</b> "
            f'<span class="pill {"ok" if it["verified"] else "warn"}">{"تأیید ✓" if it["verified"] else "در صف بررسی"}</span> '
            f"{fwd_badge}"
            f'<div class="muted">{html.escape(str(it.get("brand") or "—"))} · {html.escape(str(it.get("category") or "—"))}'
            f"{vol_txt}{pack_txt}</div></div></div>"
            f'<input type="number" id="cp-{iid}" style="max-width:120px" placeholder="قیمت تومان" value="{pr_val}">'
            f'<input type="number" id="cs-{iid}" style="max-width:80px" placeholder="موجودی" value="{oh_val}">'
            f'<button class="ok" onclick="saveSku({iid},\'confirm\')">✓ تأیید</button>'
            f'<button class="danger" onclick="saveSku({iid},\'reject\')">✗</button>'
            f"</div>"
        )
    cat_rows = (
        "".join(cat_rows_list)
        or '<p class="muted">محصولی برای بررسی در این فروشگاه ثبت نشده است.</p>'
    )

    bench_rows_list: list[str] = []
    for b in bench.get("items", [])[:15]:
        b_pid = int(b["product_id"])
        med_p = b.get("market_median_toman")
        pos_str = str(b.get("position") or "")
        pos_cls = (
            "bad"
            if pos_str == "overpriced"
            else (
                "ok" if pos_str == "competitive" else ("warn" if pos_str == "on_request" else "sky")
            )
        )
        fix_cell = ""
        if med_p and pos_str in ("overpriced", "no_price", "on_request"):
            fix_cell = (
                f'<button type="button" class="ok" style="padding:.28rem .58rem;font-size:.74rem" '
                f'onclick="applyMedianPrice({b_pid},{int(med_p)})">تنظیم به {int(med_p):,} ت ✓</button>'
            )
        elif not b.get("seller_price_toman"):
            fix_cell = (
                f'<span style="display:inline-flex;gap:.3rem;align-items:center">'
                f'<input id="rp-{b_pid}" type="number" min="1000" step="1000" placeholder="قیمت تومان" style="max-width:105px;padding:.24rem .45rem">'
                f'<button type="button" class="ok" style="padding:.25rem .5rem;font-size:.74rem" onclick="applyCustomBenchPrice({b_pid})">ثبت ✓</button>'
                f"</span>"
            )
        else:
            fix_cell = '<span class="muted">متعادل ✓</span>'
        bench_rows_list.append(
            f"<tr><td><b>{html.escape(str(b['title_fa'])[:42])}</b></td>"
            f"<td>{_fmt_toman(b.get('seller_price_toman'), 'قیمت دایرکت/نامشخص')}</td>"
            f"<td>{_fmt_toman(med_p, '—')}</td>"
            f'<td><span class="pill {pos_cls}">{html.escape(pos_str)}</span></td>'
            f'<td class="muted">{html.escape(str(b["advice"]))}</td>'
            f"<td>{fix_cell}</td></tr>"
        )
    bench_rows = (
        "".join(bench_rows_list)
        or '<tr><td colspan="6" class="muted">هنوز داده‌ای برای رادار قیمت ثبت نشده است.</td></tr>'
    )

    lead_rows = (
        "".join(
            f'<div class="row"><div><b>{html.escape(str(ld["product_hint"]))}</b> · '
            f'<small class="pill">{html.escape(str(ld["window_state"]))}</small>'
            f'<div class="muted">{html.escape(str(ld["last_message"]))}</div></div>'
            f'<span class="pill ok">{int(ld["estimated_value_toman"]):,} ت</span></div>'
            for ld in recovery.get("leads", [])[:6]
        )
        or '<p class="muted">مشتری قیمت‌گرفتهِ بی‌پاسخ در ۲۴ ساعت اخیر ثبت نشده است.</p>'
    )
    ord_rows = (
        "".join(
            f"<tr><td>{html.escape(o['order_no'])}</td><td>{html.escape(o['channel'])}</td>"
            f'<td>{int(o["total_toman"]):,} ت</td><td><span class="pill">{html.escape(o["status"])}</span></td></tr>'
            for o in orders[:8]
        )
        or '<tr><td colspan="4" class="muted">هنوز سفارشی ثبت نشده است.</td></tr>'
    )
    booth_rows = (
        "".join(
            f'<div class="row"><span><b>{html.escape(str(b["platform"]))}</b> · @{html.escape(str(b["booth_handle"]))}</span>'
            f'<span style="display:flex;gap:.4rem;align-items:center">'
            f'<span class="pill ok">{html.escape(str(b["status"]))} ({int(b["synced_skus"])} SKU)</span>'
            f'<button type="button" class="sec" style="padding:.24rem .55rem;font-size:.74rem" onclick="syncBooth({int(b["id"])})">🔄 همگام‌سازی</button>'
            f"</span></div>"
            for b in booths
        )
        or '<p class="muted">هنوز غرفه‌ای در باسلام/ترب ساخته نشده است.</p>'
    )

    aut_buttons = "".join(
        f'<button class="{"ok" if lv == aut else "sec"}" onclick="setAut({lv!r})">{lv}</button>'
        for lv in ("A0", "A1", "A2", "A3", "A4")
    )

    confirmed_cnt = sum(1 for it in catalog_items if it.get("verified"))
    total_cnt = len(catalog_items)
    priced_cnt = sum(1 for it in catalog_items if it.get("price_toman"))
    price_health_pct = round((priced_cnt / max(total_cnt, 1)) * 100) if total_cnt else 0
    orders_gmv = sum(int(o.get("total_toman") or 0) for o in orders)

    by_src = lstats.get("experience_by_source") or {}
    human_edits = int(by_src.get("human_edit", 0))
    echo_learnings = int(by_src.get("seller_echo", 0))
    prod_tot = int(lstats.get("products_total") or 0)
    prod_conf = int(lstats.get("products_confirmed") or 0)
    auto_confirm_pct = round((prod_conf / prod_tot) * 100, 1) if prod_tot else 0.0

    sm = bench.get("summary") or {}
    nav_right = f'<select aria-label="انتخاب فروشگاه" onchange="switchPage(this.value)">{page_opts}</select>'
    bulk_btn = (
        f'<button type="button" class="ok" style="padding:.35rem .65rem;font-size:.76rem" onclick="bulkConfirmAll()">✓ تأیید گروهی ({len(pending_priced)})</button>'
        if pending_priced
        else ""
    )

    body = f"""
<section class="dash-header">
  <div>
    <h1 style="margin:0;font-size:1.3rem;font-weight:800">🧭 کنسول سیستم‌عامل فروشنده (@{html.escape(shop_name)})</h1>
    <div class="muted">اتوماسیون پاسخگویی، کاتالوگ مدرک‌محور (قانون صفر)، همگام‌سازی فورواردها و رادار درآمد</div>
  </div>
  <div style="display:flex;gap:.5rem;align-items:center;flex-wrap:wrap">
    <span class="pill ok">سطح خودمختاری: <b>{aut}</b></span>
    <span class="pill {"bad" if ks else "sky"}">{"⛔ توقف اضطراری فعال" if ks else "● اتوماسیون آنلاین"}</span>
    <button class="{"ok" if ks else "danger"}" onclick="toggleKS({str(not ks).lower()})">{"رفع توقف" if ks else "Kill-Switch اضطراری"}</button>
  </div>
</section>

<section class="kpis">
  <div class="kpi"><span class="muted">کالاهای تأییدشده</span><b>{confirmed_cnt} / {total_cnt}</b></div>
  <div class="kpi"><span class="muted">نرخ سلامت قیمت</span><b>{price_health_pct}٪</b></div>
  <div class="kpi"><span class="muted">درآمد قابل بازیابی (۲۴ساعته)</span><b>{int(k.get("revenue_recovered_toman") or 0):,} ت</b></div>
  <div class="kpi"><span class="muted">نشت درآمد ماهانه</span><b style="color:var(--rose)">{int(sm.get("estimated_monthly_leakage_toman") or 0):,} ت</b></div>
  <div class="kpi"><span class="muted">سفارش‌های ثبت‌شده</span><b>{len(orders)} ({orders_gmv:,} ت)</b></div>
  <div class="kpi"><span class="muted">آمادگی ایجنتی / اعتماد</span><b style="color:var(--emerald)">{int(k.get("agent_readiness_score") or 0)} / 100 · T{int(k.get("trust_score") or 0)}</b></div>
</section>

<div class="tabs" role="tablist">
  <button class="tab active" data-tab="t-overview" onclick="showTab('t-overview',this)">📋 نمای کلی</button>
  <button class="tab" data-tab="t-catalog" onclick="showTab('t-catalog',this)">📦 کاتالوگ، فورواردها و مسیر B</button>
  <button class="tab" data-tab="t-copilot" onclick="showTab('t-copilot',this)">🤖 دستیار هوشمند مدیر</button>
  <button class="tab" data-tab="t-market" onclick="showTab('t-market',this)">📈 رادار قیمت و بازیابی فروش</button>
  <button class="tab" data-tab="t-commerce" onclick="showTab('t-commerce',this)">💳 سفارش‌ها و مالی M7</button>
  <button class="tab" data-tab="t-policy" onclick="showTab('t-policy',this)">🛡️ سیاست‌ها و Qwen-VL</button>
</div>

<div id="t-overview" class="panel active">
  <div class="cols">
    <div class="card"><h3 class="card-title">⚡ ۳ تصمیم کلیدی امروز</h3>{decs}</div>
    <div class="card">
      <h3 class="card-title">🚀 نقشه ارتقای آمادگی ایجنتی ({plan["current_score"]} → {plan["projected_score"]})</h3>
      {plan_rows}
    </div>
  </div>
  <div class="card"><h3 class="card-title">❓ صف «یک‌بار بپرس، همیشه بدان» ({len(gaps)} سؤال معطل)</h3>{gap_rows}</div>
</div>

<div id="t-copilot" class="panel">
  <div class="card">
    <h3 class="card-title">
      <span>🤖 دستیار مکالمه‌ای مدیرفروشگاه (Business OS Copilot)</span>
      <span class="pill sky">متصل به داده‌های زنده کاتالوگ + Qwen</span>
    </h3>
    <p class="muted" style="margin-top:0">تمام ارقام و موجودی‌ها مستقیماً از دیتابیس واقعی خوانده می‌شوند و هر تصمیم دکمه اجرای یک‌کلیکی دارد:</p>
    <div style="display:flex;gap:.45rem;flex-wrap:wrap;margin-bottom:.75rem">
      <button type="button" class="sec" onclick="askCop('وضعیت امروز فروشگاهم چطوره؟')">وضعیت امروز؟</button>
      <button type="button" class="sec" onclick="askCop('کدوم کالاهام گرون‌تر از بازاره؟')">رادار قیمت رقبا</button>
      <button type="button" class="sec" onclick="askCop('فروش از دست رفته و پیگیری ۲۴ ساعته چقدره؟')">فروش از دست رفته</button>
      <button type="button" class="sec" onclick="askCop('طراحی کمپین تخفیف و پکیج هوشمند')">کمپین و تخفیف</button>
      <button type="button" class="sec" onclick="askCop('بهینه‌سازی کپشن کالاهای قیمت دایرکت')">بهینه‌سازی کپشن</button>
      <button type="button" class="sec" onclick="askCop('همه کالاهای قیمت‌دار کاتالوگ رو تایید کن')">تأیید گروهی کاتالوگ</button>
      <button type="button" class="sec" onclick="askCop('گزارش سود و تسویه مالی رو بده')">گزارش مالی M7</button>
    </div>
    <div id="cop-chat" class="chat-stream" style="margin-bottom:.75rem">
      <div class="msg-bubble msg-bot" id="cop-out">سلام! من دستیار هوشمند فروشگاه @{html.escape(shop_name)} هستم. هر سؤالی دارید تایپ کنید یا با دکمه میکروفون بپرسید.</div>
    </div>
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;align-items:center">
      <input id="cop-q" style="flex:1;min-width:220px" placeholder="مثلاً: وضعیت امروز یا «سرم نیاسینامید اوردینری ۵۸۰ هزار تومان اضافه کن»..." onkeydown="if(event.key==='Enter')askCop()">
      <button type="button" class="sec" id="cop-mic" onclick="dictateCopilot()">🎙️ پرسش صوتی</button>
      <label style="display:flex;align-items:center;gap:.3rem;font-size:.82rem"><input type="checkbox" id="cop-llm" checked> Qwen</label>
      <button type="button" class="primary" onclick="askCop()">ارسال به دستیار</button>
    </div>
  </div>
</div>

<div id="t-catalog" class="panel">
  <div class="cols">
    <div class="card studio-box">
      <h3 class="card-title">🎙️ ورود سریع صوتی، متنی و تصویری (Path B — ۲ دقیقه بدون نیاز به اینستاگرام)</h3>
      <p class="muted" style="margin-top:0">صحبت کنید، تایپ کنید یا فایل ویس/عکس بفرستید — سیستم قیمت گفتاری، حجم (میل)، بسته‌بندی (کارتن/بسته) و نام تمیز محصول را خودکار جدا می‌کند:</p>
      <div class="sample-row">
        <button type="button" class="sec sample-btn" onclick="fillDecSample('یه کارتون ضد آفتاب کولن 220 میل دونه ای ۴۵۰ تومن')">ضد آفتاب کولن ۲۲۰ میل</button>
        <button type="button" class="sec sample-btn" onclick="fillDecSample('رژ لب صورتی مایع دونه ای ۵۰۰ هزار تومن')">رژ لب صورتی ۵۰۰ ت</button>
        <button type="button" class="sec sample-btn" onclick="fillDecSample('سرم نیاسینامید اوردینری ۳۰ میل ۵۸۰ هزار تومان ۵ عدد')">سرم اوردینری ۳۰ میل</button>
      </div>
      <textarea id="dec-txt" placeholder="یه کارتون ضد آفتاب کولن 220 میل دونه ای ۴۵۰ تومن&#10;تینت لب کاتینکا قیمت ۳۲۰ هزار تومان"></textarea>
      <div style="display:flex;gap:.45rem;margin-top:.65rem;flex-wrap:wrap;align-items:center">
        <input id="dec-stock" type="number" placeholder="موجودی اولیه" style="max-width:120px">
        <button type="button" id="speech-btn" class="primary" onclick="startLiveDictation()">🗣️ گفتار زنده (فارسی)</button>
        <button type="button" id="rec-btn" class="sec rec-btn" onclick="toggleVoiceRec()">🎙️ ضبط فایل ویس</button>
        <label class="pill" style="cursor:pointer">🖼️ عکس: <input id="dec-img" type="file" accept="image/*" style="max-width:155px;font-size:.72rem;border:0;padding:0;background:transparent"></label>
        <label class="pill" style="cursor:pointer">🎧 فایل ویس: <input id="dec-audio" type="file" accept="audio/*" onchange="previewAudioFile(this)" style="max-width:155px;font-size:.72rem;border:0;padding:0;background:transparent"></label>
        <label style="display:flex;align-items:center;gap:.35rem;font-size:.8rem"><input id="dec-confirm" type="checkbox" checked> انتشار فوری در /catalog</label>
        <button type="button" class="ok" onclick="submitDeclared()">ثبت فوری در کاتالوگ</button>
      </div>
      <div id="dec-audio-wrap" style="display:none;margin-top:.6rem">
        <audio id="dec-audio-preview" controls style="width:100%;height:36px"></audio>
      </div>
      <div id="dec-out" class="muted" style="margin-top:.7rem"></div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>⚡ صف تأیید ۱۰ثانیه‌ای کاتالوگ و فورواردها (M1)</span>
        <div style="display:flex;gap:.38rem;flex-wrap:wrap">
          <button type="button" class="primary" onclick="syncForwards()">📨 همگام‌سازی فورواردهای اینستاگرام</button>
          <button type="button" class="ok" onclick="syncPending()">🤖 استخراج پست‌های خام (Qwen-VL)</button>
          {bulk_btn}
          <button type="button" class="sec" onclick="repairCatalogItems()">🧹 پاکسازی عناوین/قیمت</button>
        </div>
      </div>
      <div id="sync-out" class="muted" style="margin:.45rem 0"></div>
      {cat_rows}
    </div>
  </div>
</div>

<div id="t-market" class="panel">
  <div class="card">
    <h3 class="card-title">📊 رادار قیمت بازار (رقابتی: {sm["competitive"]} · گران: {sm["overpriced"]} · ارزان: {sm["underpriced"]} · قیمت دایرکت: {sm["on_request"]})</h3>
    <div class="table-wrap">
      <table><thead><tr><th>محصول</th><th>قیمت شما</th><th>میانه بازار</th><th>وضعیت</th><th>پیشنهاد</th><th>اصلاح سریع</th></tr></thead><tbody>{bench_rows}</tbody></table>
    </div>
  </div>
  <div class="card">
    <h3 class="card-title">💬 بازیابی فروش ازدست‌رفته (۲۴ساعته: {recovery["within_24h_count"]} · منقضی: {recovery["expired_window_count"]})</h3>
    {lead_rows}
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.75rem">
      <button type="button" class="sec" onclick="runRecovery(true)">پیش‌نمایش پیام پیگیری</button>
      <button type="button" class="ok" onclick="runRecovery(false)">ارسال واقعی (پنجره ۲۴ساعته)</button>
      <button type="button" class="primary" onclick="suggestCampaigns()">🎯 پیشنهاد کمپین و پکیج</button>
      <button type="button" class="warn" onclick="optimizeCaptions()">✍️ بهینه‌سازی کپشن محصولات</button>
    </div>
    <div id="rec-out" style="margin-top:.65rem"></div>
    <div id="growth-out" style="margin-top:.65rem"></div>
  </div>
</div>

<div id="t-commerce" class="panel">
  <div class="cols">
    <div class="card">
      <h3 class="card-title">💰 دفترکل مالی و تسویه (M7 Finance)</h3>
      <div class="row"><span>فروش کل (GMV تأییدشده)</span><b>{int(pnl["gross_gmv_toman"]):,} تومان</b></div>
      <div class="row"><span>فروش کانال ایجنتی (AICO)</span><b>{int(pnl["aico_gmv_toman"]):,} تومان</b></div>
      <div class="row"><span>کارمزد کانال + درگاه + پیجا</span><b>{int(pnl["channel_fees_toman"] + pnl["gateway_fees_toman"] + pnl["peyja_fees_toman"]):,} تومان</b></div>
      <div class="row"><span>در سپرده‌امانی (Escrow)</span><b>{int(pnl["escrow_held_toman"]):,} تومان</b></div>
      <div class="row"><span>قابل تسویه خالص فروشنده</span><b style="color:var(--emerald)">{int(pnl["net_available_payout_toman"]):,} تومان</b></div>
    </div>
    <div class="card">
      <h3 class="card-title">🏪 توزیع چندکاناله (باسلام · ترب · بازارچه پیجا)</h3>
      {booth_rows}
      <div style="display:flex;gap:.5rem;margin-top:.75rem;flex-wrap:wrap">
        <select id="b-plat"><option value="basalam">باسلام</option><option value="torob">ترب</option><option value="peyja_marketplace">بازارچه پیجا</option></select>
        <input id="b-handle" placeholder="شناسه غرفه..." style="flex:1;min-width:140px">
        <button type="button" class="ok" onclick="addBooth()">ساخت غرفه + همگام‌سازی</button>
      </div>
    </div>
  </div>
  <div class="card">
    <h3 class="card-title">📦 سفارش‌های اخیر</h3>
    <div class="table-wrap">
      <table><thead><tr><th>شماره سفارش</th><th>کانال</th><th>جمع کل</th><th>وضعیت</th></tr></thead><tbody>{ord_rows}</tbody></table>
    </div>
  </div>
</div>

<div id="t-policy" class="panel">
  <div class="cols">
    <div class="card">
      <h3 class="card-title">🎚️ نردبان خودمختاری A0–A4</h3>
      <div style="display:flex;gap:.45rem;flex-wrap:wrap;margin-bottom:.8rem">
        {aut_buttons}
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.55rem">
        <label class="muted">ارسال تهران (تومان)<input id="pol-teh" type="number" value="{int(pol_d.get("shipping_tehran_toman", 65000))}" style="width:100%;margin-top:.25rem"></label>
        <label class="muted">سایر شهرها (تومان)<input id="pol-oth" type="number" value="{int(pol_d.get("shipping_other_toman", 85000))}" style="width:100%;margin-top:.25rem"></label>
        <label class="muted">آستانه ارسال رایگان<input id="pol-free" type="number" value="{int(pol_d.get("free_shipping_threshold_toman") or 0)}" style="width:100%;margin-top:.25rem"></label>
        <label class="muted">مهلت مرجوعی (روز)<input id="pol-ret" type="number" value="{int(pol_d.get("return_window_days", 7))}" style="width:100%;margin-top:.25rem"></label>
        <label class="muted">سقف تخفیف ایجنت (٪)<input id="pol-disc" type="number" step="0.5" value="{float(pol_d.get("max_discount_pct", 5.0))}" style="width:100%;margin-top:.25rem"></label>
      </div>
      <button type="button" class="ok" style="margin-top:.85rem" onclick="savePolicy()">ذخیره قوانین فروشگاه</button>
    </div>
    <div class="card">
      <h3 class="card-title">🔐 پاسپورت اعتماد، یادگیری و حاکمیت داده</h3>
      <div class="row"><span>تصحیح انسانی ذخیره‌شده</span><b>{human_edits}</b></div>
      <div class="row"><span>پاسخ‌های فروشنده در چت (Echo)</span><b>{echo_learnings}</b></div>
      <div class="row"><span>نسبت تأیید کاتالوگ (تجربه: {int(lstats.get("experience_total") or 0)})</span><b>{auto_confirm_pct}٪</b></div>
      <div class="row"><span>لینک پاسپورت عمومی اعتماد</span><a style="color:var(--sky)" href="/trust/{pid}">/trust/{pid} ↗</a></div>
      <div style="margin-top:.75rem"><a class="btn btn-sec" href="/api/seller/export?page_id={pid}">⬇️ خروجی کامل JSON (بدون قفل‌شدگی)</a></div>
    </div>
  </div>
  <div class="card">
    <h3 class="card-title">🧠 پروب زنده Qwen از همین هاست cPanel</h3>
    <p class="muted">بررسی می‌کند آیا همین سرور وب به مدل Qwen (<code>QWEN_BASE_URL</code>) دسترسی دارد یا خیر.</p>
    <div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.6rem">
      <button type="button" class="primary" onclick="probeLlm(false,false)">بررسی /models (سریع)</button>
      <button type="button" class="sec" onclick="probeLlm(true,false)">تست متنی JSON</button>
      <button type="button" class="ok" onclick="probeLlm(true,true)">🖼️ تست کامل متن + تصویر (Qwen-VL-30B)</button>
    </div>
    <div id="llm-out" class="outbox">برای تست دکمه بالا را بزنید. اندپوینت‌های ماشین: /mcp · /.well-known/ucp · /a2a · /llms.txt · /feeds/products.xml</div>
  </div>
</div>
"""

    scripts = f"""<script>
const PID = {pid};
const PENDING_PRICED = {pending_json};
let _recMedia = null;
let _recChunks = [];
let _recordedBlob = null;
let _speechRec = null;

function switchPage(v) {{ location.href = '/dashboard?page_id=' + encodeURIComponent(v) + (location.hash || ''); }}
function showTab(id, btn) {{
  var panel = document.getElementById(id);
  if (!panel) return;
  document.querySelectorAll('.panel').forEach(function(p) {{ p.classList.remove('active'); }});
  document.querySelectorAll('.tab').forEach(function(b) {{ b.classList.remove('active'); }});
  panel.classList.add('active');
  if (btn) btn.classList.add('active');
  else {{
    var match = document.querySelector('.tab[data-tab="' + id + '"]');
    if (match) match.classList.add('active');
  }}
  if (history.replaceState) history.replaceState(null, '', '#' + id);
}}
document.addEventListener('DOMContentLoaded', function() {{
  var h = (location.hash || '').replace('#', '');
  if (h && document.getElementById(h)) showTab(h);
}});
async function setAut(v) {{
  await fetch('/api/seller/policy', {{method:'PUT', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, autonomy_level:v}})}});
  location.reload();
}}
async function toggleKS(en) {{
  await fetch('/api/seller/kill-switch', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, enabled:en}})}});
  location.reload();
}}
async function ansGap(id) {{
  const txt = document.getElementById('ka-' + id).value.trim();
  if (!txt) return;
  await fetch('/api/seller/knowledge/' + id + '/answer', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{answer_text:txt}})}});
  location.reload();
}}
function _appendCopBubble(role, text, metaHtml, actions) {{
  var stream = document.getElementById('cop-chat');
  var oldOut = document.getElementById('cop-out');
  if (oldOut) oldOut.removeAttribute('id');
  var div = document.createElement('div');
  div.className = 'msg-bubble ' + (role === 'user' ? 'msg-user' : 'msg-bot');
  if (role === 'bot') div.id = 'cop-out';
  var htmlBody = '<div>' + pjEsc(text) + '</div>' + (metaHtml || '');
  div.innerHTML = htmlBody;
  if (actions && actions.length) {{
    var actRow = document.createElement('div');
    actRow.className = 'msg-acts';
    actions.forEach(function(a) {{
      if (String(a.method || 'GET').toUpperCase() === 'GET') {{
        var lk = document.createElement('a');
        lk.className = 'btn btn-sec';
        lk.href = a.endpoint || '#';
        lk.textContent = a.label || 'مشاهده';
        actRow.appendChild(lk);
      }} else {{
        var bt = document.createElement('button');
        bt.type = 'button';
        bt.className = 'ok';
        bt.textContent = a.label || 'اجرا';
        bt.onclick = async function() {{
          bt.disabled = true;
          try {{
            var ar = await fetch(a.endpoint, {{
              method: a.method || 'POST',
              headers: {{'Content-Type': 'application/json'}},
              body: JSON.stringify(a.payload || {{}})
            }});
            var ad = await ar.json();
            pjToast(ar.ok ? 'اقدام دستیار با موفقیت اجرا شد ✓' : ('خطا: ' + JSON.stringify(ad)));
            _appendCopBubble('bot', ar.ok ? ('✓ انجام شد: ' + (a.label || 'به‌روزرسانی')) : ('خطا در اجرا: ' + JSON.stringify(ad)), '', []);
          }} catch (err) {{
            pjToast('خطا: ' + err.message);
          }} finally {{
            bt.disabled = false;
          }}
        }};
        actRow.appendChild(bt);
      }}
    }});
    div.appendChild(actRow);
  }}
  stream.appendChild(div);
  stream.scrollTop = stream.scrollHeight;
}}
function dictateCopilot() {{
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {{
    pjToast('تشخیص گفتار زنده مرورگر در دسترس نیست — پیام را تایپ کنید');
    return;
  }}
  var rec = new SR();
  rec.lang = 'fa-IR';
  rec.interimResults = false;
  var btn = document.getElementById('cop-mic');
  btn.textContent = '⏹️ گوش می‌دهم...';
  rec.onresult = function(ev) {{
    var tx = (ev.results && ev.results[0] && ev.results[0][0]) ? ev.results[0][0].transcript : '';
    if (tx) {{
      document.getElementById('cop-q').value = tx;
      askCop();
    }}
  }};
  rec.onend = function() {{ btn.textContent = '🎙️ پرسش صوتی'; }};
  rec.onerror = function() {{ btn.textContent = '🎙️ پرسش صوتی'; }};
  rec.start();
}}
async function askCop(preset) {{
  const el = document.getElementById('cop-q');
  if (preset) el.value = preset;
  const msg = el.value.trim();
  if (!msg) return;
  const useLlm = document.getElementById('cop-llm').checked;
  _appendCopBubble('user', msg, '', []);
  el.value = '';
  const r = await fetch('/api/seller/copilot', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{page_id: PID, message: msg, use_llm: useLlm}})
  }});
  const d = await r.json();
  const badge = d.used_llm
    ? '<div style="margin-top:.35rem"><span class="pill ok">✨ تحلیل با Qwen (مستند به دیتابیس)</span></div>'
    : '<div style="margin-top:.35rem"><span class="pill sky">⚡ پاسخ دقیق از دیتابیس زنده</span></div>';
  _appendCopBubble('bot', d.reply_fa || JSON.stringify(d), badge, d.actions || []);
}}
async function saveSku(id, act) {{
  const pv = document.getElementById('cp-' + id).value;
  const sv = document.getElementById('cs-' + id).value;
  await fetch('/api/seller/catalog/bulk-verify', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, decisions:[{{product_id:id, action:act, price_toman:pv?parseInt(pv,10):null, on_hand:sv!==''?parseInt(sv,10):null}}]}})}});
  pjToast(act === 'confirm' ? 'تأیید و منتشر شد ✓' : 'رد شد');
  setTimeout(function() {{ location.reload(); }}, 500);
}}
async function bulkConfirmAll() {{
  if (!PENDING_PRICED.length) return;
  const decs = PENDING_PRICED.map(function(x) {{
    return {{product_id: x.product_id, action: 'confirm', price_toman: x.price_toman}};
  }});
  const r = await fetch('/api/seller/catalog/bulk-verify', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{page_id: PID, decisions: decs}})
  }});
  if (r.ok) {{
    pjToast('همه کالاهای قیمت‌دار تأیید شدند ✓');
    setTimeout(function() {{ location.reload(); }}, 600);
  }}
}}
async function repairCatalogItems() {{
  const r = await fetch('/api/seller/catalog/repair', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{page_id: PID}})
  }});
  const d = await r.json();
  pjToast('پاکسازی انجام شد: ' + (d.titles_cleaned || 0) + ' عنوان، ' + (d.prices_repaired || 0) + ' قیمت اصلاح‌شده');
  setTimeout(function() {{ location.reload(); }}, 700);
}}
async function applyMedianPrice(prodId, priceToman) {{
  const r = await fetch('/api/catalog/' + prodId + '/review', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{action: 'confirm', price_toman: priceToman}})
  }});
  if (r.ok) {{
    pjToast('قیمت به میانه بازار تنظیم و تأیید شد ✓');
    setTimeout(function() {{ location.reload(); }}, 500);
  }}
}}
async function applyCustomBenchPrice(prodId) {{
  const el = document.getElementById('rp-' + prodId);
  if (!el || !el.value) return;
  await applyMedianPrice(prodId, parseInt(el.value, 10));
}}
async function quickPriceSet(prodId) {{
  const val = document.getElementById('qp-' + prodId).value;
  if (!val) return;
  const r = await fetch('/api/catalog/' + prodId + '/review', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{action:'confirm', price_toman:parseInt(val,10)}})}});
  if (r.ok) {{
    pjToast('قیمت ثبت و محصول منتشر شد ✓');
    document.getElementById('qps-' + prodId).textContent = Number(val).toLocaleString('en-US') + ' تومان ✓';
  }}
}}
async function syncPending() {{
  document.getElementById('sync-out').textContent = 'در حال استخراج از پست‌ها و فورواردهای خام با Qwen-VL...';
  const r = await fetch('/api/seller/catalog/sync-pending', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID}})}});
  const d = await r.json();
  document.getElementById('sync-out').innerHTML =
    '<span class="pill ok">پردازش‌شده: ' + (d.processed || 0) + '</span> '
    + '<span class="pill sky">فوروارد دایرکت: ' + (d.replayed_forwards || 0) + '</span> '
    + '<span class="pill">چت واکشی‌شده: ' + (d.fetched_threads || 0) + '</span> '
    + '<span class="pill">فایل مدیا: ' + (d.archived_files || 0) + '</span> '
    + '<span class="pill ok">محصول جدید: ' + (d.products || 0) + '</span> '
    + '<span class="pill">VLM=' + d.used_vlm + '</span>';
  if ((d.products || 0) > 0) setTimeout(function() {{ location.reload(); }}, 900);
}}
async function syncForwards() {{
  document.getElementById('sync-out').textContent = 'در حال همگام‌سازی لاگ‌ها، چت‌ها و فورواردهای دایرکت از BoxAPI...';
  const r = await fetch('/api/seller/sync-official-forwards', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID}})}});
  const d = await r.json();
  const ls = (d.official_triggered && d.official_triggered.logs_synced) ? d.official_triggered.logs_synced : {{}};
  document.getElementById('sync-out').innerHTML =
    '<span class="pill ok">فورواردهای دایرکت: ' + ((d.replayed_forwards || 0) + (ls.forwarded_items || 0)) + '</span> '
    + '<span class="pill sky">چت‌ها: ' + ((d.fetched_threads || 0) + (ls.threads_requested || 0)) + '</span> '
    + '<span class="pill">لاگ‌ها: ' + (ls.logs_fetched || 0) + '</span> '
    + '<span class="pill">فایل مدیا: ' + (d.archived_files || 0) + '</span> '
    + '<span class="pill ok">محصول جدید: ' + (d.products || 0) + '</span>';
  pjToast('همگام‌سازی فورواردها انجام شد ✓');
  if ((d.products || 0) > 0) setTimeout(function() {{ location.reload(); }}, 950);
}}
function fillDecSample(s) {{
  var box = document.getElementById('dec-txt');
  box.value = s;
}}
function startLiveDictation() {{
  var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  var btn = document.getElementById('speech-btn');
  if (_speechRec) {{
    try {{ _speechRec.stop(); }} catch (e) {{}}
    _speechRec = null;
    btn.textContent = '🗣️ گفتار زنده (فارسی)';
    return;
  }}
  if (!SR) {{
    pjToast('گفتار زنده مرورگر پشتیبانی نمی‌شود — از ضبط یا فایل ویس استفاده کنید');
    return;
  }}
  var rec = new SR();
  rec.lang = 'fa-IR';
  rec.continuous = true;
  rec.interimResults = true;
  _speechRec = rec;
  var baseTxt = document.getElementById('dec-txt').value.trim();
  btn.textContent = '⏹️ توقف گفتار زنده';
  rec.onresult = function(ev) {{
    var full = '';
    for (var i = 0; i < ev.results.length; i++) {{
      full += ev.results[i][0].transcript + ' ';
    }}
    document.getElementById('dec-txt').value = (baseTxt ? baseTxt + '\\n' : '') + full.trim();
  }};
  rec.onend = function() {{ _speechRec = null; btn.textContent = '🗣️ گفتار زنده (فارسی)'; }};
  rec.onerror = function() {{ _speechRec = null; btn.textContent = '🗣️ گفتار زنده (فارسی)'; }};
  rec.start();
}}
function previewAudioFile(inp) {{
  if (inp.files && inp.files[0]) {{
    var u = URL.createObjectURL(inp.files[0]);
    var aud = document.getElementById('dec-audio-preview');
    aud.src = u;
    document.getElementById('dec-audio-wrap').style.display = 'block';
  }}
}}
async function toggleVoiceRec() {{
  const btn = document.getElementById('rec-btn');
  if (_recMedia && _recMedia.state === 'recording') {{
    _recMedia.stop();
    btn.classList.remove('recording');
    btn.textContent = '🎙️ ضبط مجدد فایل ویس';
    return;
  }}
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {{
    pjToast('ضبط مستقیم در این مرورگر فعال نیست؛ از «گفتار زنده» یا فایل صوتی استفاده کنید');
    return;
  }}
  try {{
    const stream = await navigator.mediaDevices.getUserMedia({{audio: true}});
    _recChunks = [];
    _recMedia = new MediaRecorder(stream);
    _recMedia.ondataavailable = function(e) {{ if (e.data && e.data.size) _recChunks.push(e.data); }};
    _recMedia.onstop = function() {{
      _recordedBlob = new Blob(_recChunks, {{type: _recMedia.mimeType || 'audio/webm'}});
      stream.getTracks().forEach(function(t) {{ t.stop(); }});
      var aud = document.getElementById('dec-audio-preview');
      aud.src = URL.createObjectURL(_recordedBlob);
      document.getElementById('dec-audio-wrap').style.display = 'block';
      document.getElementById('dec-out').innerHTML = '<span class="pill ok">🎙️ ویس آماده ارسال (' + Math.round(_recordedBlob.size / 1024) + ' KB) — روی «ثبت فوری در کاتالوگ» بزنید.</span>';
    }};
    _recMedia.start();
    btn.classList.add('recording');
    btn.textContent = '⏹️ توقف ضبط';
  }} catch (e) {{
    pjToast('دسترسی میکروفون رد شد');
  }}
}}
function _renderDeclaredItems(d) {{
  const out = document.getElementById('dec-out');
  const items = d.items || [];
  let hdr = '<div style="margin-bottom:.45rem"><b>ثبت شد:</b> ' + (d.created || 0) + ' جدید، ' + (d.merged || 0) + ' به‌روزرسانی — <a style="color:var(--sky)" href="/catalog?page_id=' + PID + '">مشاهده در /catalog ↗</a></div>';
  if (d.asr_status && d.asr_status !== 'ok' && d.asr_message_fa) {{
    hdr += '<div class="pill warn" style="white-space:normal;border-radius:10px;margin-bottom:.45rem">' + pjEsc(d.asr_message_fa) + '</div>';
  }}
  if (d.transcript) hdr += '<div class="pill sky" style="white-space:normal;border-radius:10px;margin-bottom:.4rem">متن تشخیص‌داده‌شده: ' + pjEsc(d.transcript) + '</div>';
  const cards = items.map(function(it) {{
    const pills = [];
    if (it.brand) pills.push('<span class="pill">' + pjEsc(it.brand) + '</span>');
    if (it.volume_ml) pills.push('<span class="pill sky">حجم: ' + pjEsc(it.volume_ml) + ' میل</span>');
    else if (it.sizes && it.sizes.length) pills.push('<span class="pill sky">سایز: ' + pjEsc(it.sizes.join('، ')) + '</span>');
    if (it.pack_unit) pills.push('<span class="pill">بسته‌بندی: ' + pjEsc(it.pack_unit) + '</span>');
    const prBlock = it.price_toman
      ? '<span class="pill ok">' + Number(it.price_toman).toLocaleString('en-US') + ' تومان</span>'
      : '<span id="qps-' + it.product_id + '" style="display:inline-flex;gap:.3rem;align-items:center"><input id="qp-' + it.product_id + '" type="number" placeholder="قیمت تومان" style="max-width:120px;padding:.25rem .45rem"><button class="ok" style="padding:.25rem .55rem" onclick="quickPriceSet(' + it.product_id + ')">ثبت قیمت</button></span>';
    return '<div class="parsed-item"><div style="display:flex;justify-content:space-between;align-items:center;gap:.4rem;flex-wrap:wrap"><b>' + pjEsc(it.title_fa) + '</b>' + prBlock + '</div><div style="display:flex;gap:.35rem;flex-wrap:wrap">' + pills.join('') + '</div></div>';
  }}).join('');
  out.innerHTML = hdr + cards;
}}
async function submitDeclared() {{
  const txt = document.getElementById('dec-txt').value.trim();
  const f = document.getElementById('dec-img').files[0];
  const af = document.getElementById('dec-audio').files[0] || _recordedBlob;
  if (!txt && !f && !af) return;
  const st = document.getElementById('dec-stock').value;
  const stock = st !== '' ? parseInt(st, 10) : null;
  const autoConfirm = document.getElementById('dec-confirm').checked;
  const readB64 = function(file) {{ return new Promise(function(res, rej) {{ const rd = new FileReader(); rd.onload = function() {{ res(String(rd.result || '')); }}; rd.onerror = rej; rd.readAsDataURL(file); }}); }};
  if (f || af) {{
    document.getElementById('dec-out').textContent = 'در حال استخراج صوتی/تصویری (ASR + Qwen-VL)...';
    const payload = {{page_id:PID, transcript_text:txt || null, default_on_hand:stock, auto_confirm:autoConfirm, use_llm:true}};
    if (f) {{ payload.image_base64 = await readB64(f); payload.image_ext = (f.name.split('.').pop() || 'jpg').toLowerCase(); }}
    if (af) {{
      payload.audio_base64 = await readB64(af);
      payload.audio_ext = (af.name ? (af.name.split('.').pop() || 'ogg') : 'webm').toLowerCase();
    }}
    const r = await fetch('/api/seller/ingest-voice', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(payload)}});
    const d = await r.json();
    _recordedBlob = null;
    _renderDeclaredItems(d);
    return;
  }}
  document.getElementById('dec-out').textContent = 'در حال استخراج ساخت‌یافته...';
  const r = await fetch('/api/seller/ingest-declared', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, items_text:txt, default_on_hand:stock, auto_confirm:autoConfirm}})}});
  const d = await r.json();
  _renderDeclaredItems(d);
}}
async function runRecovery(dry) {{
  const r = await fetch('/api/seller/recovery/dispatch', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, dry_run:dry}})}});
  const d = await r.json();
  const items = d.items || [];
  const box = document.getElementById('rec-out');
  if (!items.length) {{
    box.innerHTML = '<div class="pill ok">مشتریِ بی‌پاسخِ قابل پیگیری در ۲۴ ساعت اخیر وجود ندارد.</div>';
    return;
  }}
  box.innerHTML = items.map(function(x) {{
    return '<div class="parsed-item"><div style="display:flex;justify-content:space-between;gap:.5rem">'
      + '<b>' + pjEsc(x.product_hint || 'سفارش دایرکت') + '</b>'
      + '<span class="pill ' + (x.status === 'sent' ? 'ok' : 'sky') + '">' + pjEsc(x.status) + '</span></div>'
      + '<div class="muted">' + pjEsc(x.message_fa || x.reason || '') + '</div></div>';
  }}).join('');
}}
function copyTarget(elId, label) {{
  var el = document.getElementById(elId);
  if (el) pjCopy(el.textContent || '', label);
}}
async function suggestCampaigns() {{
  const box = document.getElementById('growth-out');
  box.innerHTML = '<div class="muted">در حال طراحی کمپین...</div>';
  const r = await fetch('/api/seller/campaigns/suggest', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID}})}});
  const d = await r.json();
  const camps = d.campaigns || [];
  if (!camps.length) {{
    box.innerHTML = '<div class="pill warn">کالای قیمت‌دار کافی برای کمپین ثبت نشده است.</div>';
    return;
  }}
  box.innerHTML = '<div class="camp-grid">' + camps.map(function(c, idx) {{
    var copyId = 'camp-copy-' + idx;
    return '<div class="camp-card">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:.4rem"><b>' + pjEsc(c.title) + '</b><span class="pill ok">' + (c.discount_pct || 0) + '٪ تخفیف</span></div>'
      + '<div class="muted">' + pjEsc(c.reason || '') + '</div>'
      + '<div id="' + copyId + '" style="font-size:.82rem">' + pjEsc(c.story_copy_fa || '') + '</div>'
      + '<button type="button" class="sec" data-cid="' + copyId + '" onclick="copyTarget(this.dataset.cid, \\'متن کمپین\\')">📋 کپی متن استوری</button>'
      + '</div>';
  }}).join('') + '</div>';
}}
async function optimizeCaptions() {{
  const box = document.getElementById('growth-out');
  box.innerHTML = '<div class="muted">در حال بازنویسی کپشن‌ها...</div>';
  const r = await fetch('/api/seller/captions/optimize', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, use_llm:true}})}});
  const d = await r.json();
  const items = d.items || [];
  if (!items.length) {{
    box.innerHTML = '<div class="pill ok">همه محصولات قیمت و کپشن کامل دارند.</div>';
    return;
  }}
  box.innerHTML = '<div class="camp-grid">' + items.map(function(it, idx) {{
    var capId = 'cap-copy-' + idx;
    return '<div class="camp-card">'
      + '<b>' + pjEsc(it.title_fa) + '</b>'
      + '<pre id="' + capId + '" style="margin:0;white-space:pre-wrap;font-family:inherit;direction:rtl;font-size:.8rem">' + pjEsc(it.optimized_caption_fa || '') + '</pre>'
      + '<button type="button" class="sec" data-cid="' + capId + '" onclick="copyTarget(this.dataset.cid, \\'کپشن محصول\\')">📋 کپی کپشن</button>'
      + '</div>';
  }}).join('') + '</div>';
}}
async function savePolicy() {{
  await fetch('/api/seller/policy', {{method:'PUT', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, shipping_tehran_toman:parseInt(document.getElementById('pol-teh').value||'0',10), shipping_other_toman:parseInt(document.getElementById('pol-oth').value||'0',10), free_shipping_threshold_toman:parseInt(document.getElementById('pol-free').value||'0',10), return_window_days:parseInt(document.getElementById('pol-ret').value||'7',10), max_discount_pct:parseFloat(document.getElementById('pol-disc').value||'0')}})}});
  pjToast('قوانین فروشگاه ذخیره شد ✓');
  setTimeout(function() {{ location.reload(); }}, 500);
}}
async function addBooth() {{
  const h = document.getElementById('b-handle').value.trim();
  if (!h) return;
  const r = await fetch('/api/syndication/booths', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{page_id:PID, platform:document.getElementById('b-plat').value, booth_handle:h}})}});
  const d = await r.json();
  if (r.ok && d.booth && d.booth.id) {{
    await fetch('/api/syndication/booths/' + d.booth.id + '/sync', {{method:'POST'}});
  }}
  pjToast('غرفه ساخته و همگام‌سازی شد ✓');
  setTimeout(function() {{ location.reload(); }}, 500);
}}
async function syncBooth(bid) {{
  const r = await fetch('/api/syndication/booths/' + bid + '/sync', {{method:'POST'}});
  const d = await r.json();
  pjToast(r.ok ? ('همگام‌سازی انجام شد: ' + (d.synced_skus || 0) + ' محصول ✓') : 'خطا در همگام‌سازی');
  setTimeout(function() {{ location.reload(); }}, 600);
}}
async function probeLlm(chat, vis) {{
  const out = document.getElementById('llm-out');
  out.textContent = 'در حال بررسی زنده از هاست...';
  const r = await fetch('/api/system/llm-probe?reload_env=1&chat_test=' + (chat ? '1' : '0') + '&vision_test=' + (vis ? '1' : '0'));
  const d = await r.json();
  const okBadge = d.reachable ? '<span class="pill ok">✓ متصل به Qwen</span>' : '<span class="pill bad">✗ عدم دسترسی</span>';
  const modelPill = d.configured_model ? '<span class="pill sky">مدل: ' + pjEsc(d.configured_model) + '</span>' : '';
  const latPill = d.chat_latency_ms ? '<span class="pill">تأخیر متن: ' + d.chat_latency_ms + ' ms</span>' : '';
  const visPill = d.vision_test_ok !== undefined ? ('<span class="pill ' + (d.vision_test_ok ? 'ok' : 'warn') + '">بینایی (VL): ' + (d.vision_test_ok ? 'سالم ✓' : 'خطا') + '</span>') : '';
  out.innerHTML = '<div style="display:flex;gap:.45rem;flex-wrap:wrap;margin-bottom:.55rem">'
    + okBadge + modelPill + latPill + visPill + '</div>'
    + (d.advice_fa ? ('<div style="margin-bottom:.5rem">' + pjEsc(d.advice_fa) + '</div>') : '')
    + '<details><summary style="cursor:pointer" class="muted">جزئیات فنی JSON</summary><pre style="margin:.4rem 0 0">' + pjEsc(JSON.stringify(d, null, 2)) + '</pre></details>';
}}
</script>"""

    return render_shell_page(
        title="کنسول سیستم‌عامل فروش پیجا",
        active_nav="dashboard",
        page_id=pid,
        nav_right_html=nav_right,
        body_html=body,
        extra_css=_DASH_CSS,
        script_html=scripts,
    )
