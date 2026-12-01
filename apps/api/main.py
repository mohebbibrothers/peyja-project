"""API اصلی Peyja — FastAPI.

«سیستم‌عامل سمت عرضه» — فاز یک: ستون فقرات داده.
وب‌هوک روی چند مسیر مستقر است تا با هر تنظیم داشبورد سازگار باشد.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from apps.api.agentic import router as agentic_router
from apps.api.callback import router as callback_router
from apps.api.catalog import router as catalog_router
from apps.api.commerce import router as commerce_router
from apps.api.seller import router as seller_router
from apps.api.webhook import boxapi_webhook, boxapi_webhook_health
from apps.api.webhook import router as webhook_router

# لاگ عملیاتی: هم stderr و هم فایل logs/peyja.log تا تحت Passenger هم قابل‌مشاهده بماند.
_LOG_FMT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format=_LOG_FMT)
try:
    _log_dir = Path("logs")
    _log_dir.mkdir(parents=True, exist_ok=True)
    _log_file = _log_dir / "peyja.log"
    if not any(
        isinstance(h, RotatingFileHandler)
        and Path(getattr(h, "baseFilename", "")) == _log_file.resolve()
        for h in logging.getLogger().handlers
    ):
        _fh = RotatingFileHandler(_log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        _fh.setLevel(logging.INFO)
        _fh.setFormatter(logging.Formatter(_LOG_FMT))
        logging.getLogger().addHandler(_fh)
except OSError:
    pass
logging.getLogger("peyja").setLevel(logging.INFO)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """برای استقرارهای ASGI (uvicorn). تحت Passenger/a2wsgi اجرا نمی‌شود —
    آنجا مسیر وب‌هوک خودش schema را می‌سازد (_ensure_schema_once)."""
    from peyja.db import ensure_schema

    await ensure_schema()
    yield


app = FastAPI(
    title="Peyja — Supply-Side OS",
    version="0.2.0",
    description="Data Spine for Agentic Commerce · لوازم آرایشی بهداشتی",
    lifespan=_lifespan,
)
app.include_router(webhook_router, prefix="/webhooks")
app.include_router(webhook_router, prefix="/webhook")  # alias
app.include_router(callback_router)  # بازگشت پس از ورود رسمی اینستاگرام
app.include_router(catalog_router)  # کاتالوگ ایجنت‌فهم + ویترین + مانیفست UCP/MCP/XML
app.include_router(commerce_router)  # تسویه، رزرو، ماشین حالت سفارش، MCP JSON-RPC، اعتماد
app.include_router(seller_router)  # کنسول فروشنده، بریفینگ، بازیابی فروش، نردبان A0-A4 و صف دانش
app.include_router(
    agentic_router
)  # پروتکل دوجانبه A2A، غرفه‌سازی M5، بازارچه‌ی پیجا و Metering ایجنت‌ها

# مسیرهای سازگار با تنظیمات رایج داشبورد
app.add_api_route("/webhook", boxapi_webhook, methods=["POST"], include_in_schema=False)
app.add_api_route("/webhook/", boxapi_webhook_health, methods=["GET"], include_in_schema=False)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "peyja-spine"}


@app.get("/")
async def root(request: Request) -> Any:
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        from sqlalchemy import func, select

        from peyja.catalog_query import get_connected_pages_diagnostics
        from peyja.db import ensure_schema, get_session_factory
        from peyja.models import Page, Product, RawItem
        from peyja.ui.home import render_home_html

        await ensure_schema()
        factory = get_session_factory()
        async with factory() as session:
            pages_diag = await get_connected_pages_diagnostics(session)
            total_pages = int((await session.execute(select(func.count(Page.id)))).scalar_one())
            total_prods = int((await session.execute(select(func.count(Product.id)))).scalar_one())
            conf_prods = int(
                (
                    await session.execute(
                        select(func.count(Product.id)).where(Product.status == "confirmed")
                    )
                ).scalar_one()
            )
            dm_fwds = int(
                (
                    await session.execute(
                        select(func.count(RawItem.id)).where(RawItem.kind == "dm_forward")
                    )
                ).scalar_one()
            )
        return HTMLResponse(
            render_home_html(
                stats={
                    "pages": total_pages,
                    "products": total_prods,
                    "confirmed_products": conf_prods,
                    "dm_forwards": dm_fwds,
                },
                pages=pages_diag,
            )
        )
    return JSONResponse(
        {
            "service": "peyja",
            "docs": "/docs",
            "webhook": "/webhooks/boxapi",
            "catalog": "/catalog",
            "marketplace": "/marketplace",
            "dashboard": "/dashboard",
            "api_catalog": "/api/catalog",
            "ucp": "/.well-known/ucp",
            "mcp": "/mcp",
            "a2a": "/a2a",
            "agent_card": "/.well-known/agent.json",
            "llms_txt": "/llms.txt",
        }
    )
