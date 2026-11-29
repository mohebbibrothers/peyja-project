"""تست‌های چندوجهی (کاروسل/ویدئو)، نگهبان‌های ارزیاب، اصلاحات بچ ۲ و ممیزی اکشن‌ها (action_logs)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from peyja.evals import render_verification_html, score_products, validate_gold
from peyja.extract.pipeline import ExtractionPipeline
from peyja.ingest.media import media_urls_from_raw, video_urls_from_raw
from peyja.ingest.video import process_video_item
from peyja.vlm_bench import _encode_image_for_vlm, _sample_image_paths


def test_multislide_media_and_video_url_extraction() -> None:
    raw_sidecar = {
        "edge_sidecar_to_children": {
            "edges": [
                {"node": {"display_url": "https://cdn/s1.jpg"}},
                {"node": {"display_url": "https://cdn/s2.jpg", "video_url": "https://cdn/v2.mp4"}},
            ]
        },
        "video_versions": [{"url": "https://cdn/reel.mp4"}],
    }
    assert media_urls_from_raw(raw_sidecar) == ["https://cdn/s1.jpg", "https://cdn/s2.jpg"]
    assert video_urls_from_raw(raw_sidecar) == ["https://cdn/reel.mp4", "https://cdn/v2.mp4"]


def test_video_processor_graceful_fallback_without_ffmpeg(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("peyja.ingest.video.has_ffmpeg", lambda: False)
    res = asyncio.run(process_video_item(tmp_path / "missing.mp4", tmp_path / "frames"))
    assert res["keyframes"] == []
    assert res["transcript"] is None


def test_vlm_sampler_caps_8_slides_and_resizes_1024(tmp_path: Path) -> None:
    import base64
    import io

    paths: list[str] = []
    for i in range(12):
        p = tmp_path / f"slide_{i}.jpg"
        Image.new("RGB", (2048, 1536), color=(i * 15, 80, 120)).save(p, format="JPEG")
        paths.append(str(p))

    sampled = _sample_image_paths({"image_paths": paths}, max_images=8)
    assert len(sampled) == 8
    # اسلاید اول و آخر در نمونه‌برداری حفظ می‌شوند
    assert sampled[0].name == "slide_0.jpg"
    assert sampled[-1].name == "slide_11.jpg"

    mime, b64 = _encode_image_for_vlm(sampled[0], max_edge_px=1024)
    assert mime == "jpeg"
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        assert max(im.size) <= 1024


def test_score_products_blocks_generic_head_inflation_and_catches_duplicates() -> None:
    gold = [
        {
            "id": "g-perf",
            "caption": "کالکشن عطر",
            "products": [
                {"name": "عطر RUBRA", "brand": "آنتروس"},
                {"name": "عطر VIRELLE", "brand": "آنتروس"},
                {"name": "عطر CARMYNE", "brand": "آنتروس"},
            ],
        }
    ]
    # پیش‌بینیِ صرفاً یک‌کلمه‌ای «عطر» با همان برند نباید هر ۳ عطر اختصاصی را پاس کند
    bad_preds = {
        "g-perf": {
            "products": [{"product_name": "عطر", "brand": "آنتروس"}],
        }
    }
    res = score_products(gold, bad_preds)
    assert res["product_recall"] == 0.0

    dup_issues = validate_gold(
        [
            {
                "id": "g-dup",
                "caption": "کپشن نمونه",
                "products": [
                    {"name": "عطر LUNOR", "brand": "آنتروس"},
                    {"name": "عطر LUNOR", "brand": "آنتروس"},
                ],
            }
        ]
    )
    assert any("تکراری" in msg for msg in dup_issues)


def test_render_verification_html_renders_multislide_gallery(tmp_path: Path) -> None:
    p1 = tmp_path / "s1.png"
    p2 = tmp_path / "s2.png"
    Image.new("RGB", (20, 20), color=(255, 0, 0)).save(p1, format="PNG")
    Image.new("RGB", (20, 20), color=(0, 255, 0)).save(p2, format="PNG")

    html_out = render_verification_html(
        [
            {
                "id": "g-car",
                "caption": "آلبوم دو اسلایدی",
                "media_type": "carousel",
                "image_paths": [str(p1), str(p2)],
            }
        ]
    )
    assert 'class="gallery"' in html_out
    assert "آلبوم (2 اسلاید)" in html_out
    assert html_out.count("data:image/") >= 2


def test_batch2_collection_paired_and_abstention_fixes() -> None:
    # ۱) جفت محصول رژ جامد/مایع + شیدهای ۲۱۵ و ۳۱۰-۳۰۱-۳۱۶ (بدون عدد ۲۴ ساعت یا قیمتِ غلط)
    cap_87 = "رژ لب های جامد و مایع برند رژ مل\nماتیکی ۲۱۵\nمایع ۲۴ ساعته شماره های ۳۱۰-۳۰۱-۳۱۶"
    sig_87 = ExtractionPipeline.extract_signals_fa(cap_87)
    assert sig_87["price_toman"] is None
    assert sig_87["brand"] == "رژ مل"
    assert set(sig_87["shades"]) == {"215", "310", "301", "316"}
    assert "24" not in sig_87["shades"]
    multi_87 = ExtractionPipeline.extract_multi_fa(cap_87)
    assert [m["product_name"] for m in multi_87] == ["رژ لب جامد", "رژ لب مایع"]

    # ۲) کالکشن ۶ عطری آنتروس + عطر فلفل صورتی بدون نشت رنگ صورتی
    cap_95 = (
        "ANTÉROS یک خانه عطر مدرن است.\nREDIVINE COLLECTION\n"
        "RUBRA\nمناسب برای آقایان\nگروه بویایی: فلفل صورتی و چوب\n"
        "VIRELLE\nمناسب برای آقایان\n"
        "CARMYNE\nمناسب برای آقایان\n"
        "LUNOR\nمناسب برای خانم ها\n"
        "NOVERA\nمناسب برای خانم ها\n"
        "ELAN\nمناسب برای خانم ها"
    )
    multi_95 = ExtractionPipeline.extract_multi_fa(cap_95)
    assert len(multi_95) == 6
    assert all(m["brand"] == "آنتروس" and m["colors"] == [] for m in multi_95)

    # ۳) پست معرفی کلی پیج یا مسابقه‌ی جایزه → category=None و product_name=None
    for non_prod in (
        "لطفا از آنلاین شاپ های کوچیک هم حمایت کنید #انلاین_شاپ #آرایشی #حمایت",
        "📸 عکس بگیر، عطر ببر! مسابقه عکاسی میثم عطر با شرایط قرعه‌کشی",
        "جشنواره روز زن! 🔥 گیفت کارت ۱ میلیون تومانی برای ۳ نفر 🔥 شرایط شرکت در قرعه‌کشی",
    ):
        r = ExtractionPipeline.extract_signals_fa(non_prod)
        assert r["category"] is None and r["product_name"] is None

    # ۴) برندهای تأییدشده‌ی برس و ضدلغزش find_latin_series
    from peyja.extract.catalog import find_latin_series

    assert find_latin_series("مشابه رایحه عطر Armani Stronger With You") is None
    assert find_latin_series("REDIVINE COLLECTION\nRUBRA") is None
    sig_94 = ExtractionPipeline.extract_signals_fa("ادکلن ورساچه دیلان بلو\nVERSACE DYLAN BLUE")
    assert sig_94["brand"] == "ورساچه"
    assert sig_94["product_name"] == "ادکلن DYLAN BLUE"
    sig_79 = ExtractionPipeline.extract_signals_fa(
        "تنها برس تضمینی دنیا #برس_اکستنشن #دکتر_مورنینگ"
    )
    assert sig_79["brand"] == "دکتر مورنینگ"
    sig_65 = ExtractionPipeline.extract_signals_fa("برس باونس کرل برای فر کردن مو")
    assert sig_65["brand"] == "باونس کرل" and sig_65["product_name"] == "برس"


def test_webhook_records_action_logs_and_rotating_log(tmp_path: Path, monkeypatch: Any) -> None:
    import peyja.config as cfg
    import peyja.db as dbmod

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'act.db'}")
    monkeypatch.setenv("BOXAPI_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("CATALOG_AUTO_REPLY", "false")
    monkeypatch.setenv("AUTO_REPLY_TEXT", "")
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._session_factory = None

    try:
        import time

        from apps.api.main import app

        ts = str(int(time.time()))
        body = json.dumps(
            {
                "event_id": "evt-skip-1",
                "event_type": "comments",
                "account_id": "acc-1",
                "data": {
                    "id": "cmt-9",
                    "text": "چه رنگای قشنگی 😍",
                    "from": {"id": "usr-1"},
                    "media": {"id": "media-77"},
                },
            }
        ).encode()
        sig = hmac.new(b"test-secret", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()

        with TestClient(app) as client:
            resp = client.post(
                "/webhooks/boxapi",
                content=body,
                headers={
                    "X-BoxApi-Signature": f"sha256={sig}",
                    "X-BoxApi-Timestamp": ts,
                    "Content-Type": "application/json",
                },
            )
            assert resp.status_code == 200

        async def _fetch() -> list[Any]:
            from sqlalchemy import select

            from peyja.models import ActionLog

            factory = dbmod.get_session_factory()
            async with factory() as s:
                return list((await s.execute(select(ActionLog))).scalars().all())

        logs = asyncio.run(_fetch())
        assert len(logs) == 1
        assert logs[0].status == "skipped"
        assert logs[0].channel == "private_reply"
        assert logs[0].target_media_id == "media-77"
        assert logs[0].error

        import logging
        from logging.handlers import RotatingFileHandler

        assert any(isinstance(h, RotatingFileHandler) for h in logging.getLogger().handlers)
    finally:
        cfg.get_settings.cache_clear()
        dbmod._engine = None
        dbmod._session_factory = None
