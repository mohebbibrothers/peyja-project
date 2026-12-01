"""لایه‌ی نمایش یکپارچه (UI) پیجا — جدا از منطق دامنه و موتور استخراج."""

from peyja.ui.dashboard import render_dashboard_html
from peyja.ui.home import render_home_html
from peyja.ui.marketplace import render_marketplace_html
from peyja.ui.storefront import render_storefront_html
from peyja.ui.trust import render_trust_passport_html

__all__ = [
    "render_dashboard_html",
    "render_home_html",
    "render_marketplace_html",
    "render_storefront_html",
    "render_trust_passport_html",
]
