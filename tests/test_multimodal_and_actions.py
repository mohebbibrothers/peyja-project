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


def test_video_media_and_verification_sheet_upgrades(tmp_path: Path) -> None:
    import httpx
    from PIL import Image

    from peyja.evals import _audio_data_uri, render_verification_html
    from peyja.ingest.ig_lite import fetch_embed_video_url
    from peyja.ingest.media import _guess_ext
    from peyja.ingest.video import extract_video_keyframes

    # ۱) تشخیص فرمت MP4 از روی magic bytes (`ftyp`) حتی بدون پسوند
    assert _guess_ext(b"\x00\x00\x00\x18ftypisom", "https://cdn.example.com/blob") == "mp4"

    # ۲) استخراج و پاک‌سازی URL ویدیو از صفحه‌ی embed عمومی اینستاگرام با UA سبک
    seen_ua: list[str] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        seen_ua.append(req.headers.get("User-Agent", ""))
        body = r'{"extra":1,"video_url":"https:\/\/scontent.cdninstagram.com\/v\/clip.mp4\u0026oe=ABCD"}'
        return httpx.Response(200, text=body)

    async def _run_embed() -> str | None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as c:
            return await fetch_embed_video_url("DPL_kroiA39", client=c)

    out_url = asyncio.run(_run_embed())
    assert out_url == "https://scontent.cdninstagram.com/v/clip.mp4&oe=ABCD"
    assert seen_ua and "Chrome/131" not in seen_ua[0]

    # ۳) رندر کامل آلبوم >۱۲ اسلاید، فایل صوتی MP3 ترجیحی و مودال بزرگ‌نمایی
    slides = []
    for idx in range(14):
        sp = tmp_path / f"s{idx}.png"
        Image.new("RGB", (24, 24), color=(idx * 15, 80, 140)).save(sp, format="PNG")
        slides.append(str(sp))
    wav_p = tmp_path / "audio.wav"
    mp3_p = tmp_path / "audio.mp3"
    wav_p.write_bytes(b"RIFF" + b"\x00" * 100)
    mp3_p.write_bytes(b"ID3" + b"\x00" * 40)
    assert (_audio_data_uri(str(wav_p)) or "").startswith("data:audio/mpeg;base64,")

    html_out = render_verification_html(
        [
            {
                "id": "gold-998",
                "source_username": "demo",
                "caption": "پست ۱۴ اسلایدی تست",
                "media_type": 2,
                "image_paths": slides,
                "audio_path": str(wav_p),
                "volume_ml": 100,
                "spf": 50,
                "products": [{"name": "سرم تست", "brand": "گریفین", "category": "skincare"}],
            }
        ]
    )
    assert 'id="zoomModal"' in html_out
    assert "<audio controls" in html_out
    assert "data:audio/mpeg;base64," in html_out
    assert "14/14" in html_out
    assert 'data-f="products_json"' in html_out
    assert 'data-f="volume_ml"' in html_out

    # ۴) اطمینان از عدم خطا در extract_video_keyframes هنگام نبود فایل
    assert extract_video_keyframes(tmp_path / "missing.mp4", tmp_path / "out") == []


def test_sota_keyframe_shot_plateau_mmr_and_audio_mp3(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from PIL import Image, ImageDraw, ImageFilter

    from peyja.ingest.video import _score_and_select_shots, has_ffmpeg, process_video_item

    # ساخت فریم‌های ترکیبی واقعی: سیاه، فلش سفید، مقدمه‌ی بوکه، ۳ کلون تیز صحنه‌ی ۱ و ۲ صحنه‌ی تیز دیگر
    p_dark = tmp_path / "dark.jpg"
    Image.new("RGB", (320, 480), (5, 5, 5)).save(p_dark)

    p_flash = tmp_path / "flash.jpg"
    Image.new("RGB", (320, 480), (250, 250, 250)).save(p_flash)

    p_bokeh = tmp_path / "bokeh.jpg"
    base_b = Image.new("RGB", (320, 480), (140, 120, 110))
    db = ImageDraw.Draw(base_b)
    db.rectangle((40, 60, 280, 320), fill=(220, 210, 200))
    base_b = base_b.filter(ImageFilter.GaussianBlur(radius=14))
    db2 = ImageDraw.Draw(base_b)
    db2.text((110, 430), "shop.ir", fill=(255, 255, 255))
    base_b.save(p_bokeh)

    def _draw_scene(fp: Path, bg: tuple[int, int, int], box_x: int, label: str) -> None:
        im = Image.new("RGB", (320, 480), bg)
        d = ImageDraw.Draw(im)
        for y in range(70, 360, 24):
            d.rectangle((box_x, y, box_x + 150, y + 12), fill=(250, 250, 250))
            d.text((box_x + 10, y + 2), label, fill=(20, 20, 20))
        im.save(fp)

    c1a = tmp_path / "s1_a.jpg"
    c1b = tmp_path / "s1_b.jpg"
    c1c = tmp_path / "s1_c.jpg"
    c2 = tmp_path / "s2.jpg"
    c3 = tmp_path / "s3.jpg"
    _draw_scene(c1a, (20, 50, 120), 60, "PROHD 002")
    _draw_scene(c1b, (20, 50, 120), 60, "PROHD 002")
    _draw_scene(c1c, (20, 50, 120), 60, "PROHD 002")
    _draw_scene(c2, (160, 30, 50), 90, "FLORMAR FIX")
    _draw_scene(c3, (30, 130, 60), 40, "SERUM 30ML")

    raw_cands = [
        (p_bokeh, 0.15),
        (p_dark, 0.45),
        (c1a, 1.50),
        (c1b, 2.20),
        (c1c, 3.00),
        (p_flash, 4.00),
        (c2, 5.20),
        (c3, 7.10),
    ]
    chosen = _score_and_select_shots(raw_cands, max_frames=8)
    chosen_names = [c.path.name for c in chosen]
    assert "dark.jpg" not in chosen_names
    assert "flash.jpg" not in chosen_names
    assert "bokeh.jpg" not in chosen_names
    # ۳ کلون صحنه‌ی ۱ باید به ۱ فریم فشرده شده باشند و صحنه‌های ۲ و ۳ حفظ شوند
    assert sum(1 for n in chosen_names if n.startswith("s1_")) == 1
    assert "s2.jpg" in chosen_names and "s3.jpg" in chosen_names

    if has_ffmpeg() and shutil.which("ffmpeg"):
        clip = tmp_path / "sample.mp4"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=2.5:size=320x480:rate=15",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2.5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(clip),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and clip.is_file():
            res = asyncio.run(
                process_video_item(clip, tmp_path / "vwork", max_frames=4, with_mp3=True)
            )
            assert res["has_audio"] is True
            assert res["audio_duration_sec"] and float(res["audio_duration_sec"]) >= 2.0
            assert res["mp3_path"] and Path(res["mp3_path"]).is_file()
            assert 1 <= len(res["keyframes"]) <= 4
            assert all(Path(kf).is_file() for kf in res["keyframes"])


def test_note5_clean_product_name_and_boxapi_hashtag_sections(tmp_path: Path) -> None:
    import httpx

    from peyja.extract.pipeline import clean_product_name, hybrid_fuse_dict
    from peyja.provider.boxapi_data import BoxApiDataProvider

    # ۱) تست جداسازی برند و کد شید در clean_product_name (نکته‌ی ۵)
    assert (
        clean_product_name(
            "مداد لب اورلستینگ مای کد 04",
            brand="مای",
            shades=["04"],
        )
        == "مداد لب اورلستینگ"
    )
    assert clean_product_name("کرم مو پنتن", brand="پنتن") == "کرم مو"
    # وقتی برند هم‌نامِ محصول باشد (مثل «اسنس نامبوزین» با برندِ اشتباهیِ «اسنس»)، نام خراب نشود
    assert clean_product_name("۲.اسنس نامبوزین", brand="اسنس") == "۲.اسنس نامبوزین"

    fused = hybrid_fuse_dict(
        "ریمل اسنس صورتی",
        {
            "price_toman": None,
            "old_price_toman": None,
            "category": "makeup",
            "product_name": "ریمل",
            "brand": "اسنس",
            "colors": ["صورتی"],
            "shades": [],
            "sizes": [],
            "stock_state": "in_stock",
            "confidence": 0.85,
            "products": [],
        },
        {
            "price_toman": 550000,
            "category": "makeup",
            "product_name": "ریمل اسنس صورتی",
            "brand": "اسنس",
            "colors": ["صورتی"],
            "shades": [],
            "sizes": [],
            "stock_state": "in_stock",
            "confidence": 0.9,
            "abstained": False,
        },
    )
    assert fused["product_name"] == "ریمل"
    assert fused["brand"] == "اسنس"

    # ۲) تست پارسر sections[].layout_content.medias[].media در BoxApiDataProvider.hashtag_media
    def _mock_boxapi(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "done",
                "response": {
                    "body": {
                        "sections": [
                            {
                                "layout_content": {
                                    "medias": [
                                        {"media": {"pk": "111", "code": "ABC"}},
                                        {"media": {"pk": "222", "code": "DEF"}},
                                    ]
                                }
                            }
                        ]
                    }
                },
            },
        )

    async def _run_tag() -> list[dict]:
        prov = BoxApiDataProvider(token="tok", base_url="https://boxapi.example")
        await prov._client.aclose()
        prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_boxapi))
        try:
            return await prov.hashtag_media("لوازم_آرایشی")
        finally:
            await prov.aclose()

    items = asyncio.run(_run_tag())
    assert [m["code"] for m in items] == ["ABC", "DEF"]
