"""CLI پیجا — «کاتالوگ بساز» در یک فرمان.

peyja catalog build <username>
peyja crawl <username> --max-media 60
peyja extract --page-id 1
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import typer

app = typer.Typer(help="Peyja — Supply-Side OS · Data Spine CLI", add_completion=False)


@app.command()
def crawl(username: str, max_media: int = typer.Option(60, help="حداکثر تعداد رسانه")) -> None:
    """کرال یک پیج عمومی + آرشیو خام."""
    asyncio.run(_crawl(username, max_media))


async def _crawl(username: str, max_media: int) -> None:
    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.crawler import BudgetExceeded, CrawlBudgetGuard, Crawler
    from peyja.provider.boxapi_data import BoxApiDataProvider

    await ensure_schema()
    factory = get_session_factory()
    provider = BoxApiDataProvider()
    async with factory() as session:
        crawler = Crawler(session, provider, CrawlBudgetGuard())
        try:
            stats = await crawler.crawl_page(username, max_media=max_media)
            typer.echo(json.dumps(stats, ensure_ascii=False, indent=2))
        except BudgetExceeded as e:
            typer.echo(f"⚠️ {e} — اجرا متوقف شد؛ از sync_cursor ادامه دهید.")
            sys.exit(2)
    await provider.aclose()


@app.command("crawl-ig-lite")
def crawl_ig_lite(
    accounts: list[str] = typer.Argument(
        None, help="نام پیج‌های اینستاگرامی فروشگاه‌ها (خالی = ۷ فروشگاه پیش‌فرض)"
    ),
    sessionid: str = typer.Option(
        "", "--sessionid", envvar="IG_SESSION_ID", help="کوکی sessionid مرورگر (امن‌ترین روش)"
    ),
    csrftoken: str = typer.Option(
        "", "--csrftoken", envvar="IG_CSRF_TOKEN", help="کوکی csrftoken (اختیاری)"
    ),
    username: str = typer.Option(
        "", "--username", help="نام کاربری اکانت تستی (اگر sessionid ندادید)"
    ),
    password: str = typer.Option("", "--password", help="رمز عبور اکانت تستی"),
    per_shop: int = typer.Option(8, "--per-shop", "-n", help="حداکثر پست از هر فروشگاه"),
    max_total: int = typer.Option(60, "--max-total", help="سقف کل پست‌ها"),
    out: Path = typer.Option(Path("out/ig-batch2-raw.json"), "--out", help="مسیر فایل JSON خام"),
    download_media: bool = typer.Option(True, "--media/--no-media", help="دانلود تصاویر محصولات"),
    build_holdout: bool = typer.Option(
        True, "--build-holdout/--no-build-holdout", help="ساخت برگه‌ی کور بچ ۲ (split=test)"
    ),
    print_browser_script: bool = typer.Option(
        False, "--print-browser-script", help="چاپ اسکریپت مرورگر (بدون نیاز به ورود در ترمینال)"
    ),
) -> None:
    """کرالر سبک اینستاگرام با اکانت تستی برای جمع‌آوری بچ ۲ (۱ درخواست به ازای هر پیج)."""
    if print_browser_script:
        script_path = Path("scripts/ig_lite_browser.js")
        if not script_path.exists():
            typer.echo("❌ scripts/ig_lite_browser.js پیدا نشد")
            raise typer.Exit(code=1)
        typer.echo(script_path.read_text(encoding="utf-8"))
        return

    asyncio.run(
        _crawl_ig_lite(
            accounts or [],
            sessionid=sessionid,
            csrftoken=csrftoken,
            username=username,
            password=password,
            per_shop=per_shop,
            max_total=max_total,
            out=out,
            download_media=download_media,
            build_holdout=build_holdout,
        )
    )


async def _crawl_ig_lite(
    accounts: list[str],
    *,
    sessionid: str,
    csrftoken: str,
    username: str,
    password: str,
    per_shop: int,
    max_total: int,
    out: Path,
    download_media: bool,
    build_holdout: bool,
) -> None:
    import getpass

    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.ig_lite import (
        DEFAULT_IG_SHOPS,
        IgLiteAuthError,
        IgLiteCrawler,
        dump_raw_json,
        ingest_ig_raw_items,
    )

    shops = list(accounts) if accounts else list(DEFAULT_IG_SHOPS)
    crawler = IgLiteCrawler(sessionid=sessionid, csrftoken=csrftoken)
    try:
        if not sessionid.strip():
            if not username.strip():
                typer.echo(
                    "❌ یا --sessionid بدهید یا --username (یا برای اجرای درون مرورگر از --print-browser-script استفاده کنید)."
                )
                raise typer.Exit(code=2)
            pw = password or getpass.getpass(f"رمز عبور اینستاگرام (@{username}): ")
            try:
                await crawler.login_web(username, pw)
            except IgLiteAuthError as e:
                typer.echo(f"❌ {e}")
                raise typer.Exit(code=1) from e

        crawl_res = await crawler.crawl_shops(shops, per_shop=per_shop, max_total=max_total)
        raw_items = crawl_res["items"]
        dump_raw_json(raw_items, out)
    finally:
        await crawler.aclose()

    if not raw_items:
        typer.echo(
            json.dumps(
                {k: v for k, v in crawl_res.items() if k != "items"},
                ensure_ascii=False,
                indent=2,
            )
        )
        raise typer.Exit(code=1)

    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        ingest_res = await ingest_ig_raw_items(
            session,
            raw_items,
            download_media=download_media,
            build_holdout=build_holdout,
        )
    summary = {
        "raw_json": str(out),
        "crawl": {k: v for k, v in crawl_res.items() if k != "items"},
        "ingest": ingest_res,
    }
    typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@app.command("ingest-ig-raw")
def ingest_ig_raw_cmd(
    source: Path = typer.Argument(
        ..., help="فایل JSON خروجی کرالر اینستاگرام (مثل ig-batch2-raw.json)"
    ),
    download_media: bool = typer.Option(True, "--media/--no-media", help="دانلود و آرشیو تصاویر"),
    build_holdout: bool = typer.Option(
        True, "--build-holdout/--no-build-holdout", help="ساخت برگه‌ی کور بچ ۲ (split=test)"
    ),
    target: int = typer.Option(30, "--target", "-n", help="تعداد نمونه برای بچ ۲"),
    max_per_seller: int = typer.Option(6, "--max-per-seller", help="سقف سهم هر فروشگاه"),
) -> None:
    """ورود فایل JSON اینستاگرام (از مرورگر یا اسکریپت سبک) به دیتابیس و ساخت برگه‌ی بچ ۲."""
    asyncio.run(
        _ingest_ig_raw(
            source,
            download_media=download_media,
            build_holdout=build_holdout,
            target=target,
            max_per_seller=max_per_seller,
        )
    )


async def _ingest_ig_raw(
    source: Path,
    *,
    download_media: bool,
    build_holdout: bool,
    target: int,
    max_per_seller: int,
) -> None:
    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.ig_lite import ingest_ig_raw_items

    raw_items = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        typer.echo("❌ فایل ورودی باید آرایه‌ی JSON باشد")
        raise typer.Exit(code=1)
    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        res = await ingest_ig_raw_items(
            session,
            raw_items,
            download_media=download_media,
            build_holdout=build_holdout,
            holdout_target=target,
            max_per_seller=max_per_seller,
        )
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


@app.command()
def extract(
    page_id: int,
    reprocess: bool = typer.Option(
        False, "--reprocess", help="بازاستخراج کالاهای غیرتأییدشده با نسخه‌ی جدید پایپ‌لاین"
    ),
    offline: bool = typer.Option(False, "--offline", help="اجرای استخراجِ قطعی بدون فراخوانی VLM"),
) -> None:
    """استخراج کاتالوگ از raw_items یک پیج."""
    asyncio.run(_extract(page_id, reprocess=reprocess, offline=offline))


async def _extract(page_id: int, *, reprocess: bool = False, offline: bool = False) -> None:
    from peyja.db import ensure_schema, get_session_factory
    from peyja.extract.pipeline import ExtractionPipeline
    from peyja.provider.llm import get_ai_provider

    await ensure_schema()
    factory = get_session_factory()
    ai = None if offline else get_ai_provider()
    try:
        async with factory() as session:
            pipeline = ExtractionPipeline(session, ai=ai)
            stats = await pipeline.run_for_page(page_id, reprocess=reprocess)
            await session.commit()
            typer.echo(json.dumps(stats, ensure_ascii=False, indent=2))
    finally:
        if ai is not None:
            await ai.aclose()


@app.command("sync-official")
def sync_official(
    account_id: str = typer.Option("", "--account-id", help="UUID اکانت رسمی — خالی = همه‌ی فعال‌ها"),
) -> None:
    """درخواست async فهرست پست‌های پیج رسمی متصل (نتیجه به وب‌هوک `action.list_posts` برمی‌گردد)."""
    asyncio.run(_sync_official(account_id))


async def _sync_official(account_id: str = "") -> None:
    from sqlalchemy import select

    from peyja.db import ensure_schema, get_session_factory
    from peyja.models import Page
    from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError

    await ensure_schema()
    provider = BoxApiOfficialProvider()
    try:
        targets: list[tuple[str, str, str | None]] = []
        if account_id:
            targets.append((account_id, account_id, None))
        else:
            accounts = await provider.get_accounts()
            for a in accounts:
                if a.get("is_active") and a.get("id"):
                    ig_uid = str(a.get("instagram_user_id") or a.get("user_id") or "") or None
                    targets.append((str(a["id"]), str(a.get("username") or a["id"]), ig_uid))
        if not targets:
            typer.echo("❌ هیچ اکانت فعالی در API رسمی پیدا نشد")
            raise typer.Exit(code=1)

        factory = get_session_factory()
        async with factory() as session:
            for aid, uname, ig_uid in targets:
                pg = (
                    await session.execute(select(Page).where(Page.account_id == aid))
                ).scalar_one_or_none()
                if pg is None and uname and uname != aid:
                    pg = (
                        await session.execute(select(Page).where(Page.username == uname))
                    ).scalar_one_or_none()
                if pg is None:
                    session.add(
                        Page(username=uname, ig_user_id=ig_uid, account_id=aid, source="official")
                    )
                else:
                    pg.account_id = aid
                    if ig_uid:
                        pg.ig_user_id = ig_uid
                    if uname and uname != aid and pg.username.startswith("official_"):
                        pg.username = uname
            await session.commit()

        from peyja.loop.dispatcher import sync_official_logs_and_conversations

        for aid, uname, _ in targets:
            res_posts = await provider.list_posts(aid)
            res_convs: dict[str, object] = {}
            try:
                res_convs = await provider.get_conversations(aid)
            except OfficialApiError as ce:
                res_convs = {"warning": str(ce)}
            async with factory() as s_sync:
                pg_row = (
                    await s_sync.execute(select(Page).where(Page.account_id == aid))
                ).scalar_one_or_none()
                logs_res = await sync_official_logs_and_conversations(
                    s_sync, page_id=(int(pg_row.id) if pg_row else None), account_id=aid
                )
                await s_sync.commit()
            typer.echo(
                f"📥 @{uname} ({aid}) → posts={json.dumps(res_posts, ensure_ascii=False)} | "
                f"conversations={json.dumps(res_convs, ensure_ascii=False)} | "
                f"logs={json.dumps(logs_res, ensure_ascii=False)}"
            )
    except OfficialApiError as e:
        typer.echo(f"❌ خطای API رسمی: {e}")
        raise typer.Exit(code=1) from e
    finally:
        await provider.aclose()


@app.command()
def build(
    username: str,
    out: Path = typer.Option(Path("out"), help="پوشه‌ی خروجی"),
    max_media: int = typer.Option(12, "--max-media", min=1, max=60, help="سقف پست‌های کرال‌شده"),
) -> None:
    """فرمان نمایشی: «کاتالوگ بساز» — crawl + extract + products.json + گزارش فروشنده."""
    asyncio.run(_build(username, out, max_media=max_media))


async def _build(username: str, out: Path, *, max_media: int = 12) -> None:
    import time

    from sqlalchemy import select

    from peyja.db import ensure_schema, get_session_factory
    from peyja.extract.pipeline import ExtractionPipeline
    from peyja.ingest.crawler import Crawler
    from peyja.models import Offer, Page, Product, Variant
    from peyja.provider.boxapi_data import BoxApiDataProvider
    from peyja.provider.llm import get_ai_provider

    await ensure_schema()
    t0 = time.perf_counter()
    factory = get_session_factory()
    provider = BoxApiDataProvider()
    ai = get_ai_provider()
    out.mkdir(parents=True, exist_ok=True)

    try:
        async with factory() as session:
            crawler = Crawler(session, provider)
            crawl_stats = await crawler.crawl_page(username, max_media=max_media)

            target_page = (
                await session.execute(select(Page).where(Page.username == username))
            ).scalar_one()
            pipeline = ExtractionPipeline(session, ai=ai)
            extract_stats = await pipeline.run_for_page(target_page.id)
            await session.commit()

            # خروجی products.json مخصوص همین صفحه
            products = (
                (await session.execute(select(Product).where(Product.page_id == target_page.id)))
                .scalars()
                .all()
            )
            catalog = []
            for p in products:
                variants = (
                    (await session.execute(select(Variant).where(Variant.product_id == p.id)))
                    .scalars()
                    .all()
                )
                var_out = []
                for v in variants:
                    offers = (
                        (await session.execute(select(Offer).where(Offer.variant_id == v.id)))
                        .scalars()
                        .all()
                    )
                    var_out.append(
                        {
                            "sku": v.sku,
                            "options": v.options,
                            "offers": [
                                {
                                    "price_toman": o.price_minor,
                                    "stock_state": o.stock_state,
                                    "stale": o.stale,
                                }
                                for o in offers
                            ],
                        }
                    )
                catalog.append(
                    {
                        "title_fa": p.title_fa,
                        "category": p.category,
                        "attributes": p.attributes,
                        "status": p.status,
                        "variants": var_out,
                    }
                )
    finally:
        await provider.aclose()
        await ai.aclose()

    elapsed = time.perf_counter() - t0
    (out / "products.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    report = _seller_report(username, crawl_stats, extract_stats, catalog, elapsed)
    (out / "seller-report.md").write_text(report, encoding="utf-8")
    typer.echo(
        f"✅ کاتالوگ ساخته شد: {out}/products.json و {out}/seller-report.md ({elapsed:.1f}s)"
    )


def _seller_report(username: str, crawl: dict, extract: dict, catalog: list, elapsed: float) -> str:
    confirmed = sum(1 for p in catalog if p["status"] == "confirmed")
    low = extract.get("human_review", extract.get("low_confidence", 0))
    lines = [
        f"# گزارش فروشنده — @{username}",
        "",
        f"**زمان ساخت:** {elapsed:.1f} ثانیه",
        f"**رسانه‌های دریافتی:** {crawl.get('fetched', 0)}",
        f"**محصولات استخراج‌شده:** {len(catalog)} (تأییدشده: {confirmed} | در انتظار تأیید: {low})",
        "",
        "## فهرست محصولات",
        "",
    ]
    for p in catalog:
        price = ""
        on_request = False
        for v in p["variants"]:
            for o in v["offers"]:
                if o["price_toman"]:
                    price = f"{o['price_toman']:,} تومان"
                if o.get("stock_state") == "on_request":
                    on_request = True
        label = price or ("قیمت در دایرکت" if on_request else "—")
        lines.append(f"- **{p['title_fa']}** ({p.get('category') or '—'}) — {label}")
    lines += ["", "> تولیدشده با Peyja — Data Spine v0.1"]
    return "\n".join(lines)


@app.command("extract-text")
def extract_text(
    input: Path = typer.Argument(..., help='فایل JSON کپشن‌ها: [{"id":..., "caption":...}]'),
    out: Path = typer.Option(Path("out/predictions.json"), help="خروجی پیش‌بینی‌ها"),
) -> None:
    """استخراج آفلاین از کپشن‌های متنی — «عدد سرنوشت» بدون نیاز به Data API."""
    import json

    from peyja.extract.pipeline import ExtractionPipeline

    samples = json.loads(input.read_text(encoding="utf-8"))
    preds = []
    for s in samples:
        cap = s.get("caption") or ""
        r = ExtractionPipeline.extract_signals_fa(cap)
        r["products"] = ExtractionPipeline.extract_multi_fa(cap)  # نکته‌ی ۱: همه‌ی محصولات
        r["is_multi_product"] = len(r["products"]) > 1 or ExtractionPipeline.is_multi_caption(cap)
        preds.append({"id": s["id"], **r})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(preds, ensure_ascii=False, indent=2), encoding="utf-8")
    typer.echo(f"✅ {len(preds)} نمونه پردازش شد → {out}")


@app.command()
def doctor(
    vlm: bool = typer.Option(
        False,
        "--vlm",
        help="فقط بررسی اتصال مغزِ هوشمند (Qwen محلی) — بدون نیاز به کلیدهای .env (مناسب لپ‌تاپ + WireGuard)",
    ),
    base_url: str = typer.Option("", "--base-url", help="جایگزینیِ آدرسِ Qwen برای آزمون"),
    model: str = typer.Option("", "--model", help="جایگزینیِ نامِ مدل برای آزمون"),
) -> None:
    """بررسی سلامت اتصال‌ها — مغز محلی، API رسمی، توکن دیتا، وب‌هوک، دیتابیس."""
    asyncio.run(_doctor(vlm_only=vlm, base_url=base_url, model=model))


async def _doctor(vlm_only: bool = False, base_url: str = "", model: str = "") -> None:
    from peyja.config import get_settings
    from peyja.db import get_engine
    from peyja.provider.boxapi_official import BoxApiOfficialProvider

    settings = get_settings()
    checks: list[tuple[str, bool, str]] = []

    # ── مغزِ هوشمند (Qwen محلی) — قلبِ AI سرور ─────────────────────────────
    target_url = base_url or settings.qwen_base_url
    target_model = model or settings.qwen_model
    try:
        from peyja.provider.llm import diagnose_llm_connectivity

        diag = await diagnose_llm_connectivity(
            base_url=target_url,
            model=target_model,
            api_key=settings.qwen_api_key,
            run_chat_test=False,
        )
        if diag.get("reachable"):
            found_models = diag.get("models") or []
            models_str = ", ".join(found_models[:5]) or "—"
            lat = f" ({diag.get('latency_ms')}ms)" if diag.get("latency_ms") is not None else ""
            checks.append(("مغزِ هوشمند (Qwen محلی)", True, f"{models_str} @ {target_url}{lat}"))
            if found_models and target_model not in found_models:
                checks.append(
                    (
                        "انطباق نام مدل",
                        False,
                        f"«{target_model}» در /models نیست! موجود: {models_str} (با --model پاس بدهید)",
                    )
                )
        else:
            msg = str(diag.get("diagnosis_fa") or diag.get("error") or "عدم دسترسی")[:140]
            checks.append(("مغزِ هوشمند (Qwen محلی)", False, msg))
    except Exception as e:
        checks.append(("مغزِ هوشمند (Qwen محلی)", False, str(e)[:120]))

    if vlm_only:
        width = max(len(c[0]) for c in checks)
        for name, ok, detail in checks:
            typer.echo(f"{'✅' if ok else '❌'} {name:<{width}}  {detail}")
        if not checks[0][1]:
            typer.echo(
                "\nراهنمای WireGuard:\n"
                "  ۱) مطمئن شوید تیک اتصال WireGuard در کامپیوترتان روشن است.\n"
                f"  ۲) آزمون سریع بدون پراکسی: curl --noproxy '*' -s {target_url.rstrip('/')}/models"
            )
            raise typer.Exit(code=1)
        return

    checks.append(
        (
            "BOXAPI_API_KEY تنظیم شده",
            bool(settings.boxapi_api_key),
            settings.boxapi_api_key[:8] + "..." if settings.boxapi_api_key else "خالی",
        )
    )
    checks.append(
        (
            "BOXAPI_WEBHOOK_SECRET تنظیم شده",
            bool(settings.boxapi_webhook_secret),
            (
                settings.boxapi_webhook_secret[:10] + "..."
                if settings.boxapi_webhook_secret
                else "خالی"
            ),
        )
    )

    provider = BoxApiOfficialProvider()
    try:
        accounts = await provider.get_accounts()
        if accounts:
            acc_strs = [
                f"@{a.get('username')} ({'فعال' if a.get('is_active') else 'غیرفعال⚠️'}, echo={'✓' if a.get('is_echo') else '✗'})"
                for a in accounts
            ]
            any_active = any(bool(a.get("is_active")) for a in accounts)
            checks.append(("API رسمی (service/accounts)", any_active, ", ".join(acc_strs)))
        else:
            checks.append(("API رسمی (service/accounts)", False, "هیچ اکانتی متصل نیست"))
    except Exception as e:
        checks.append(("API رسمی (service/accounts)", False, str(e)[:80]))
    finally:
        await provider.aclose()

    try:
        from sqlalchemy import text

        from peyja.db import ensure_schema

        await ensure_schema()  # دیتابیسِ خالی نباید هرگز «سبز» گزارش شود
        engine = get_engine()
        detail = settings.effective_database_url.split("://")[0]
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            if settings.effective_database_url.startswith("sqlite"):
                tables = (
                    await conn.execute(
                        text("SELECT count(*) FROM sqlite_master WHERE type='table'")
                    )
                ).scalar() or 0
                detail = f"{detail} · جداول آماده ({tables} جدول)"
        checks.append(("دیتابیس", True, detail))
    except Exception as e:
        checks.append(("دیتابیس", False, str(e)[:80]))

    import importlib.util as _imp_util

    missing_pkgs = [
        pkg_label
        for mod_name, pkg_label in (("PIL", "pillow"), ("a2wsgi", "a2wsgi"), ("httpx", "httpx"))
        if _imp_util.find_spec(mod_name) is None
    ]
    checks.append(
        (
            "وابستگی‌های پایتون (VLM/ASGI)",
            not missing_pkgs,
            (
                "کامل (pillow, a2wsgi, httpx نصب هستند)"
                if not missing_pkgs
                else f"نصب‌نشده در virtualenv: {', '.join(missing_pkgs)} ← اجرا کنید: pip install -q -e ."
            ),
        )
    )

    if settings.boxapi_data_token:
        from peyja.provider.boxapi_data import BoxApiDataProvider

        dp = BoxApiDataProvider()
        try:
            st = await dp.account_status()
            left = int(st.get("request_left") or 0)
            limit_val = st.get("request_limit") or "?"
            exp = st.get("plan_expiration") or "—"
            checks.append(
                (
                    "سهمیه‌ی Data API (/api/my)",
                    left > 0,
                    f"اکانت {st.get('username', '?')} · باقی‌مانده={left}/{limit_val} · انقضا={exp}",
                )
            )
        except Exception as e:
            err = f"{type(e).__name__}: {e}".strip(": ")
            checks.append(("سهمیه‌ی Data API (/api/my)", False, err[:90]))
        finally:
            await dp.aclose()
    else:
        checks.append(("سهمیه‌ی Data API (/api/my)", False, "توکن خالی است"))

    # ── لایه‌ی وب: آیا وب‌سرور درخواست را به اپ می‌رساند؟ ──
    # هشدار مهم: نام‌های مجازی (vhost) در cPanel معمولاً روی IP عمومی سرور تعریف می‌شوند؛
    # آزمون روی 127.0.0.1 ممکن است به vhost پیش‌فرض بخورد و «منفی کاذب» بدهد.
    # برای همین هم loopback و هم IP عمومی سرور را با هدر Host آزمایش می‌کنیم.
    import socket as _socket

    import httpx as _httpx

    web_host = (settings.app_url or settings.boxapi_domain or "").split("//")[-1].split("/")[0]
    try:
        with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            server_ip = s.getsockname()[0]
    except Exception:
        server_ip = ""

    targets = [("loopback", "127.0.0.1")]
    if server_ip:
        targets.append((f"IP سرور {server_ip}", server_ip))

    web_results: list[tuple[str, bool, str]] = []
    for label, addr in targets:
        try:
            async with _httpx.AsyncClient(verify=False, timeout=8) as c:
                r = await c.get(
                    f"http://{addr}/health",
                    headers={"Host": web_host} if web_host else None,
                )
            if r.status_code == 200 and "peyja" in r.text:
                web_results.append((label, True, "درخواست به اپ رسید ✓"))
            else:
                web_results.append(
                    (
                        label,
                        False,
                        f"HTTP {r.status_code} — وب‌سرور به اپ نمی‌رساند (Application URL / .htaccess / docroot)",
                    )
                )
        except Exception as e:
            web_results.append((label, False, f"عدم اتصال: {str(e)[:60]}"))

    server_ip_ok = any(lbl != "loopback" and ok for lbl, ok, _ in web_results)
    for label, ok, msg in web_results:
        if label == "loopback" and not ok and server_ip_ok:
            checks.append(
                (
                    f"وب محلی · {label}",
                    True,
                    "روی cPanel طبیعی است (vhost روی IP عمومی سرور بسته شده، نه 127.0.0.1)",
                )
            )
        else:
            checks.append((f"وب محلی · {label}", ok, msg))

    # ── DNS دامنه: آیا نام عمومی به IP همین سرور اشاره می‌کند؟ ──
    if web_host and server_ip:
        try:
            addrs = sorted({str(item[4][0]) for item in _socket.getaddrinfo(web_host, None)})
            ok = server_ip in addrs
            checks.append(
                (
                    f"DNS · {web_host}",
                    ok,
                    (
                        f"→ {', '.join(addrs)} ✓"
                        if ok
                        else f"→ {', '.join(addrs) or 'بدون رکورد'} — باید {server_ip} باشد (Zone Editor → A record)"
                    ),
                )
            )
        except OSError:
            checks.append(
                (
                    f"DNS · {web_host}",
                    False,
                    f"NXDOMAIN — در Zone Editor رکورد A برای {web_host} ← {server_ip} ثبت کنید",
                )
            )

    # ── انحراف ساعت سرور: برای تأیید HMAC وب‌هوک (پنجره‌ی زمانی) حیاتی است ──
    import time as _time
    from email.utils import parsedate_to_datetime as _pdate

    try:
        remote_ts: float | None = None
        for url in (
            "https://boxapi.ir",
            "https://www.google.com",
            "http://www.google.com",
        ):
            try:
                async with _httpx.AsyncClient(timeout=12, follow_redirects=True) as c:
                    r = await c.get(url)
                date_hdr = r.headers.get("Date", "")
                if date_hdr:
                    remote_ts = _pdate(date_hdr).timestamp()
                    break
            except Exception:
                continue
        if remote_ts is None:
            checks.append(("ساعت سرور", False, "عدم امکان سنجش (هیچ سرور زمانی پاسخ نداد)"))
        else:
            skew = _time.time() - remote_ts
            if abs(skew) <= 300:
                checks.append(("ساعت سرور", True, f"انحراف {skew:.0f} ثانیه — در محدوده‌ی امن"))
            else:
                checks.append(
                    (
                        "ساعت سرور",
                        False,
                        f"انحراف {skew / 86400:+.1f} روز! در .env مقدار WEBHOOK_TOLERANCE_SECONDS "
                        f"را ≥ {int(abs(skew)) + 300} بگذارید (راهنما: docs/DEPLOY-cpanel.md)",
                    )
                )
    except Exception as e:
        checks.append(("ساعت سرور", False, f"عدم امکان سنجش: {str(e) or type(e).__name__}"))

    checks.append(
        (
            "تنظیمات پاسخ خودکار",
            bool(settings.catalog_auto_reply or settings.auto_reply_text),
            f"catalog_auto_reply={settings.catalog_auto_reply} · AUTO_REPLY_TEXT={'set' if settings.auto_reply_text else 'خالی'}",
        )
    )

    width = max(len(c[0]) for c in checks)
    for name, ok, detail in checks:
        mark = "✅" if ok else "❌"
        typer.echo(f"{mark} {name:<{width}}  {detail}")
    # روی هاست اشتراکی cPanel آی‌پی داخلی Qwen (WireGuard) در دسترس نیست و پایپ‌لاین به regex سقوط نرم می‌کند؛
    # بنابراین سلامتِ عملیاتیِ سرویس با کلیدها، API رسمی و دیتابیس سنجیده می‌شود.
    required = {
        "BOXAPI_API_KEY تنظیم شده",
        "BOXAPI_WEBHOOK_SECRET تنظیم شده",
        "API رسمی (service/accounts)",
        "دیتابیس",
    }
    if not all(ok for name, ok, _ in checks if name in required):
        raise typer.Exit(code=1)


@app.command("selftest-webhook")
def selftest_webhook(
    url: str = typer.Option(
        "http://127.0.0.1/webhooks/boxapi",
        "--url",
        help="آدرس وب‌هوک — برای آزمون عمومی بدون DNS: http://<IP>/webhooks/boxapi",
    ),
    host: str = typer.Option(
        "", "--host", help="هدر Host برای آزمون با IP (مثلاً kaveh185.n-cpanel.xyz)"
    ),
    sender: str = typer.Option("selftest-user", "--sender", help="شناسه‌ی فرستنده‌ی شبیه‌سازی‌شده"),
) -> None:
    """آزمون سرتاسری حلقه‌ی وب‌هوک: امضای HMAC + POST واقعی + گزارش ثبت در دیتابیس."""
    asyncio.run(_selftest_webhook(url, host, sender))


async def _selftest_webhook(url: str, host: str, sender: str) -> None:
    import time as _t

    import httpx
    from sqlalchemy import select

    from peyja.config import get_settings
    from peyja.db import get_session_factory
    from peyja.ingest.webhook import sign_payload
    from peyja.models import Message, WebhookEvent

    settings = get_settings()
    if not settings.boxapi_webhook_secret:
        typer.echo("❌ WEBHOOK_SECRET در .env تنظیم نشده")
        raise typer.Exit(code=1)

    now_ms = int(_t.time() * 1000)
    event_id = f"selftest-{now_ms}"
    # شکل واقعی طبق داک رسمی BoxAPI: پیام‌ها داخل آرایه‌ی data.messaging[]؛
    # امضا با پیشوند sha256= — نسخه‌ی قبلی شکل تختِ دست‌ساز می‌فرستاد که فقط
    # خودش را تأیید می‌کرد (به همین دلیل باگ انولوپ در selftest گم شد)
    body = {
        "event_id": event_id,
        "event_type": "messaging",
        "account_id": "selftest-account",
        "data": {
            "time": now_ms,
            "id": "17841429538161969",
            "messaging": [
                {
                    "sender": {"id": sender},
                    "recipient": {"id": "17841429538161969"},
                    "timestamp": now_ms,
                    "message": {"mid": event_id, "text": "پیام آزمایشی حلقه‌ی پیجا"},
                }
            ],
        },
    }
    raw = json.dumps(body, ensure_ascii=False).encode()
    ts, sig = sign_payload(settings.boxapi_webhook_secret, raw)

    headers = {
        "Content-Type": "application/json",
        "X-BoxApi-Signature": f"sha256={sig}",
        "X-BoxApi-Timestamp": ts,
        "X-BoxApi-Event-Id": event_id,
    }
    if host:
        headers["Host"] = host

    typer.echo(f"→ POST {url}" + (f" (Host: {host})" if host else ""))
    try:
        async with httpx.AsyncClient(timeout=15, verify=False) as c:
            r = await c.post(url, content=raw, headers=headers)
        typer.echo(f"پاسخ وب‌هوک: HTTP {r.status_code}  {r.text[:200]}")
    except Exception as e:
        typer.echo(f"❌ عدم اتصال: {str(e) or type(e).__name__}")
        raise typer.Exit(code=1) from e

    if r.status_code != 200:
        raise typer.Exit(code=1)

    factory = get_session_factory()
    async with factory() as session:
        ev = (
            await session.execute(select(WebhookEvent).where(WebhookEvent.event_id == event_id))
        ).scalar_one_or_none()
        msg = (
            await session.execute(select(Message).where(Message.mid == event_id))
        ).scalar_one_or_none()

    if ev:
        typer.echo(f"✅ رویداد در دیتابیس ثبت شد: {ev.event_type} @ {ev.received_at}")
    else:
        typer.echo("⚠️ رویداد در دیتابیس پیدا نشد (پاسخ از مسیر دیگری آمده؟)")
    if msg:
        typer.echo(f"✅ پیام ورودی ثبت و پنجره‌ی ۲۴ ساعته باز شد: «{msg.text}»")
    else:
        typer.echo("⚠️ پیام ورودی ثبت نشد")


@app.command()
def events(limit: int = typer.Option(5, "--limit", "-n", help="تعداد ردیف‌ها")) -> None:
    """آخرین رویدادهای وب‌هوک و پیام‌ها از دیتابیس — حقیقت مطلقِ «چه چیزی رسید»."""
    asyncio.run(_events(limit))


async def _events(limit: int) -> None:
    from sqlalchemy import select

    from peyja.db import ensure_schema, get_session_factory
    from peyja.models import ActionLog, Conversation, Message, WebhookEvent

    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        evs = (
            (
                await session.execute(
                    select(WebhookEvent).order_by(WebhookEvent.received_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
        acts = (
            (
                await session.execute(
                    select(ActionLog).order_by(ActionLog.created_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
        convs = (
            (
                await session.execute(
                    select(Conversation).order_by(Conversation.id.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
        msgs = (
            (
                await session.execute(
                    select(Message).order_by(Message.sent_at.desc()).limit(limit * 2)
                )
            )
            .scalars()
            .all()
        )

    typer.echo(f"— آخرین {len(evs)} رویداد وب‌هوک —")
    for e in evs:
        typer.echo(
            f"  {e.received_at}  {e.event_type:<12} id={e.event_id}  "
            f"account={e.account_id or '-'}  processed={'✓' if e.processed_at else '✗'}"
        )
    if not evs:
        typer.echo("  (هیچ رویدادی ثبت نشده — یعنی وب‌هوکی نرسیده)")
    typer.echo(f"— آخرین {len(acts)} اکشن خروجی (action_logs) —")
    for a in acts:
        err = f"  err={a.error[:90]}" if a.error else ""
        typer.echo(
            f"  {a.created_at}  [{a.status:<7}] {a.channel:<13} rule={a.rule_id}  "
            f"user={a.target_user_id or '-'}  media={a.target_media_id or '-'}{err}"
        )
    if not acts:
        typer.echo("  (هنوز اکشن خروجی یا skip ثبت نشده)")
    typer.echo(f"— آخرین {len(convs)} مکالمه —")
    for c in convs:
        typer.echo(
            f"  user={c.ig_user_id}  account={c.account_id}  state={c.state}  window={c.window_expires_at}"
        )
    typer.echo(f"— آخرین {len(msgs)} پیام —")
    for m in msgs:
        typer.echo(f"  [{m.direction}] {m.sent_at}  mid={m.mid}  «{(m.text or '')[:60]}»")


@app.command()
def actions(limit: int = typer.Option(15, "--limit", "-n", help="تعداد ردیف‌ها")) -> None:
    """نمایش تاریخچه‌ی اکشن‌های خروجی (`action_logs`: sent / failed / skipped)."""
    asyncio.run(_actions(limit))


async def _actions(limit: int) -> None:
    from sqlalchemy import select

    from peyja.db import ensure_schema, get_session_factory
    from peyja.models import ActionLog

    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(ActionLog).order_by(ActionLog.created_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
    if not rows:
        typer.echo("هنوز هیچ اکشنی در جدول action_logs ثبت نشده است.")
        return
    for r in rows:
        typer.echo(
            f"#{r.id} [{r.status}] {r.channel} rule={r.rule_id} user={r.target_user_id or '-'} "
            f"media={r.target_media_id or '-'} @ {r.created_at} | msg={(r.message_preview or '')[:50]!r}"
            + (f" | err={r.error}" if r.error else "")
        )


@app.command("send-message")
def send_message_cmd(
    to: str = typer.Option(..., "--to", help="شناسه‌ی اینستاگرامی گیرنده (ig user id)"),
    text: str = typer.Option(..., "--text", help="متن پیام"),
    account_id: str = typer.Option("", "--account-id", help="UUID پیج — خالی = اولین اکانت"),
) -> None:
    """ارسال مستقیم تستی — مسیر «فرستادن» را بدون وب‌هوک محک می‌زند (ابزار دیباگ)."""
    asyncio.run(_send_message_cmd(to, text, account_id))


async def _send_message_cmd(to: str, text: str, account_id: str) -> None:
    from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError

    provider = BoxApiOfficialProvider()
    try:
        if not account_id:
            accounts = await provider.get_accounts()
            if not accounts:
                typer.echo("❌ هیچ اکانتی به این کلید API وصل نیست")
                raise typer.Exit(code=1)
            first = accounts[0]
            account_id = str(first.get("id") or first.get("account_id") or "")
            typer.echo(f"→ account_id (خودکار): {account_id}  ({first.get('username', '?')})")
        typer.echo(f"→ POST send_message  to={to}  «{text}»")
        result = await provider.send_message(account_id, to, text)
        typer.echo(f"✅ پذیرفته و در صف رفت: {json.dumps(result, ensure_ascii=False)}")
    except OfficialApiError as e:
        typer.echo(f"❌ BoxAPI رد کرد: {e}")
        raise typer.Exit(code=1) from e
    finally:
        await provider.aclose()


@app.command("gold-sheet")
def gold_sheet(
    gold: Path = typer.Option(
        Path("evals/gold-100/samples.json"), "--gold", help="فایل نمونه‌های طلایی"
    ),
    out: Path = typer.Option(
        Path("evals/gold-100/verification-sheet.md"),
        "--out",
        help="برگه‌ی تأیید انسانی",
    ),
) -> None:
    """اعتبارسنجی مجموعه‌ی طلایی + ساخت برگه‌ی تأیید انسانی («یک نفر چک کند»)."""
    from peyja.evals import render_verification_html, render_verification_sheet, validate_gold

    samples = json.loads(gold.read_text(encoding="utf-8"))
    issues = validate_gold(samples)
    if issues:
        typer.echo(f"❌ {len(issues)} مشکل در مجموعه‌ی طلایی:")
        for i in issues:
            typer.echo(f"  - {i}")
        raise typer.Exit(code=1)
    out.write_text(render_verification_sheet(samples), encoding="utf-8")
    html_out = out.with_suffix(".html")
    html_out.write_text(render_verification_html(samples), encoding="utf-8")
    typer.echo(f"✅ {len(samples)} نمونه معتبر — برگه‌ی متنی: {out}")
    typer.echo(f"   برگه‌ی تعاملی (تیک‌خور): {html_out} — در مرورگر باز کنید")


@app.command("crawl-holdout")
def crawl_holdout(
    gold: Path = typer.Option(Path("evals/gold-100/samples.json"), "--gold"),
    out: Path = typer.Option(Path("evals/gold-100/batch2-candidates.json"), "--out"),
    sheet: Path = typer.Option(Path("evals/gold-100/batch2-verification-sheet.html"), "--sheet"),
    hashtags: str = typer.Option("قیمت,موجودی,تخفیف,لوازم_آرایشی", "--hashtags"),
    target: int = typer.Option(25, "--target", "-n", help="تعداد هدف برای بچ ۲ (holdout)"),
    max_per_seller: int = typer.Option(7, "--max-per-seller", help="سقف سهم هر فروشنده (≤۳۰٪)"),
) -> None:
    """جمع‌آوریِ کورِ بچ ۲ (`split=test` holdout — قانون ۵) از Data API با کنترل سهمیه."""
    asyncio.run(
        _crawl_holdout(
            gold=gold,
            out=out,
            sheet=sheet,
            hashtags=tuple(t.strip() for t in hashtags.split(",") if t.strip()),
            target=target,
            max_per_seller=max_per_seller,
        )
    )


@app.command("import-holdout")
def import_holdout(
    source: Path = typer.Argument(..., help="فایل JSON پست‌های خامِ فروشندگان جدید"),
    gold: Path = typer.Option(Path("evals/gold-100/samples.json"), "--gold"),
    out: Path = typer.Option(Path("evals/gold-100/batch2-candidates.json"), "--out"),
    sheet: Path = typer.Option(Path("evals/gold-100/batch2-verification-sheet.html"), "--sheet"),
    target: int = typer.Option(25, "--target", "-n", help="تعداد هدف برای بچ ۲ (holdout)"),
    max_per_seller: int = typer.Option(7, "--max-per-seller", help="سقف سهم هر فروشنده (≤۳۰٪)"),
) -> None:
    """ساخت برگه‌ی کور بچ ۲ (`split=test`) از JSON دستی/مرورگری بدون نیاز به Data API."""
    from peyja.ingest.holdout import build_holdout_from_raw

    raw_items = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        typer.echo("❌ فایل ورودی باید آرایه‌ی JSON باشد")
        raise typer.Exit(code=1)
    res = build_holdout_from_raw(
        raw_items,
        gold_path=gold,
        out_candidates_path=out,
        out_sheet_path=sheet,
        target=target,
        max_per_seller=max_per_seller,
    )
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


async def _crawl_holdout(
    *,
    gold: Path,
    out: Path,
    sheet: Path,
    hashtags: tuple[str, ...],
    target: int,
    max_per_seller: int,
) -> None:
    from peyja.ingest.holdout import discover_holdout_batch2
    from peyja.provider.boxapi_data import BoxApiDataProvider

    dp = BoxApiDataProvider()
    try:
        res = await discover_holdout_batch2(
            dp,
            gold_path=gold,
            out_candidates_path=out,
            out_sheet_path=sheet,
            hashtags=hashtags,
            target=target,
            max_per_seller=max_per_seller,
        )
    finally:
        await dp.aclose()
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))
    if not res.get("ok"):
        raise typer.Exit(code=1)


@app.command("catalog-export")
def catalog_export(
    out: Path = typer.Option(Path("out"), "--out", help="پوشه‌ی خروجی کاتالوگ و ویترین"),
    confirmed_only: bool = typer.Option(False, "--confirmed-only", help="فقط اقلام تأییدشده"),
) -> None:
    """خروجی کاتالوگ ایجنت‌فهم (JSON + ویترین HTML) از دیتابیس فعلی بدون مصرف Data API."""
    asyncio.run(_catalog_export(out=out, confirmed_only=confirmed_only))


async def _catalog_export(*, out: Path, confirmed_only: bool) -> None:
    from peyja.catalog_query import query_catalog, render_storefront_html
    from peyja.db import ensure_schema, get_session_factory

    await ensure_schema()
    factory = get_session_factory()
    async with factory() as session:
        items = await query_catalog(session, confirmed_only=confirmed_only, limit=500)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "catalog-export.json"
    html_path = out / "storefront.html"
    json_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path.write_text(render_storefront_html(items), encoding="utf-8")
    typer.echo(f"✅ {len(items)} محصول صادر شد → {json_path} و {html_path}")


@app.command("vlm-gold")
def vlm_gold(
    gold: Path = typer.Option(Path("evals/gold-100/samples.json"), "--gold"),
    out: Path = typer.Option(Path("out/vlm-predictions.json"), "--out"),
    base_url: str = typer.Option("", "--base-url", help="جایگزینیِ base_url مغز"),
    model: str = typer.Option("", "--model", help="جایگزینیِ نامِ مدل"),
    limit: int = typer.Option(0, "--limit", help="فقط N نمونه‌ی اول (۰ = همه)"),
    fresh: bool = typer.Option(False, "--fresh", help="نادیده‌گرفتنِ کشِ قبلی"),
    concurrency: int = typer.Option(1, "--concurrency", "-j", help="تعداد درخواستِ هم‌زمان"),
    no_think: bool = typer.Option(
        False,
        "--no-think",
        help="خاموش‌کردنِ <think> در سرورهای vLLM/SGLang (پاسخِ سریع‌تر)",
    ),
    max_tokens: int = typer.Option(8192, "--max-tokens", help="سقف توکنِ هر پاسخ"),
    timeout: float = typer.Option(120.0, "--timeout", help="حداکثر زمانِ انتظار (ثانیه)"),
) -> None:
    """بنچ‌مارکِ مغزِ هوشمند (Qwen محلی) روی gold + مقایسه با موتورِ آفلاین (قانون ۵)."""
    asyncio.run(
        _vlm_gold(
            gold=gold,
            out=out,
            base_url=base_url,
            model=model,
            limit=limit,
            fresh=fresh,
            concurrency=concurrency,
            no_think=no_think,
            max_tokens=max_tokens,
            timeout=timeout,
        )
    )


async def _vlm_gold(
    gold: Path,
    out: Path,
    base_url: str,
    model: str,
    limit: int,
    fresh: bool,
    concurrency: int,
    no_think: bool,
    max_tokens: int,
    timeout: float,
) -> None:
    from peyja.provider.llm import QwenLocalProvider
    from peyja.vlm_bench import run_vlm_benchmark

    samples = json.loads(gold.read_text(encoding="utf-8"))
    provider = QwenLocalProvider(
        base_url=base_url or None,
        model=model or None,
        max_tokens=max_tokens,
        timeout=timeout,
        enable_thinking=False if no_think else None,
    )

    def _progress(done: int, total: int, sid: str, entry: dict) -> None:
        lat = entry.get("latency_ms")
        lat_s = f" ({lat:.0f}ms)" if isinstance(lat, (int, float)) else ""
        if entry.get("failed"):
            mark = f"❌ {str(entry.get('error') or '')[:60]}"
        elif entry.get("abstained"):
            mark = "⏭ امتناعِ آگاهانه"
        else:
            mark = f"✅ {entry.get('category') or '—'}"
        typer.echo(f"[{done}/{total}] {sid} {mark}{lat_s}")

    try:
        health = await provider.health()
        if not health.get("ok"):
            from peyja.provider.llm import _is_private_or_local_url

            typer.echo(f"❌ مغزِ هوشمند در دسترس نیست: {health.get('error')}")
            if _is_private_or_local_url(provider._base_url):
                typer.echo(
                    "راهنمای اتصال (WireGuard):\n"
                    "  ۱) تیک اتصال WireGuard باید در کامپیوتر شما روشن باشد.\n"
                    f"  ۲) آزمون اتصال: curl --noproxy '*' -s {provider._base_url}/models\n"
                    "  ۳) با --base-url / --model می‌توانید آدرس یا نام مدل را عوض کنید."
                )
            else:
                typer.echo(
                    "راهنمای اتصال (سرور HTTPS مدل):\n"
                    f"  ۱) سلامت تونل/پروکسی بالادستی را بررسی کنید: curl -i --max-time 15 {provider._base_url}/models\n"
                    "  ۲) اجرای پروب دقیق از همین سرور: bash scripts/peyja.sh vlm-probe --chat-test --vision-test --no-think\n"
                    "  ۳) در صورت خاموشی موقت پروکسی عمومی، می‌توانید از کامپیوتر متصل به WireGuard با --base-url مستقیم بنچ‌مارک بگیرید."
                )
            raise typer.Exit(code=1)

        models_found = health.get("models") or []
        typer.echo(
            f"🧠 متصل به {provider._base_url} · مدل هدف: `{provider._model}` · "
            f"مدل‌های سرور: {', '.join(models_found) or '—'}"
        )
        if models_found and provider._model not in models_found:
            typer.echo(
                f"⚠️ هشدار: «{provider._model}» در /models نیست! اگر خطای 400/404 گرفتید، "
                f"با `--model {models_found[0]}` اجرا کنید."
            )

        report = await run_vlm_benchmark(
            samples,
            out,
            provider,
            fresh=fresh,
            limit=limit,
            concurrency=concurrency,
            on_progress=_progress,
        )
    finally:
        await provider.aclose()

    if not report.get("ok"):
        typer.echo(f"❌ {report.get('error')}")
        raise typer.Exit(code=1)

    typer.echo()
    typer.echo(
        json.dumps(
            {k: v for k, v in report.items() if k not in ("comparison",)},
            ensure_ascii=False,
            indent=2,
        )
    )
    comps = report.get("comparison") or {}
    comp = comps.get("offline")
    hyb = comps.get("hybrid")
    if comp:
        typer.echo()
        typer.echo("— مقایسه: موتورِ آفلاین (regex) vs مغزِ VLM vs پایپ‌لاین ترکیبی —")
        for key in (
            "price_within_2pct",
            "category_accuracy",
            "attribute_accuracy",
            "product_recall",
            "product_precision",
            "name_accuracy",
            "brand_accuracy",
        ):
            ov = comp.get(key)
            vv = (report.get("vlm_score") or {}).get(key)
            hv = (hyb or {}).get(key)
            f = lambda x: "—" if x is None else f"{x:.0%}"  # noqa: E731
            typer.echo(f"  {key}: آفلاین={f(ov)} · VLM={f(vv)} · ترکیبی={f(hv)}")
    h2h = report.get("head_to_head") or {}
    mm = report.get("multimodal") or {}
    if mm.get("samples_expecting_images"):
        typer.echo(
            f"\n🖼 تصاویر چندوجهی: {mm.get('samples_with_images_attached', 0)}/{mm.get('samples_expecting_images')} "
            f"نمونه ({mm.get('images_attached', 0)}/{mm.get('images_referenced', 0)} فایل پیوست شد)"
        )
    if mm.get("warning"):
        typer.echo(f"⚠️ {mm['warning']}")
    typer.echo(
        f"\n⚔️ رو‌در‌رو: بردِ VLM={h2h.get('vlm_wins', 0)} · "
        f"بردِ آفلاین={h2h.get('offline_wins', 0)} · "
        f"خطای مشترک={h2h.get('both_wrong', 0)} · "
        f"افت هیبرید={h2h.get('hybrid_regressions', 0)}"
    )
    typer.echo(f"📄 گزارشِ کامل: {report.get('report_path', 'out/vlm-report.md')}")
    typer.echo(f"💾 پیش‌بینی‌ها: {out}")


@app.command("gold-score")
def gold_score(
    gold: Path = typer.Option(Path("evals/gold-100/samples.json"), "--gold"),
    pred: Path = typer.Option(Path("out/predictions.json"), "--pred"),
) -> None:
    """«عدد سرنوشت» — نمره‌ی extraction روی gold-100 + حکم گیت‌ها."""
    from peyja.evals import score

    gold_data = json.loads(gold.read_text(encoding="utf-8"))
    preds = {p["id"]: p for p in json.loads(pred.read_text(encoding="utf-8"))}
    result = score(gold_data, preds)
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    typer.echo()
    typer.echo(
        f"گیت قیمت (≥۸۵٪): {'✅ PASS' if result['gate_price_pass'] else '❌ FAIL'} "
        f"({result['price_within_2pct']:.0%})"
    )
    typer.echo(
        f"گیت دسته (≥۷۵٪): {'✅ PASS' if result['gate_category_pass'] else '❌ FAIL'} "
        f"({result['category_accuracy']:.0%})"
    )
    typer.echo(
        f"گیت ویژگی (≥۷۵٪): {'✅ PASS' if result['gate_attribute_pass'] else '❌ FAIL'} "
        f"({result['attribute_accuracy']:.0%} از {result['attribute_labeled']} نمونه‌ی برچسب‌دار)"
    )
    # ── گزارش‌های «منتقدِ بی‌رحم» (قانون ۵) ─────────────────────────────
    from peyja.evals import calibration_report, consistency_report, lexicon_audit

    rep = consistency_report(gold_data)
    typer.echo()
    typer.echo("— سپرِ خطای انسانی (سازگاریِ برچسب‌ها) —")
    conflicts = rep["term_conflicts"] + rep["family_conflicts"]
    if conflicts:
        for x in conflicts:
            typer.echo(f"❌ {x}")
    else:
        typer.echo("✅ تضادِ برچسبی نیست")
    for w in rep["null_with_term"]:
        typer.echo(f"⚠️ {w}")
    cal = calibration_report(gold_data, preds)
    typer.echo(f"— کالیبراسیونِ اعتماد: {json.dumps(cal, ensure_ascii=False)}")
    audit = lexicon_audit(gold_data)
    typer.echo(
        f"— واژگانِ دسته: کلیدِ مرده={audit['dead_keys']} · مشکوکِ تک‌نمونه‌ای={audit['single_sample_keys']}"
    )
    if result.get("test_only"):
        t = result["test_only"]
        typer.echo(
            f"— قانون ۵ | holdout («عددِ رسمی»): قیمت {t['price_within_2pct']:.0%} · "
            f"دسته {t['category_accuracy']:.0%} · ویژگی {t['attribute_accuracy']:.0%}"
        )


@app.command("discover-lexicon")
def discover_lexicon_cmd(
    raw_file: Path = typer.Argument(..., exists=True, readable=True),
    min_support: int = typer.Option(2, "--min-support"),
    save_db: bool = typer.Option(False, "--save-db"),
) -> None:
    """کشف خودکار برندهای جدید خارج از واژگان (OOV) از پست‌های خام اینستاگرام."""
    from peyja.learn.engine import discover_lexicon_candidates

    rows = json.loads(raw_file.read_text(encoding="utf-8"))
    if isinstance(rows, dict) and "items" in rows:
        rows = rows["items"]
    cands = discover_lexicon_candidates(rows, min_support=min_support)
    payload = [
        {
            "kind": c.kind,
            "term": c.term,
            "normalized": c.normalized,
            "support_count": c.support_count,
            "seller_count": c.seller_count,
            "contexts": c.contexts,
        }
        for c in cands
    ]
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    if save_db and cands:

        async def _save() -> None:
            from sqlalchemy import select

            from peyja.db import ensure_schema, get_session_factory
            from peyja.models import LexiconCandidate

            await ensure_schema()
            factory = get_session_factory()
            async with factory() as s:
                for c in cands:
                    existing = (
                        await s.execute(
                            select(LexiconCandidate).where(
                                LexiconCandidate.normalized == c.normalized
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is None:
                        s.add(
                            LexiconCandidate(
                                kind=c.kind,
                                term=c.term,
                                normalized=c.normalized,
                                support_count=c.support_count,
                                seller_count=c.seller_count,
                                contexts=c.contexts,
                            )
                        )
                    else:
                        existing.support_count = max(existing.support_count, c.support_count)
                        existing.seller_count = max(existing.seller_count, c.seller_count)
                await s.commit()

        asyncio.run(_save())


@app.command("active-queue")
def active_queue_cmd(
    raw_file: Path = typer.Argument(..., exists=True, readable=True),
    limit: int = typer.Option(10, "--limit"),
    html_out: Path | None = typer.Option(None, "--html", help="خروجی برگه‌ی بازبینی HTML"),
) -> None:
    """انتخاب فعالِ فقط موارد مبهم/دارای برند جدید به‌جای برچسب‌زنی دستی کل کرال."""
    from peyja.learn.engine import render_active_learning_html, select_active_learning_queue

    rows = json.loads(raw_file.read_text(encoding="utf-8"))
    if isinstance(rows, dict) and "items" in rows:
        rows = rows["items"]
    queue = select_active_learning_queue(rows, max_items=limit)
    if html_out is not None:
        html_out.parent.mkdir(parents=True, exist_ok=True)
        html_out.write_text(render_active_learning_html(queue), encoding="utf-8")
        typer.echo(f"صف بازبینی فعال در {html_out} ذخیره شد ({len(queue)} مورد).")
    payload = [
        {
            "id": q.id,
            "uncertainty_score": q.uncertainty_score,
            "reasons": q.reasons,
            "seller": q.seller,
            "offline_pred": q.offline_pred,
        }
        for q in queue
    ]
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command("verify-candidate")
def verify_candidate_cmd(
    term: str = typer.Argument(..., help="نام برند/واژه‌ی OOV پیشنهادی برای گیت قانون ۵"),
    gold: Path = typer.Option(Path("evals/gold-100/samples.json"), "--gold"),
    adversarial: Path = typer.Option(Path("evals/gold-100/adversarial.json"), "--adv"),
) -> None:
    """آزمایش رگرسیون پیش از ارتقای کاندید OOV (قانون ۵ — بدون لمس split=test)."""
    from peyja.learn.engine import verify_candidate_promotion

    dev_rows = json.loads(gold.read_text(encoding="utf-8"))
    adv_rows = json.loads(adversarial.read_text(encoding="utf-8")) if adversarial.exists() else []
    rep = verify_candidate_promotion(term, dev_rows, adv_rows)
    typer.echo(
        json.dumps(
            {
                "term": rep.term,
                "safe_to_promote": rep.safe_to_promote,
                "dev_hits": rep.dev_hits,
                "adv_hits": rep.adv_hits,
                "brand_collisions": rep.brand_collisions,
                "issues": rep.issues,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not rep.safe_to_promote:
        raise typer.Exit(code=1)


@app.command("price-alerts")
def price_alerts_cmd(limit: int = typer.Option(25, "--limit")) -> None:
    """نمایش هشدارهای تغییر و افت قیمت ثبت‌شده در تاریخچه‌ی کپشن‌ها."""
    from peyja.catalog_query import collect_catalog_price_alerts
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> list[dict[str, object]]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await collect_catalog_price_alerts(s, limit=limit)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("readiness")
def readiness_cmd(page_id: int = typer.Option(1, "--page-id")) -> None:
    """محاسبه‌ی امتیاز آمادگی ایجنتی (Agent-Readiness Score ۱۰۰ امتیازی) + توصیه‌های ارتقا."""
    from peyja.commerce.trust import compute_agent_readiness
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await compute_agent_readiness(s, page_id)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("briefing")
def briefing_cmd(page_id: int = typer.Option(1, "--page-id")) -> None:
    """گزارش صبحگاهی مدیرفروشگاه: حداکثر ۳ تصمیم + ۱ سؤال + متریک AICO و بازیابی فروش."""
    from peyja.analytics.intelligence import build_owner_briefing
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            out = await build_owner_briefing(s, page_id)
            await s.commit()
            return out

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("orders")
def orders_cmd(
    page_id: int | None = typer.Option(None, "--page-id"),
    limit: int = typer.Option(25, "--limit"),
) -> None:
    """نمایش سفارش‌های ثبت‌شده و وضعیت ماشین حالت آن‌ها."""
    from peyja.commerce.orders import list_orders
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> list[dict[str, object]]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await list_orders(s, page_id=page_id, limit=limit)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("mcp-tools")
def mcp_tools_cmd() -> None:
    """چاپ فهرست ابزارهای استاندارد MCP سرور با برچسب اثر و سطح مجوز P0-P3."""
    from peyja.agentic.mcp_server import MCP_TOOLS

    typer.echo(json.dumps(MCP_TOOLS, ensure_ascii=False, indent=2))


@app.command("ingest-declared")
def ingest_declared_cmd(
    text: str = typer.Option(..., "--text", help="لیست محصول یا رونوشت قیمت فروشنده (مسیر B)"),
    page_id: int = typer.Option(1, "--page-id"),
    on_hand: int | None = typer.Option(None, "--on-hand"),
    auto_confirm: bool = typer.Option(False, "--auto-confirm"),
) -> None:
    """مسیر B (اعلام‌محور): ثبت مستقیم محصولات اعلامی فروشنده بدون وابستگی به API متا."""
    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.declared import ingest_seller_declared

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            res = await ingest_seller_declared(
                s,
                page_id,
                items_text=text,
                default_on_hand=on_hand,
                auto_confirm=auto_confirm,
            )
            await s.commit()
            return res

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("finance")
def finance_cmd(page_id: int = typer.Option(1, "--page-id")) -> None:
    """خلاصه‌ی دفترکل مالی فروشنده (GMV، کارمزدها و تسویه خالص — M7)."""
    from peyja.commerce.payments import compute_seller_finance_pnl
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await compute_seller_finance_pnl(s, page_id)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("vlm-probe")
def vlm_probe_cmd(
    chat_test: bool = typer.Option(
        False,
        "--chat-test",
        help="ارسال یک درخواست آزمایشی واقعی به /chat/completions و سنجش زمان پاسخ",
    ),
    vision_test: bool = typer.Option(
        False,
        "--vision-test",
        help="تست چندوجهی ارسال تصویر ۶۴×۶۴ (برای مدل‌های Vision مثل Qwen-VL-30B)",
    ),
    base_url: str = typer.Option("", "--base-url", help="آدرس اختیاری برای آزمایش"),
    api_key: str | None = typer.Option(None, "--api-key", help="توکن Bearer اختیاری برای آزمایش"),
    model: str = typer.Option("", "--model", help="نام مدل اختیاری برای آزمایش"),
    insecure: bool = typer.Option(False, "--insecure", help="ردکردن موقت اعتبارسنجی گواهی SSL"),
    enable_thinking: bool | None = typer.Option(
        None,
        "--think/--no-think",
        help="روشن یا خاموش‌کردن <think> در سرورهای Qwen/vLLM (پیشنهاد: --no-think برای سرعت)",
    ),
) -> None:
    """بررسی دقیق دسترسی زنده به مدل Qwen (روی WireGuard یا درگاه عمومی HTTPS)."""
    from peyja.provider.llm import diagnose_llm_connectivity

    rep = asyncio.run(
        diagnose_llm_connectivity(
            base_url=base_url or None,
            model=model or None,
            api_key=api_key,
            verify_ssl=False if insecure else None,
            enable_thinking=enable_thinking,
            run_chat_test=chat_test,
            run_vision_test=vision_test,
        )
    )
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))


@app.command("configure-llm")
def configure_llm_cmd(
    base_url: str = typer.Option(
        "", "--base-url", help="آدرس API مدل (مثلاً https://llm.site.ir/v1)"
    ),
    api_key: str | None = typer.Option(None, "--api-key", help="کلید Bearer پروکسی"),
    model: str = typer.Option("", "--model", help="نام مدل (پیش‌فرض qwen3.6-35b-a3b)"),
    bridge_token: str | None = typer.Option(
        None, "--bridge-token", help="توکن WORKER_BRIDGE_TOKEN برای حالت بدون تونل"
    ),
    verify_ssl: bool | None = typer.Option(
        None, "--verify-ssl/--insecure", help="فعال یا غیرفعال‌کردن بررسی گواهی TLS"
    ),
    enable_thinking: bool = typer.Option(
        False, "--think/--no-think", help="روشن/خاموش کردن حالت تفکر مدل (برای cPanel: خاموش)"
    ),
    env_file: Path = typer.Option(Path(".env"), "--env-file", help="مسیر فایل تنظیمات .env"),
    restart: bool = typer.Option(
        True, "--restart/--no-restart", help="لمس tmp/restart.txt برای ریستارت Passenger"
    ),
    test_after: bool = typer.Option(
        True, "--test/--no-test", help="اجرای فوری تست اتصال پس از ذخیره تنظیمات"
    ),
    vision_test: bool = typer.Option(
        True, "--vision-test/--no-vision-test", help="تست هم‌زمان ارسال تصویر (Vision) هنگام تست"
    ),
) -> None:
    """تنظیم امن و یک‌مرحله‌ای متغیرهای Qwen در فایل .env بدون آسیب به کلیدهای BoxAPI."""
    from peyja.config import get_settings
    from peyja.provider.llm import diagnose_llm_connectivity

    updates: dict[str, str] = {
        "VLM_PROVIDER": "qwen-local",
        "QWEN_ENABLE_THINKING": "true" if enable_thinking else "false",
    }
    if base_url.strip():
        updates["QWEN_BASE_URL"] = base_url.strip()
    if api_key is not None:
        updates["QWEN_API_KEY"] = api_key.strip()
    if model.strip():
        updates["QWEN_MODEL"] = model.strip()
    if bridge_token is not None:
        updates["WORKER_BRIDGE_TOKEN"] = bridge_token.strip()
    if verify_ssl is not None:
        updates["QWEN_VERIFY_SSL"] = "true" if verify_ssl else "false"

    for k, v in updates.items():
        if "\n" in v or "\r" in v:
            raise typer.BadParameter(f"مقدار غیرمجاز برای {k}")

    existing_lines: list[str] = []
    if env_file.is_file():
        env_file.with_suffix(".env.bak").write_text(
            env_file.read_text(encoding="utf-8"), encoding="utf-8"
        )
        existing_lines = env_file.read_text(encoding="utf-8").splitlines()

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                if key not in seen:
                    new_lines.append(f"{key}={updates[key]}")
                    seen.add(key)
                continue
        new_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")

    env_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    restarted = False
    if restart:
        tmp_dir = env_file.resolve().parent / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        (tmp_dir / "restart.txt").touch()
        restarted = True

    get_settings.cache_clear()
    probe: dict[str, object] | None = None
    if test_after:
        probe = asyncio.run(
            diagnose_llm_connectivity(
                base_url=updates.get("QWEN_BASE_URL"),
                model=updates.get("QWEN_MODEL"),
                api_key=updates.get("QWEN_API_KEY"),
                verify_ssl=(
                    updates["QWEN_VERIFY_SSL"] == "true" if "QWEN_VERIFY_SSL" in updates else None
                ),
                run_chat_test=True,
                run_vision_test=vision_test,
                reload_settings=True,
            )
        )

    typer.echo(
        json.dumps(
            {
                "ok": True,
                "env_file": str(env_file),
                "updated_keys": sorted(updates.keys()),
                "passenger_restarted": restarted,
                "probe": probe,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@app.command("syndicate")
def syndicate_cmd(
    page_id: int = typer.Option(1, "--page-id"),
    platform: str = typer.Option("basalam", "--platform"),
    handle: str = typer.Option(..., "--handle"),
) -> None:
    """ساخت و همگام‌سازی غرفه‌ی فروشنده در باسلام/ترب/ایمالز/تلگرام (سمت ۲ درآمدی)."""
    from peyja.commerce.syndication import provision_marketplace_booth, sync_booth_catalog
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            booth = await provision_marketplace_booth(
                s, page_id=page_id, platform=platform, booth_handle=handle
            )
            res = await sync_booth_catalog(s, booth.id)
            await s.commit()
            return res

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("partner-report")
def partner_report_cmd() -> None:
    """گزارش افزایش غرفه و سهم درآمد پیجا از پلتفرم‌های مقصد (M5)."""
    from peyja.commerce.syndication import compute_partner_revenue_report
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await compute_partner_revenue_report(s)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("agent-usage")
def agent_usage_cmd() -> None:
    """گزارش مصرف و درآمد سیستم‌های ایجنتی بیرونی (سمت ۴)."""
    from peyja.agentic.a2a import get_agent_billing_summary
    from peyja.db import ensure_schema, get_session_factory

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            return await get_agent_billing_summary(s)

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("extract-pending")
def extract_pending_cmd() -> None:
    """اجرای استخراج روی تمام پیج‌هایی که هنوز محصول استخراج‌شده ندارند (مثل صفحات ۲ تا ۸)."""
    from apps.worker.tasks import extract_all_pending_pages

    typer.echo(json.dumps(asyncio.run(extract_all_pending_pages()), ensure_ascii=False, indent=2))


@app.command("worker-cycle")
def worker_cycle_cmd() -> None:
    """اجرای یک چرخه‌ی زمان‌بند هوشمند + جاروگر TTL + ارسال Outbox."""
    from apps.worker.tasks import run_scheduled_cycle

    typer.echo(json.dumps(asyncio.run(run_scheduled_cycle()), ensure_ascii=False, indent=2))


@app.command("holdout-batch3")
def holdout_batch3_cmd(
    db_path: Path = typer.Option(Path("data/app.db"), "--db"),
    gold_dir: Path = typer.Option(Path("evals/gold-100"), "--gold-dir"),
    target: int = typer.Option(20, "--target"),
) -> None:
    """آماده‌سازی دسته‌ی تست کاملاً کور (Batch-3 Holdout — قانون ۵) از پست‌های دیده‌نشده‌ی DB."""
    from peyja.ingest.holdout import build_holdout_batch3_from_db

    res = build_holdout_batch3_from_db(
        db_path,
        gold_dir=gold_dir,
        out_candidates_path=gold_dir / "batch3-candidates.json",
        out_sheet_path=gold_dir / "batch3-verification-sheet.html",
        target=target,
    )
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


@app.command("enrich-videos")
def enrich_videos_cmd(
    db_path: Path = typer.Option(Path("data/app.db"), "--db"),
    media_dir: Path = typer.Option(Path("data/media"), "--media-dir"),
) -> None:
    """دریافت و آرشیو خودکار فایل `.mp4` ریلز/ویدیوهایی که در پایگاه‌داده فقط کاور دارند."""
    from peyja.ingest.holdout import enrich_db_videos_from_embed

    res = asyncio.run(enrich_db_videos_from_embed(db_path, media_dir))
    typer.echo(json.dumps(res, ensure_ascii=False, indent=2))


@app.command("gold-report")
def gold_report_cmd(
    gold_dir: Path = typer.Option(Path("evals/gold-100"), "--gold-dir"),
) -> None:
    """گزارش صادقانه‌ی قانون ۵ روی `dev` (samples.json) در برابر `test` (batch3-gold.json) + ممیزی نکته ۵."""
    from peyja.evals import evaluate_law5_splits

    dev_items = json.loads((gold_dir / "samples.json").read_text(encoding="utf-8"))
    b3_path = gold_dir / "batch3-gold.json"
    test_items = json.loads(b3_path.read_text(encoding="utf-8")) if b3_path.is_file() else []
    rep = evaluate_law5_splits(dev_items, test_items)
    typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))


@app.command("seller-audit")
def seller_audit_cmd(
    page_id: int = typer.Option(1, "--page-id", help="شناسه صفحه فروشنده (۰ = خودکار اولین پیج)"),
) -> None:
    """گزارش جامع خدمات فروشنده: رادار قیمت بازار + شبیه‌ساز امتیاز آمادگی + بازیابی ۲۴ ساعته."""
    from sqlalchemy import func, select

    from peyja.analytics.intelligence import benchmark_seller_catalog, detect_sales_recovery
    from peyja.commerce.payments import compute_seller_finance_pnl
    from peyja.commerce.trust import compute_readiness_plan
    from peyja.db import ensure_schema, get_session_factory
    from peyja.models import MediaFile, Page, Product, RawItem, WebhookEvent

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            eff_id = page_id
            pg = (
                (await s.execute(select(Page).order_by(Page.id.asc()).limit(1))).scalars().first()
                if eff_id <= 0
                else (await s.execute(select(Page).where(Page.id == eff_id))).scalar_one_or_none()
            )
            if pg is None and eff_id == 1:
                pg = (
                    (await s.execute(select(Page).order_by(Page.id.asc()).limit(1)))
                    .scalars()
                    .first()
                )
            if pg is not None:
                eff_id = int(pg.id)
            elif eff_id <= 0:
                eff_id = 1
            bench = await benchmark_seller_catalog(s, eff_id)
            plan = await compute_readiness_plan(s, eff_id)
            rec = await detect_sales_recovery(s, page_id=eff_id)
            pnl = await compute_seller_finance_pnl(s, eff_id)

            all_pages = (await s.execute(select(Page).order_by(Page.id.asc()))).scalars().all()
            raw_cnt = int(
                (
                    await s.execute(select(func.count(RawItem.id)).where(RawItem.page_id == eff_id))
                ).scalar_one()
                or 0
            )
            mf_cnt = int(
                (
                    await s.execute(
                        select(func.count(MediaFile.id))
                        .join(RawItem, RawItem.id == MediaFile.raw_item_id)
                        .where(RawItem.page_id == eff_id)
                    )
                ).scalar_one()
                or 0
            )
            wh_rows = (
                (await s.execute(select(WebhookEvent).order_by(WebhookEvent.id.desc()).limit(5)))
                .scalars()
                .all()
            )
            latest_profile_raw = (
                (
                    await s.execute(
                        select(RawItem)
                        .where(RawItem.page_id == eff_id, RawItem.kind == "profile")
                        .order_by(RawItem.id.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            latest_profile = None
            if latest_profile_raw is not None and isinstance(latest_profile_raw.raw, dict):
                pr = latest_profile_raw.raw
                latest_profile = {
                    "ig_id": latest_profile_raw.ig_id,
                    "username": pr.get("username"),
                    "is_private": pr.get("is_private"),
                    "media_count": (
                        (pr.get("edge_owner_to_timeline_media") or {}).get("count")
                        if "edge_owner_to_timeline_media" in pr
                        else pr.get("media_count")
                    ),
                    "follower_count": (
                        (pr.get("edge_followed_by") or {}).get("count")
                        if "edge_followed_by" in pr
                        else pr.get("follower_count")
                    ),
                }
            return {
                "page_id": eff_id,
                "page_username": pg.username if pg is not None else None,
                "db_observability": {
                    "raw_items_count": raw_cnt,
                    "media_files_count": mf_cnt,
                    "latest_profile": latest_profile,
                    "pages": [
                        {
                            "id": p.id,
                            "username": p.username,
                            "ig_user_id": p.ig_user_id,
                            "source": p.source,
                            "last_synced_at": p.last_synced_at.isoformat()
                            if p.last_synced_at
                            else None,
                        }
                        for p in all_pages
                    ],
                    "recent_webhooks": [
                        {
                            "id": w.id,
                            "event_id": w.event_id,
                            "event_type": w.event_type,
                            "received_at": w.received_at.isoformat() if w.received_at else None,
                            "processed_at": w.processed_at.isoformat() if w.processed_at else None,
                            "payload_summary": _summarize_webhook_payload(w.payload),
                        }
                        for w in wh_rows
                    ],
                },
                "readiness_plan": plan,
                "price_benchmark_summary": bench["summary"],
                "top_pricing_alerts": bench["items"][:5],
                "sales_recovery_summary": {
                    "within_24h_count": rec["within_24h_count"],
                    "actionable_now_toman": rec["actionable_now_toman"],
                },
                "finance_pnl": pnl,
            }

    _ = Product
    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


def _summarize_webhook_payload(payload: object) -> dict[str, object]:
    """خلاصه‌ی امن ساختار payload وب‌هوک برای تشخیص دقیق (بدون افشای متن پیام یا توکن)."""
    from peyja.loop.dispatcher import _extract_posts_list

    if not isinstance(payload, dict):
        return {"type": type(payload).__name__}
    data = payload.get("data")
    data_keys = sorted(data.keys())[:15] if isinstance(data, dict) else []
    posts = _extract_posts_list(data) or _extract_posts_list(payload)
    ev_type = str(payload.get("event_type") or "")
    action_status = None
    action_error = None
    result_summary: dict[str, object] | None = None
    dm_meta: dict[str, object] | None = None
    if isinstance(data, dict):
        action_status = data.get("status")
        if action_status is None and "success" in data:
            action_status = "ok" if data.get("success") else "failed"
        raw_err = data.get("error") or data.get("detail")
        if raw_err is None and not ev_type.startswith("messaging") and ev_type != "message_echoes":
            msg_val = data.get("message")
            if msg_val is not None and not isinstance(msg_val, dict):
                raw_err = msg_val
        if raw_err:
            action_error = str(raw_err)[:180]
        if isinstance(data.get("message"), dict):
            dm_msg = data["message"]
            dm_meta = {
                "dm_has_text": bool(dm_msg.get("text")),
                "dm_is_echo": bool(dm_msg.get("is_echo")) or ev_type == "message_echoes",
            }
        if "result" in data:
            res_val = data.get("result")
            r_len = len(res_val) if isinstance(res_val, (list, dict, str)) else None
            r_keys: list[str] = []
            if isinstance(res_val, dict):
                r_keys = sorted(str(k) for k in res_val)[:12]
            elif isinstance(res_val, list) and res_val and isinstance(res_val[0], dict):
                r_keys = sorted(str(k) for k in res_val[0])[:12]
            r_preview = (
                str(res_val)[:160]
                if ev_type.startswith("action.") and res_val not in (None, [], {})
                else None
            )
            result_summary = {
                "result_type": type(res_val).__name__,
                "result_len": r_len,
                "result_keys": r_keys,
                "result_preview": r_preview,
            }
    if not action_error and payload.get("error"):
        action_error = str(payload.get("error"))[:180]
    out: dict[str, object] = {
        "top_keys": sorted(payload.keys())[:15],
        "data_keys": data_keys,
        "action_status": action_status,
        "action_error": action_error,
        "posts_detected": len(posts),
    }
    if dm_meta is not None:
        out.update(dm_meta)
    if result_summary is not None:
        out.update(result_summary)
    return out


@app.command("rehydrate-official")
def rehydrate_official_cmd(
    page_id: int = typer.Option(0, "--page-id", help="شناسه صفحه (۰ = خودکار صفحه رسمی)"),
    fallback_data_api: bool = typer.Option(
        False,
        "--fallback-data-api",
        help="اگر وب‌هوک action.list_posts خالی/ناموفق بود، پست‌های عمومی پیج را با Data API واکشی کن",
    ),
    fetch_conversations: bool = typer.Option(
        True,
        "--fetch-conversations/--no-fetch-conversations",
        help="واکشی پیام‌های چت‌ها و لاگ‌های Sendbox برای استخراج فورواردهای دایرکت",
    ),
    repair: bool = typer.Option(
        True,
        "--repair/--no-repair",
        help="پاکسازی عناوین کثیف و قیمت‌های توهمی (مثل حجم به جای میلیون)",
    ),
    max_media: int = typer.Option(12, "--max-media", min=1, max=60),
) -> None:
    """بازپخش وب‌هوک‌های action.list_posts و فورواردهای دایرکت (DM/Echo) + دانلود عکس و بازاستخراج با Qwen-VL."""
    from sqlalchemy import func, or_, select

    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.declared import repair_dirty_catalog_items
    from peyja.loop.dispatcher import (
        dispatch_conversation_message_fetches,
        extract_conversation_ids_from_payload,
        hydrate_and_extract_official_page,
        ingest_forwarded_dm_events,
        ingest_official_posts_event,
        sync_official_logs_and_conversations,
    )
    from peyja.models import MediaFile, Page, Product, RawItem, WebhookEvent

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        replayed = 0
        forwarded_replayed = 0
        ingest_archived = 0
        threads_fetched = 0
        logs_sync_res: dict[str, object] = {}
        repair_res: dict[str, object] = {}
        eff_id = page_id
        skipped_webhooks: list[dict[str, object]] = []
        target_username: str | None = None
        async with factory() as s:
            wh_rows = (
                (
                    await s.execute(
                        select(WebhookEvent)
                        .where(
                            or_(
                                WebhookEvent.event_type == "action.list_posts",
                                WebhookEvent.event_id.like("action_list_posts%"),
                                WebhookEvent.event_type.like("action.conversation%"),
                                WebhookEvent.event_type.in_(
                                    ("messaging", "message", "message_echoes", "echo", "messages")
                                ),
                            )
                        )
                        .order_by(WebhookEvent.id.asc())
                    )
                )
                .scalars()
                .all()
            )
            for wh in wh_rows:
                if not isinstance(wh.payload, dict):
                    continue
                is_list_posts = (
                    wh.event_type == "action.list_posts"
                    or str(wh.payload.get("action", "")) == "list_posts"
                )
                if is_list_posts:
                    res = await ingest_official_posts_event(s, wh.payload)
                    if res is not None:
                        replayed += 1
                        ingest_archived += int(res.get("archived") or 0)
                        if eff_id <= 0:
                            eff_id = int(res["page_id"])
                    else:
                        skipped_webhooks.append(
                            {
                                "id": wh.id,
                                "event_id": wh.event_id,
                                "event_type": wh.event_type,
                                **_summarize_webhook_payload(wh.payload),
                            }
                        )
                else:
                    if fetch_conversations and wh.event_type == "action.conversation_conversations":
                        cids = extract_conversation_ids_from_payload(wh.payload)
                        eff_acc = str(wh.account_id or "")
                        if cids and eff_acc:
                            fetched = await dispatch_conversation_message_fetches(
                                eff_acc, cids, max_threads=10
                            )
                            threads_fetched += int(fetched.get("requested_threads") or 0)
                    fwd_res = await ingest_forwarded_dm_events(s, wh.payload)
                    if fwd_res is not None:
                        forwarded_replayed += 1
                        ingest_archived += int(fwd_res.get("forwarded") or 0)
                        if eff_id <= 0:
                            eff_id = int(fwd_res["page_id"])
            if eff_id <= 0:
                pg = (
                    (
                        await s.execute(
                            select(Page)
                            .where(Page.source == "official")
                            .order_by(Page.id.asc())
                            .limit(1)
                        )
                    )
                    .scalars()
                    .first()
                )
                if pg is None:
                    pg = (
                        (await s.execute(select(Page).order_by(Page.id.asc()).limit(1)))
                        .scalars()
                        .first()
                    )
                if pg is not None:
                    eff_id = int(pg.id)
                    target_username = pg.username
            else:
                pg = (await s.execute(select(Page).where(Page.id == eff_id))).scalar_one_or_none()
                if pg is not None:
                    target_username = pg.username
            if fetch_conversations and eff_id > 0 and pg is not None and pg.account_id:
                logs_sync_res = await sync_official_logs_and_conversations(
                    s, page_id=eff_id, account_id=pg.account_id
                )
            await s.commit()

        if eff_id <= 0:
            return {"ok": False, "error": "هیچ صفحه‌ای در دیتابیس پیدا نشد"}

        data_api_fallback: dict[str, object] | None = None
        if fallback_data_api and replayed == 0 and target_username:
            from peyja.ingest.crawler import CrawlBudgetGuard, Crawler
            from peyja.provider.boxapi_data import BoxApiDataProvider

            prov = BoxApiDataProvider()
            try:
                async with factory() as s_crawl:
                    crawler = Crawler(s_crawl, prov, CrawlBudgetGuard())
                    data_api_fallback = await crawler.crawl_page(
                        target_username, max_media=max_media, download_media=True
                    )
            except Exception as exc:
                data_api_fallback = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                await prov.aclose()

        hyd = await hydrate_and_extract_official_page(eff_id)
        async with factory() as s2:
            if repair:
                repair_res = await repair_dirty_catalog_items(s2, eff_id)
                await s2.commit()
            total_products = int(
                (
                    await s2.execute(
                        select(func.count(Product.id)).where(Product.page_id == eff_id)
                    )
                ).scalar_one()
            )
            raw_cnt = int(
                (
                    await s2.execute(
                        select(func.count(RawItem.id)).where(RawItem.page_id == eff_id)
                    )
                ).scalar_one()
            )
            mf_cnt = int(
                (
                    await s2.execute(
                        select(func.count(MediaFile.id))
                        .join(RawItem, RawItem.id == MediaFile.raw_item_id)
                        .where(RawItem.page_id == eff_id)
                    )
                ).scalar_one()
            )
        diagnosis_fa: str | None = None
        if replayed == 0 and forwarded_replayed == 0 and raw_cnt <= 1:
            if (
                isinstance(data_api_fallback, dict)
                and data_api_fallback.get("is_private") is False
                and data_api_fallback.get("media_count") == 0
            ):
                diagnosis_fa = (
                    f"صفحه‌ی @{target_username or 'موردنظر'} در اینستاگرام ۰ پست منتشرشده دارد "
                    "(media_count=0) و هنوز فوروارد دایرکتی در وب‌هوک‌های ذخیره‌شده نبود؛ "
                    "با `peyja sync-official` هم مکالمات (conversations) و هم پست‌ها درخواست می‌شوند "
                    "تا هر پست فورواردشده در دایرکت مستقیم به کاتالوگ اضافه شود."
                )
            elif isinstance(data_api_fallback, dict) and data_api_fallback.get("is_private"):
                diagnosis_fa = f"صفحه‌ی @{target_username or 'موردنظر'} خصوصی (private) است؛ Data API تنها پست‌های عمومی را می‌خواند."

        return {
            "ok": True,
            "replayed_webhooks": replayed,
            "replayed_forwarded_webhooks": forwarded_replayed,
            "threads_fetched": threads_fetched,
            "logs_sync": logs_sync_res,
            "repair_result": repair_res,
            "skipped_webhooks": skipped_webhooks,
            "data_api_fallback": data_api_fallback,
            "diagnosis_fa": diagnosis_fa,
            "ingest_archived_posts": ingest_archived,
            "raw_items_count": raw_cnt,
            "media_files_count": mf_cnt,
            "total_page_products": total_products,
            **hyd,
        }

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("repair-catalog")
def repair_catalog_cmd(
    page_id: int = typer.Option(1, "--page-id", help="شناسه صفحه"),
) -> None:
    """پاکسازی خودکار عناوین دارای قیمت/واحد و حذف قیمت‌های توهمی (مثل ۲۲۰ میلیون بابت ۲۲۰ میل)."""
    from peyja.db import ensure_schema, get_session_factory
    from peyja.ingest.declared import repair_dirty_catalog_items

    async def _run() -> dict[str, object]:
        await ensure_schema()
        factory = get_session_factory()
        async with factory() as s:
            res = await repair_dirty_catalog_items(s, page_id)
            await s.commit()
            return {"ok": True, **res}

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


@app.command("bridge-worker")
def bridge_worker_cmd(
    server: str = typer.Option(..., "--server", help="آدرس هاست cPanel (مثلاً https://shop.ir)"),
    token: str = typer.Option("", "--token", help="توکن پل WORKER_BRIDGE_TOKEN یا WEBHOOK_SECRET"),
    page_id: int | None = typer.Option(None, "--page-id", help="فیلتر اختیاری روی یک فروشگاه"),
    limit: int = typer.Option(10, "--limit", min=1, max=50),
    no_think: bool = typer.Option(True, "--no-think/--think"),
) -> None:
    """اجرای کارگر روی سیستم متصل به WireGuard برای استخراج کارهای معطل cPanel با Qwen محلی."""
    import httpx as _httpx

    from peyja.config import get_settings
    from peyja.extract.pipeline import ExtractionPipeline
    from peyja.provider.llm import QwenLocalProvider

    settings = get_settings()
    eff_token = token or settings.effective_bridge_token
    if not eff_token:
        typer.echo("خطا: --token یا WORKER_BRIDGE_TOKEN تنظیم نشده است.", err=True)
        raise typer.Exit(code=1)

    async def _run() -> dict[str, object]:
        qwen = QwenLocalProvider(enable_thinking=False if no_think else None)
        h = await qwen.health()
        if not h.get("ok"):
            await qwen.aclose()
            raise RuntimeError(f"Qwen محلی در دسترس نیست: {h.get('error')}")

        base = server.rstrip("/")
        hdrs = {"X-Bridge-Token": eff_token}
        params: dict[str, str | int] = {"limit": limit}
        if page_id is not None:
            params["page_id"] = page_id

        processed = 0
        failed = 0
        async with _httpx.AsyncClient(timeout=60.0) as cli:
            r = await cli.get(f"{base}/api/worker/bridge/pending", params=params, headers=hdrs)
            r.raise_for_status()
            jobs = r.json().get("jobs") or []
            # ایجاد یک نمونه سبک برای اجرای _vlm_extract_raw با پرامپت رسمی Note 5/6
            pipe = ExtractionPipeline(session=None, ai=qwen)  # type: ignore[arg-type]
            for job in jobs:
                try:
                    img_paths = [
                        Path(m["local_path"])
                        for m in (job.get("media") or [])
                        if m.get("exists")
                        and str(m.get("ext") or "").lower() in {".jpg", ".jpeg", ".png", ".webp"}
                        and Path(str(m.get("local_path") or "")).is_file()
                    ][:16]
                    vlm = await pipe._vlm_extract_raw(
                        str(job.get("caption") or ""),
                        image_paths=img_paths or None,
                    )
                    if vlm is None:
                        failed += 1
                        continue
                    sub = await cli.post(
                        f"{base}/api/worker/bridge/submit",
                        json={
                            "raw_item_id": job["raw_item_id"],
                            "vlm_payload": vlm.model_dump(),
                        },
                        headers=hdrs,
                    )
                    sub.raise_for_status()
                    processed += 1
                except Exception:
                    failed += 1
        await qwen.aclose()
        return {"fetched": len(jobs), "submitted": processed, "failed": failed}

    typer.echo(json.dumps(asyncio.run(_run()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    app()
