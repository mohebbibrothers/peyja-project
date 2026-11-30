"""تست‌های یکپارچه‌ی ویدیو/ASR، کامنتِ گره‌خورده به media_id، کارت‌های DM، هشدار قیمت و بازتلاش درگاه رسمی."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from peyja.extract.pipeline import ExtractionPipeline
from peyja.ingest.video import (
    extract_video_audio,
    extract_video_keyframes,
    process_video_item,
    transcribe_video_audio,
)
from peyja.loop.dispatcher import ClassifiedEvent
from peyja.loop.reply import AutoReply, build_catalog_auto_reply, send_auto_reply
from peyja.models import (
    ActionLog,
    Base,
    CaptionVersion,
    Evidence,
    ExperienceSample,
    MediaFile,
    Offer,
    Page,
    Product,
    RawItem,
    Variant,
)
from peyja.provider.boxapi_official import BoxApiOfficialProvider, OfficialApiError


def test_video_keyframes_audio_asr_and_pipeline_e2e(tmp_path: Path, monkeypatch: Any) -> None:
    vid = tmp_path / "reel_multi.mp4"
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    monkeypatch.setattr("peyja.ingest.video.has_ffmpeg", lambda: True)

    def _fake_run(cmd: list[str], **_kw: Any) -> Any:
        from PIL import ImageDraw

        cmd_str = " ".join(cmd)
        if "ffprobe" in cmd[0]:
            out = {
                "format": {"duration": "12.0"},
                "streams": [
                    {"codec_type": "video", "width": 1080, "height": 1920},
                    {"codec_type": "audio", "duration": "12.0"},
                ],
            }
            return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")
        if "-vn" in cmd:
            wav = Path(cmd[-1])
            wav.parent.mkdir(parents=True, exist_ok=True)
            wav.write_bytes(b"RIFF" + b"\x00" * 200)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if "-b:a" in cmd:
            mp3 = Path(cmd[-1])
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(b"ID3" + b"\x00" * 40)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if "fps=" in cmd_str:
            out_pat = Path(cmd[-1])
            out_pat.parent.mkdir(parents=True, exist_ok=True)
            scenes = [
                (20, 40, 140),
                (20, 40, 140),  # تکراری
                (180, 30, 50),
                (30, 140, 50),
                (140, 100, 20),
            ]
            for idx, col in enumerate(scenes, 1):
                fp = out_pat.parent / f"u_{idx:03d}.jpg"
                im = Image.new("RGB", (180, 240), color=col)
                d = ImageDraw.Draw(im)
                d.rectangle((20, 30 + idx * 15, 160, 80 + idx * 15), fill=(250, 250, 250))
                im.save(fp, format="JPEG")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        out_jpg = Path(cmd[-1])
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        # نگاشت زمان به رنگ صحنه برای تضمین یکتایی SHA-256 فریم‌های خروجی
        ts_val = 0.0
        if "-ss" in cmd:
            ts_val = float(cmd[cmd.index("-ss") + 1])
        palette = ((20, 40, 140), (180, 30, 50), (30, 140, 50), (140, 100, 20))
        col = palette[int(ts_val) % len(palette)]
        im = Image.new("RGB", (180, 240), color=col)
        d = ImageDraw.Draw(im)
        d.rectangle(
            (20, 40 + int(ts_val * 6) % 120, 160, 90 + int(ts_val * 6) % 120), fill=(250, 250, 250)
        )
        im.save(out_jpg, format="JPEG")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("peyja.ingest.video.subprocess.run", _fake_run)

    frames = extract_video_keyframes(vid, tmp_path / "f1", max_frames=5)
    assert 2 <= len(frames) <= 5  # صحنه‌های متمایز تیز و بدون کلون‌های تکراری
    audio = extract_video_audio(vid, tmp_path / "a1" / "reel.wav")
    assert audio is not None and audio.is_file()

    def _asr_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/audio/transcriptions")
        return httpx.Response(
            200,
            json={"text": "سلام این تینت هویج کاتینکا قیمتش ۵۳ تومنه و سرم بیومارین هم ۴۸۰ تومنه"},
        )

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_asr_handler)) as cli:
            tr = await transcribe_video_audio(audio, base_url="https://asr.local/v1", client=cli)
            assert tr and "تینت هویج" in tr

        # یکپارچگی با ExtractionPipeline روی فایل .mp4 واقعی (ضد خطای str.suffix)
        captured: list[Any] = []

        class _FakeAi:
            async def health(self) -> dict[str, Any]:
                return {"ok": True}

            async def chat(self, messages: list[dict[str, Any]], temperature: float = 0) -> str:
                captured.append(messages)
                return json.dumps(
                    {
                        "extraction_successful": True,
                        "product_name": "تینت هویج",
                        "brand": "کاتینکا",
                        "category": "makeup",
                        "price_toman": 53_000,
                        "stock_state": "in_stock",
                        "confidence": 0.92,
                        "products": [
                            {
                                "name_fa": "تینت هویج",
                                "brand": "کاتینکا",
                                "category": "makeup",
                                "price_toman": 53_000,
                                "stock_state": "in_stock",
                            },
                            {
                                "name_fa": "سرم صورت",
                                "brand": "بیومارین",
                                "category": "skincare",
                                "price_toman": 480_000,
                                "stock_state": "in_stock",
                            },
                        ],
                    },
                    ensure_ascii=False,
                )

        eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'vidpipe.db'}")
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessionLocal = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with SessionLocal() as s:
            pg = Page(username="reel_shop", source="data")
            s.add(pg)
            await s.flush()
            raw = RawItem(
                page_id=pg.id,
                kind="media",
                ig_id="reel_vid_1",
                raw={"caption": "معرفی محصولات جدید توی ویدیو 😍"},
            )
            s.add(raw)
            await s.flush()
            s.add(
                MediaFile(
                    raw_item_id=raw.id,
                    url_original="https://cdn/reel.mp4",
                    local_path=str(vid),
                    sha256="vidsha",
                )
            )
            await s.flush()

            pipe = ExtractionPipeline(s, ai=_FakeAi())  # type: ignore[arg-type]
            stats = await pipe.run_for_page(pg.id)
            assert stats["vlm_calls"] == 1
            assert stats["products"] == 2
            assert len(captured) == 1
            parts = captured[0][1]["content"]
            assert isinstance(parts, list) and len(parts) >= 2

        await eng.dispose()

        vres = await process_video_item(vid, tmp_path / "pv")
        assert len(vres["keyframes"]) >= 2

    asyncio.run(_run())


def test_comment_media_id_grounding_and_catalog_api_surface(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import peyja.config as cfg
    import peyja.db as dbmod

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._session_factory = None

    async def _seed() -> tuple[int, int]:
        await dbmod.ensure_schema()
        factory = dbmod.get_session_factory()
        async with factory() as s:
            pg = Page(username="shop_loop", source="official", account_id="acc-1")
            s.add(pg)
            await s.flush()

            # محصول ۱ مربوط به پست post_lip_9 (تینت هویج)
            p1 = Product(
                page_id=pg.id,
                title_fa="تینت هویج کاتینکا",
                category="makeup",
                attributes={"brand": "کاتینکا", "product_name": "تینت هویج"},
                status="confirmed",
            )
            p2 = Product(
                page_id=pg.id,
                title_fa="شامپو پنتن",
                category="haircare",
                attributes={"brand": "پنتن", "product_name": "شامپو"},
                status="confirmed",
            )
            s.add_all([p1, p2])
            await s.flush()
            v1, v2 = Variant(product_id=p1.id), Variant(product_id=p2.id)
            s.add_all([v1, v2])
            await s.flush()
            o1 = Offer(variant_id=v1.id, price_minor=53_000, stock_state="in_stock", stale=False)
            o2 = Offer(variant_id=v2.id, price_minor=420_000, stock_state="in_stock", stale=False)
            s.add_all([o1, o2])
            await s.flush()
            s.add_all(
                [
                    Evidence(
                        offer_id=o1.id,
                        product_id=p1.id,
                        source_type="caption",
                        source_id="post_lip_9",
                        method="caption",
                        confidence=0.9,
                    ),
                    Evidence(
                        offer_id=o2.id,
                        product_id=p2.id,
                        source_type="caption",
                        source_id="post_shampoo_20",
                        method="caption",
                        confidence=0.95,
                    ),
                ]
            )
            # تاریخچه‌ی کاهش قیمت روی یک پست خام
            raw = RawItem(page_id=pg.id, kind="media", ig_id="post_lip_9", raw={})
            s.add(raw)
            await s.flush()
            t0 = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
            s.add_all(
                [
                    CaptionVersion(
                        raw_item_id=raw.id,
                        caption_text="تینت هویج قیمت ۶۹ تومان",
                        captured_at=t0,
                    ),
                    CaptionVersion(
                        raw_item_id=raw.id,
                        caption_text="تینت هویج قیمت ۵۳ تومان",
                        captured_at=t0 + dt.timedelta(days=2),
                    ),
                ]
            )
            await s.commit()

            # پرسش «قیمت؟» روی پست post_lip_9 باید دقیقاً تینت هویج (۵۳٬۰۰۰) را برگرداند نه شامپو!
            ev = ClassifiedEvent(
                kind="comment",
                account_id="acc-1",
                ig_user_id="buyer-9",
                mid="cmt-1",
                text="قیمت؟",
                raw={"data": {"media": {"id": "post_lip_9"}}},
            )
            rep, _draft = await build_catalog_auto_reply(s, ev, fallback_text="", use_catalog=True)
            assert rep is not None
            assert "تینت هویج" in rep.message and "53,000" in rep.message
            assert "شامپو" not in rep.message
            return p1.id, p2.id

    try:
        p1_id, _p2_id = asyncio.run(_seed())
        from apps.api.main import app

        with TestClient(app) as cli:
            ucp = cli.get("/.well-known/ucp").json()
            assert ucp["protocol"] == "ucp-v0.4"
            assert "/api/catalog/price-alerts" in ucp["endpoints"].values()

            alerts = cli.get("/api/catalog/price-alerts").json()
            assert alerts["count"] == 1
            assert alerts["alerts"][0]["kind"] == "drop"
            assert alerts["alerts"][0]["new_price_toman"] == 53_000

            rev = cli.post(
                f"/api/catalog/{p1_id}/review",
                json={"action": "confirm", "price_toman": 55_000},
            )
            assert rev.status_code == 200 and rev.json()["ok"] is True

            lstats = cli.get("/api/catalog/learning-stats").json()
            assert lstats["experience_total"] >= 1
            assert lstats["experience_by_source"].get("active_verified", 0) >= 1

        async def _verify_db_and_cards() -> None:
            factory = dbmod.get_session_factory()
            async with factory() as s:
                rows = (await s.execute(select(ExperienceSample))).scalars().all()
                assert len(rows) == 1
                assert rows[0].source == "active_verified"
                assert rows[0].truth["price_toman"] == 55_000

                # دایرکت با چند نتیجه‌ی مرتبط باید علاوه بر پیام متنی، کارت گالری را هم بسازد
                dm_ev = ClassifiedEvent(
                    kind="inbound_message",
                    account_id="acc-1",
                    ig_user_id="buyer-10",
                    mid="dm-1",
                    text="قیمت",
                    raw={},
                )
                dm_rep, _ = await build_catalog_auto_reply(
                    s, dm_ev, fallback_text="", use_catalog=True
                )
                assert dm_rep is not None and len(dm_rep.cards) >= 2

            sent_calls: list[tuple[str, Any]] = []

            class _FakeOfficial:
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    pass

                async def send_message(
                    self, account_id: str, recipient_id: str, message: str
                ) -> dict[str, Any]:
                    sent_calls.append(("send_message", message))
                    return {"accepted": True}

                async def send_generic_template(
                    self, account_id: str, recipient_id: str, elements: list[dict[str, Any]]
                ) -> dict[str, Any]:
                    sent_calls.append(("send_generic_template", len(elements)))
                    return {"accepted": True}

                async def aclose(self) -> None:
                    return None

            monkeypatch.setattr(
                "peyja.provider.boxapi_official.BoxApiOfficialProvider", _FakeOfficial
            )
            ok = await send_auto_reply(
                AutoReply(
                    account_id="acc-1",
                    recipient_id="buyer-10",
                    message=dm_rep.message,
                    rule_id="dm_catalog",
                    cards=dm_rep.cards,
                )
            )
            assert ok is True
            assert [c[0] for c in sent_calls] == ["send_message", "send_generic_template"]
            async with factory() as s:
                logs = (await s.execute(select(ActionLog))).scalars().all()
                assert any(row.status == "sent" and row.channel == "dm" for row in logs)

        asyncio.run(_verify_db_and_cards())
    finally:
        cfg.get_settings.cache_clear()
        dbmod._engine = None
        dbmod._session_factory = None


def test_boxapi_official_provider_retries_502_and_handles_html_error() -> None:
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(502, text="<html>Bad Gateway</html>")
        return httpx.Response(
            202,
            json={
                "success": True,
                "data": {"accepted": True, "action": "send_message", "event_id": "e1"},
            },
        )

    async def _run() -> None:
        prov = BoxApiOfficialProvider(api_key="k", base_url="https://api.sendbox.chat/api/v1")
        await prov._client.aclose()
        prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        res = await prov.send_message("acc", "usr", "سلام")
        assert res["accepted"] is True and attempts == 2
        await prov.aclose()

        # خطای پایدار غیرJSON باید به OfficialApiError تبدیل شود نه JSONDecodeError خام
        prov2 = BoxApiOfficialProvider(api_key="k", base_url="https://api.sendbox.chat/api/v1")
        await prov2._client.aclose()
        prov2._client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(502, text="<html>502</html>"))
        )
        try:
            await prov2.get_accounts()
            raise AssertionError("انتظار OfficialApiError بود")
        except OfficialApiError as err:
            assert err.code == 502
        finally:
            await prov2.aclose()

    asyncio.run(_run())
