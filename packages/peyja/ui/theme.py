"""سیستم طراحی یکپارچه و لوکس پیجا (Atelier Beauty RTL — Light & Obsidian Themes, Sandbox-Safe)."""

from __future__ import annotations

import html

BRAND_SVG = """<svg width="36" height="36" viewBox="0 0 36 36" fill="none" aria-hidden="true">
  <defs>
    <linearGradient id="pjg" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#059669"/>
      <stop offset="52%" stop-color="#0ea5e9"/>
      <stop offset="100%" stop-color="#e11d48"/>
    </linearGradient>
  </defs>
  <rect x="2" y="2" width="32" height="32" rx="11" fill="url(#pjg)" fill-opacity="0.14" stroke="url(#pjg)" stroke-width="1.6"/>
  <path d="M12.2 24.5V12.5C12.2 11.4 13.1 10.5 14.2 10.5H20.4C22.9 10.5 24.7 12.1 24.7 14.4C24.7 16.7 22.9 18.4 20.4 18.4H15.6" stroke="#059669" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="23.5" cy="23.5" r="2.6" fill="#e11d48"/>
</svg>"""


def category_svg(category: str | None) -> str:
    """تصویر برداری اختصاصی دسته‌بندی آرایشی و بهداشتی (۱۰۰٪ آفلاین و سبک)."""
    cat = (category or "").strip().lower()
    if "sun" in cat or "ضد" in cat:
        return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(245,158,11,0.14)"/>
  <circle cx="21" cy="17" r="6" fill="#f59e0b" fill-opacity="0.28" stroke="#d97706" stroke-width="1.7"/>
  <path d="M21 7v2.2M21 24.8V27M11 17h2.2M28.8 17H31M14 10l1.5 1.5M26.5 22.5L28 24M28 10l-1.5 1.5M15.5 22.5L14 24" stroke="#d97706" stroke-width="1.6" stroke-linecap="round"/>
  <rect x="14.5" y="26" width="13" height="9" rx="3" fill="#0ea5e9" fill-opacity="0.18" stroke="#0284c7" stroke-width="1.5"/>
</svg>"""
    if "lip" in cat or "رژ" in cat or "تینت" in cat or "بالم" in cat:
        return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(225,29,72,0.12)"/>
  <path d="M17.5 15.5L23.5 11.5C24.1 11.1 24.8 11.6 24.8 12.3V20H17.5V15.5Z" fill="#f43f5e" fill-opacity="0.32" stroke="#e11d48" stroke-width="1.6" stroke-linejoin="round"/>
  <rect x="16" y="20" width="10.2" height="12" rx="2.4" fill="rgba(148,163,184,0.18)" stroke="#64748b" stroke-width="1.5"/>
</svg>"""
    if "serum" in cat or "سرم" in cat or "toner" in cat or "تونر" in cat:
        return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(14,165,233,0.13)"/>
  <path d="M19 8.5h4v4h-4zM17 12.5h8v3.5h-8z" stroke="#0284c7" stroke-width="1.5" stroke-linejoin="round"/>
  <rect x="14.5" y="16" width="13" height="16.5" rx="4" fill="#38bdf8" fill-opacity="0.2" stroke="#0284c7" stroke-width="1.6"/>
  <path d="M17.5 23.5c2 1.2 5-1.2 7 0" stroke="#059669" stroke-width="1.6" stroke-linecap="round"/>
</svg>"""
    if "perfume" in cat or "عطر" in cat or "ادکلن" in cat:
        return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(168,85,247,0.12)"/>
  <rect x="18" y="9" width="6" height="4.5" rx="1.2" stroke="#9333ea" stroke-width="1.5"/>
  <rect x="13" y="15" width="16" height="17" rx="5" fill="#c084fc" fill-opacity="0.2" stroke="#9333ea" stroke-width="1.6"/>
  <circle cx="21" cy="23.5" r="3" stroke="#9333ea" stroke-width="1.4"/>
</svg>"""
    if "cleanser" in cat or "moisturizer" in cat or "skincare" in cat or "کرم" in cat:
        return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(16,185,129,0.13)"/>
  <rect x="13" y="13.5" width="16" height="4.5" rx="2" fill="#10b981" fill-opacity="0.24" stroke="#059669" stroke-width="1.5"/>
  <rect x="12" y="18" width="18" height="13.5" rx="4.5" fill="#34d399" fill-opacity="0.16" stroke="#059669" stroke-width="1.6"/>
  <path d="M16.5 24.5h9" stroke="#059669" stroke-width="1.5" stroke-linecap="round"/>
</svg>"""
    return """<svg width="42" height="42" viewBox="0 0 42 42" fill="none" aria-hidden="true">
  <rect width="42" height="42" rx="12" fill="rgba(16,185,129,0.12)"/>
  <path d="M21 9.5L23.9 16.4L31 19.2L23.9 22L21 29L18.1 22L11 19.2L18.1 16.4L21 9.5Z" fill="#10b981" fill-opacity="0.22" stroke="#059669" stroke-width="1.6" stroke-linejoin="round"/>
  <circle cx="29.5" cy="28.5" r="2.2" fill="#e11d48" fill-opacity="0.7"/>
</svg>"""


BASE_CSS = """
:root {
  --bg-0: #f7f6f2;
  --bg-1: #ffffff;
  --bg-2: #f1efe9;
  --surface: rgba(255, 255, 255, 0.92);
  --surface-solid: #ffffff;
  --surface-2: rgba(241, 245, 249, 0.9);
  --nav-bg: rgba(255, 255, 255, 0.92);
  --input-bg: #ffffff;
  --code-bg: #f8fafc;
  --border: rgba(15, 23, 42, 0.11);
  --border-hi: rgba(5, 150, 105, 0.42);
  --text: #0f172a;
  --text-2: #334155;
  --muted: #64748b;
  --emerald: #059669;
  --emerald-2: #047857;
  --sky: #0284c7;
  --amber: #d97706;
  --rose: #e11d48;
  --danger: #dc2626;
  --pill-bg: #f1f5f9;
  --pill-ok-bg: #ecfdf5;
  --pill-ok-fg: #065f46;
  --pill-ok-bd: #a7f3d0;
  --pill-warn-bg: #fffbeb;
  --pill-warn-fg: #92400e;
  --pill-warn-bd: #fde68a;
  --pill-bad-bg: #fef2f2;
  --pill-bad-fg: #991b1b;
  --pill-bad-bd: #fecaca;
  --pill-sky-bg: #f0f9ff;
  --pill-sky-fg: #075985;
  --pill-sky-bd: #bae6fd;
  --pill-rose-bg: #fff1f2;
  --pill-rose-fg: #9f1239;
  --pill-rose-bd: #fecdd3;
  --radius-sm: 10px;
  --radius-md: 16px;
  --radius-lg: 22px;
  --shadow: 0 18px 45px rgba(15, 23, 42, 0.08);
  --card-shadow: 0 6px 24px rgba(15, 23, 42, 0.05);
}
html[data-theme="dark"] {
  --bg-0: #060913;
  --bg-1: #0b1120;
  --bg-2: #111827;
  --surface: rgba(17, 24, 39, 0.84);
  --surface-solid: #111827;
  --surface-2: rgba(30, 41, 59, 0.72);
  --nav-bg: rgba(11, 17, 32, 0.88);
  --input-bg: rgba(6, 9, 19, 0.86);
  --code-bg: rgba(6, 9, 19, 0.78);
  --border: rgba(148, 163, 184, 0.16);
  --border-hi: rgba(56, 189, 248, 0.4);
  --text: #f8fafc;
  --text-2: #cbd5e1;
  --muted: #94a3b8;
  --emerald: #10b981;
  --emerald-2: #34d399;
  --sky: #38bdf8;
  --amber: #f59e0b;
  --rose: #fb7185;
  --danger: #ef4444;
  --pill-bg: rgba(30, 41, 59, 0.85);
  --pill-ok-bg: rgba(16, 185, 129, 0.16);
  --pill-ok-fg: #a7f3d0;
  --pill-ok-bd: rgba(52, 211, 153, 0.42);
  --pill-warn-bg: rgba(245, 158, 11, 0.16);
  --pill-warn-fg: #fde68a;
  --pill-warn-bd: rgba(245, 158, 11, 0.42);
  --pill-bad-bg: rgba(239, 68, 68, 0.16);
  --pill-bad-fg: #fecaca;
  --pill-bad-bd: rgba(239, 68, 68, 0.42);
  --pill-sky-bg: rgba(56, 189, 248, 0.14);
  --pill-sky-fg: #bae6fd;
  --pill-sky-bd: rgba(56, 189, 248, 0.4);
  --pill-rose-bg: rgba(244, 63, 94, 0.15);
  --pill-rose-fg: #fecdd3;
  --pill-rose-bd: rgba(244, 63, 94, 0.4);
  --shadow: 0 20px 50px rgba(2, 6, 23, 0.55);
  --card-shadow: 0 10px 30px rgba(2, 6, 23, 0.34);
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: 'Vazirmatn', 'IRANSansX', 'IRANSans', 'Sahel', 'Tahoma', system-ui, -apple-system, sans-serif;
  background:
    radial-gradient(900px 420px at 88% -6%, rgba(16, 185, 129, 0.1), transparent 60%),
    radial-gradient(800px 400px at 12% 0%, rgba(14, 165, 233, 0.08), transparent 58%),
    radial-gradient(620px 380px at 50% 100%, rgba(225, 29, 72, 0.06), transparent 65%),
    var(--bg-0);
  color: var(--text);
  line-height: 1.65;
  min-height: 100vh;
  font-feature-settings: "tnum";
  transition: background-color 0.2s ease, color 0.2s ease;
}
a { color: inherit; }
code, pre {
  font-family: ui-monospace, 'Cascadia Code', Menlo, monospace;
  direction: ltr;
  unicode-bidi: embed;
}
.shell {
  max-width: 1340px;
  margin: 0 auto;
  padding: 1rem 1.25rem 3.2rem;
}
.pj-nav {
  position: sticky;
  top: 0.6rem;
  z-index: 40;
  max-width: 1340px;
  margin: 0.6rem auto 1.15rem;
  padding: 0.68rem 1.1rem;
  background: var(--nav-bg);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}
.pj-brand {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  text-decoration: none;
}
.pj-brand-title {
  font-size: 1rem;
  font-weight: 800;
  letter-spacing: -0.01em;
  display: block;
}
.pj-brand-sub {
  font-size: 0.72rem;
  color: var(--muted);
  display: block;
}
.pj-links {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  align-items: center;
}
.pj-link {
  text-decoration: none;
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--text-2);
  padding: 0.42rem 0.85rem;
  border-radius: 999px;
  border: 1px solid transparent;
  transition: all 0.16s ease;
}
.pj-link:hover {
  background: var(--surface-2);
  color: var(--text);
  border-color: var(--border);
}
.pj-link.active {
  background: var(--pill-ok-bg);
  border-color: var(--pill-ok-bd);
  color: var(--pill-ok-fg);
}
.pj-nav-right {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex-wrap: wrap;
}
.card {
  background: var(--surface);
  backdrop-filter: blur(10px);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.15rem;
  box-shadow: var(--card-shadow);
  transition: border-color 0.18s ease, transform 0.18s ease;
}
.card:hover { border-color: var(--border-hi); }
.card-title {
  margin: 0 0 0.75rem;
  font-size: 0.98rem;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.muted { color: var(--muted); font-size: 0.82rem; }
.pill {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  background: var(--pill-bg);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.22rem 0.65rem;
  font-size: 0.75rem;
  color: var(--text-2);
  white-space: nowrap;
}
.pill.ok { background: var(--pill-ok-bg); border-color: var(--pill-ok-bd); color: var(--pill-ok-fg); }
.pill.warn { background: var(--pill-warn-bg); border-color: var(--pill-warn-bd); color: var(--pill-warn-fg); }
.pill.bad { background: var(--pill-bad-bg); border-color: var(--pill-bad-bd); color: var(--pill-bad-fg); }
.pill.sky { background: var(--pill-sky-bg); border-color: var(--pill-sky-bd); color: var(--pill-sky-fg); }
.pill.rose { background: var(--pill-rose-bg); border-color: var(--pill-rose-bd); color: var(--pill-rose-fg); }
.btn, button {
  font-family: inherit;
  font-size: 0.82rem;
  font-weight: 600;
  border-radius: var(--radius-sm);
  border: 1px solid transparent;
  padding: 0.48rem 0.9rem;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.38rem;
  text-decoration: none;
  transition: all 0.15s ease;
  white-space: nowrap;
}
.btn-primary, button.primary {
  background: linear-gradient(135deg, #0284c7, #0ea5e9);
  color: #fff;
  box-shadow: 0 4px 12px rgba(2, 132, 199, 0.22);
}
.btn-primary:hover, button.primary:hover { filter: brightness(1.06); transform: translateY(-1px); }
.btn-ok, button.ok {
  background: linear-gradient(135deg, #059669, #10b981);
  color: #fff;
  box-shadow: 0 4px 12px rgba(5, 150, 105, 0.22);
}
.btn-ok:hover, button.ok:hover { filter: brightness(1.06); transform: translateY(-1px); }
.btn-danger, button.danger, button.no {
  background: rgba(220, 38, 38, 0.9);
  color: #fff;
  border-color: rgba(239, 68, 68, 0.35);
}
.btn-sec, button.sec {
  background: var(--surface-2);
  color: var(--text);
  border-color: var(--border);
}
.btn-sec:hover, button.sec:hover { border-color: var(--border-hi); }
.btn-warn, button.warn {
  background: linear-gradient(135deg, #d97706, #f59e0b);
  color: #fff;
}
button:disabled { opacity: 0.55; cursor: wait; transform: none; }
input, select, textarea {
  font-family: inherit;
  font-size: 0.84rem;
  background: var(--input-bg);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.5rem 0.75rem;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
input:focus, select:focus, textarea:focus {
  border-color: var(--sky);
  box-shadow: 0 0 0 3px rgba(14, 165, 233, 0.15);
}
textarea { min-height: 94px; resize: vertical; width: 100%; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
th {
  text-align: right;
  color: var(--muted);
  font-weight: 600;
  padding: 0.6rem 0.55rem;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}
td {
  padding: 0.62rem 0.55rem;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}
tr:hover td { background: var(--surface-2); }
.toast {
  position: fixed;
  bottom: 1.25rem;
  left: 1.25rem;
  z-index: 99;
  background: #0f172a;
  border: 1px solid rgba(52, 211, 153, 0.5);
  color: #ecfdf5;
  padding: 0.72rem 1.05rem;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow);
  font-size: 0.83rem;
  display: none;
  max-width: min(440px, 92vw);
}
.toast.show { display: block; animation: pjPop 0.2s ease-out; }
@keyframes pjPop { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
.modal-backdrop {
  display: none;
  position: fixed;
  inset: 0;
  z-index: 80;
  background: rgba(15, 23, 42, 0.7);
  backdrop-filter: blur(6px);
  align-items: center;
  justify-content: center;
  padding: 1rem;
}
.modal-backdrop.open { display: flex; }
.modal-box {
  background: var(--surface-solid);
  border: 1px solid var(--border-hi);
  border-radius: var(--radius-lg);
  padding: 1.4rem;
  width: min(460px, 100%);
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.theme-btn {
  padding: 0.42rem 0.68rem;
  border-radius: 999px;
  font-size: 0.8rem;
}
@media (max-width: 760px) {
  .shell { padding: 0.75rem 0.75rem 2.5rem; }
  .pj-nav { padding: 0.65rem 0.85rem; top: 0.35rem; }
}
"""


def render_navbar(
    active: str,
    *,
    page_id: int | None = None,
    right_html: str = "",
) -> str:
    """نوار ناوبری یکپارچه بین همه بخش‌های سیستم‌عامل پیجا."""
    q = f"?page_id={int(page_id)}" if page_id else ""
    nav_items = [
        ("home", "/", "خانه و نقشه کلان"),
        ("dashboard", f"/dashboard{q}", "کنسول فروشنده"),
        ("catalog", f"/catalog{q}", "ویترین و تأیید کاتالوگ"),
        ("marketplace", "/marketplace", "بازارچه پیجا"),
    ]
    if page_id:
        nav_items.append(("trust", f"/trust/{int(page_id)}", "پاسپورت اعتماد"))

    links_html = "".join(
        f'<a class="pj-link {"active" if key == active else ""}" href="{href}">{html.escape(label)}</a>'
        for key, href, label in nav_items
    )
    theme_btn = '<button type="button" class="sec theme-btn" id="pjThemeBtn" onclick="pjToggleTheme()" title="تغییر تم روشن/تیره">🌙</button>'
    return (
        f'<header class="pj-nav">'
        f'<a class="pj-brand" href="/">{BRAND_SVG}'
        f'<span><span class="pj-brand-title">پیجا · Peyja Supply OS</span>'
        f'<span class="pj-brand-sub">سیستم‌عامل هوشمند زنجیره عرضه آرایشی و ایجنتیک</span></span></a>'
        f'<nav class="pj-links">{links_html}</nav>'
        f'<div class="pj-nav-right">{right_html}{theme_btn}</div>'
        f"</header>"
    )


def render_shell_page(
    *,
    title: str,
    active_nav: str,
    body_html: str,
    extra_css: str = "",
    page_id: int | None = None,
    nav_right_html: str = "",
    script_html: str = "",
) -> str:
    """پوسته HTML یکپارچه، راست‌به‌چپ، بدون وابستگی خارجی و کاملاً سازگار با sandbox."""
    nav = render_navbar(active_nav, page_id=page_id, right_html=nav_right_html)
    core_js = """<script>
(function(){
  try {
    var saved = localStorage.getItem('pj-theme') || 'light';
    if (saved === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
  } catch (e) {}
})();
function pjSyncThemeIcon() {
  var b = document.getElementById('pjThemeBtn');
  if (!b) return;
  var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  b.textContent = isDark ? '☀️' : '🌙';
}
function pjToggleTheme() {
  var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  if (isDark) {
    document.documentElement.removeAttribute('data-theme');
    try { localStorage.setItem('pj-theme', 'light'); } catch (e) {}
  } else {
    document.documentElement.setAttribute('data-theme', 'dark');
    try { localStorage.setItem('pj-theme', 'dark'); } catch (e) {}
  }
  pjSyncThemeIcon();
}
function pjEsc(s) {
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function pjToast(msg) {
  var el = document.getElementById('pjToast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  setTimeout(function(){ el.classList.remove('show'); }, 3600);
}
function pjCopy(txt, label) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(String(txt || '')).then(function(){
      pjToast((label || 'متن') + ' در حافظه کپی شد ✓');
    }).catch(function(){});
  }
}
document.addEventListener('DOMContentLoaded', pjSyncThemeIcon);
</script>"""
    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>{BASE_CSS}
{extra_css}</style>
</head>
<body>
{nav}
<main class="shell">
{body_html}
</main>
<div id="pjToast" class="toast" role="status" aria-live="polite"></div>
{core_js}
{script_html}
</body>
</html>"""
