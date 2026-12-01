"""سیستم طراحی یکپارچه و مینیمالِ لوکس پیجا (Obsidian & Jade Retail OS — RTL Sandbox-Safe)."""

from __future__ import annotations

import html

BRAND_SVG = """<svg width="34" height="34" viewBox="0 0 36 36" fill="none" aria-hidden="true">
  <defs>
    <linearGradient id="pjg" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#10b981"/>
      <stop offset="55%" stop-color="#06b6d4"/>
      <stop offset="100%" stop-color="#f43f5e"/>
    </linearGradient>
  </defs>
  <rect x="2" y="2" width="32" height="32" rx="10" fill="url(#pjg)" fill-opacity="0.16" stroke="url(#pjg)" stroke-width="1.6"/>
  <path d="M12 24V12.5C12 11.4 12.9 10.5 14 10.5H20.5C23 10.5 24.8 12.2 24.8 14.5C24.8 16.8 23 18.5 20.5 18.5H15.5" stroke="#34d399" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="23.5" cy="23.5" r="2.5" fill="#fb7185"/>
</svg>"""

BASE_CSS = """
:root {
  --bg-0: #060913;
  --bg-1: #0b1120;
  --bg-2: #111827;
  --surface: rgba(17, 24, 39, 0.78);
  --surface-solid: #111827;
  --surface-2: rgba(30, 41, 59, 0.65);
  --border: rgba(148, 163, 184, 0.16);
  --border-hi: rgba(56, 189, 248, 0.35);
  --text: #f8fafc;
  --text-2: #cbd5e1;
  --muted: #94a3b8;
  --emerald: #10b981;
  --emerald-2: #34d399;
  --sky: #38bdf8;
  --amber: #f59e0b;
  --rose: #fb7185;
  --danger: #ef4444;
  --radius-sm: 10px;
  --radius-md: 14px;
  --radius-lg: 20px;
  --shadow: 0 20px 50px rgba(2, 6, 23, 0.55);
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: 'Vazirmatn', 'IRANSansX', 'IRANSans', 'Sahel', 'Tahoma', system-ui, -apple-system, sans-serif;
  background:
    radial-gradient(900px 420px at 88% -8%, rgba(16, 185, 129, 0.14), transparent 60%),
    radial-gradient(800px 400px at 12% 0%, rgba(56, 189, 248, 0.12), transparent 58%),
    radial-gradient(600px 380px at 50% 100%, rgba(244, 63, 94, 0.08), transparent 65%),
    var(--bg-0);
  color: var(--text);
  line-height: 1.65;
  min-height: 100vh;
  font-feature-settings: "tnum";
}
a { color: inherit; }
code, pre {
  font-family: ui-monospace, 'Cascadia Code', Menlo, monospace;
  direction: ltr;
  unicode-bidi: embed;
}
.shell {
  max-width: 1320px;
  margin: 0 auto;
  padding: 1.1rem 1.25rem 3rem;
}
/* ── نوار ناوبری یکپارچه ── */
.pj-nav {
  position: sticky;
  top: 0.65rem;
  z-index: 40;
  max-width: 1320px;
  margin: 0.65rem auto 1.2rem;
  padding: 0.7rem 1.1rem;
  background: rgba(11, 17, 32, 0.86);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: 0 12px 36px rgba(2, 6, 23, 0.45);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.85rem;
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
  gap: 0.4rem;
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
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.2), rgba(56, 189, 248, 0.16));
  border-color: rgba(52, 211, 153, 0.42);
  color: #ecfdf5;
}
.pj-nav-right {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
/* ── کارت و المان‌های مشترک ── */
.card {
  background: var(--surface);
  backdrop-filter: blur(12px);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 1.15rem;
  box-shadow: 0 8px 28px rgba(2, 6, 23, 0.3);
  transition: border-color 0.18s ease, transform 0.18s ease;
}
.card:hover { border-color: rgba(148, 163, 184, 0.28); }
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
  background: rgba(30, 41, 59, 0.85);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 0.22rem 0.65rem;
  font-size: 0.75rem;
  color: var(--text-2);
  white-space: nowrap;
}
.pill.ok { background: rgba(16, 185, 129, 0.16); border-color: rgba(52, 211, 153, 0.4); color: #a7f3d0; }
.pill.warn { background: rgba(245, 158, 11, 0.16); border-color: rgba(245, 158, 11, 0.4); color: #fde68a; }
.pill.bad { background: rgba(239, 68, 68, 0.16); border-color: rgba(239, 68, 68, 0.4); color: #fecaca; }
.pill.sky { background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.38); color: #bae6fd; }
.pill.rose { background: rgba(244, 63, 94, 0.14); border-color: rgba(244, 63, 94, 0.38); color: #fecdd3; }
/* ── دکمه‌ها و فرم‌ها ── */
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
  box-shadow: 0 4px 14px rgba(14, 165, 233, 0.28);
}
.btn-primary:hover, button.primary:hover { filter: brightness(1.08); transform: translateY(-1px); }
.btn-ok, button.ok {
  background: linear-gradient(135deg, #059669, #10b981);
  color: #fff;
  box-shadow: 0 4px 14px rgba(16, 185, 129, 0.25);
}
.btn-ok:hover, button.ok:hover { filter: brightness(1.08); transform: translateY(-1px); }
.btn-danger, button.danger, button.no {
  background: rgba(185, 28, 28, 0.88);
  color: #fef2f2;
  border-color: rgba(239, 68, 68, 0.35);
}
.btn-sec, button.sec {
  background: rgba(30, 41, 59, 0.85);
  color: var(--text);
  border-color: var(--border);
}
.btn-sec:hover, button.sec:hover { border-color: var(--border-hi); background: rgba(51, 65, 85, 0.78); }
.btn-warn, button.warn {
  background: linear-gradient(135deg, #d97706, #f59e0b);
  color: #fff;
}
input, select, textarea {
  font-family: inherit;
  font-size: 0.84rem;
  background: rgba(6, 9, 19, 0.85);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.52rem 0.75rem;
  outline: none;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
input:focus, select:focus, textarea:focus {
  border-color: var(--sky);
  box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.14);
}
textarea { min-height: 92px; resize: vertical; width: 100%; }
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
  border-bottom: 1px solid rgba(148, 163, 184, 0.08);
  vertical-align: middle;
}
tr:hover td { background: rgba(30, 41, 59, 0.3); }
.toast {
  position: fixed;
  bottom: 1.25rem;
  left: 1.25rem;
  z-index: 99;
  background: rgba(15, 23, 42, 0.96);
  border: 1px solid rgba(52, 211, 153, 0.5);
  color: #ecfdf5;
  padding: 0.72rem 1.05rem;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow);
  font-size: 0.83rem;
  display: none;
  max-width: min(420px, 92vw);
}
.toast.show { display: block; animation: pjPop 0.2s ease-out; }
@keyframes pjPop { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
.modal-backdrop {
  display: none;
  position: fixed;
  inset: 0;
  z-index: 80;
  background: rgba(2, 6, 23, 0.78);
  backdrop-filter: blur(6px);
  align-items: center;
  justify-content: center;
  padding: 1rem;
}
.modal-backdrop.open { display: flex; }
.modal-box {
  background: var(--bg-2);
  border: 1px solid var(--border-hi);
  border-radius: var(--radius-lg);
  padding: 1.4rem;
  width: min(450px, 100%);
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
@media (max-width: 720px) {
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
    return (
        f'<header class="pj-nav">'
        f'<a class="pj-brand" href="/">{BRAND_SVG}'
        f'<span><span class="pj-brand-title">پیجا · Peyja Supply OS</span>'
        f'<span class="pj-brand-sub">سیستم‌عامل هوشمند زنجیره عرضه آرایشی و ایجنتیک</span></span></a>'
        f'<nav class="pj-links">{links_html}</nav>'
        f'<div class="pj-nav-right">{right_html}</div>'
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
{script_html}
</body>
</html>"""
