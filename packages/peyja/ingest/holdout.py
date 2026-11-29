"""جمع‌آورِ خودکارِ بچ ۲ (`split=test` holdout — قانون ۵).

این ماژول پس از فعال‌بودن سهمیه‌ی Data API:
1. ابتدا سهمیه‌ی `/api/my` را چک می‌کند تا درخواست بی‌خود نسوزد.
2. از هشتگ‌های هدف (`#قیمت`, `#موجودی`, `#تخفیف`, `#لوازم_آرایشی`) پیج‌های تازه کشف می‌کند.
3. فروشندگانِ `dev` (`farmashop_aras`) را کنار می‌گذارد و سقف ۳۰٪ برای هر فروشنده را رعایت می‌کند.
4. خروجی را به‌صورت کاملاً **کور** (بدون برچسبِ موتور، `split="test"`) + برگه‌ی تأیید HTML ذخیره می‌کند.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from peyja.evals import render_verification_html
from peyja.provider.boxapi_data import BoxApiDataProvider

_DEFAULT_HASHTAGS = ("قیمت", "موجودی", "تخفیف", "لوازم_آرایشی")
_PRICE_HINT_RE = re.compile(
    r"(?:\d{2,3}(?:[,٬،]\d{3})|\d+/\d{2}|تومان|تومن|هزار|میلیون|دایرکت|توافقی)"
)


def _extract_caption(item: dict[str, Any]) -> str:
    cap = item.get("caption")
    if isinstance(cap, dict):
        return str(cap.get("text") or "").strip()
    return str(cap or "").strip()


def _extract_username(item: dict[str, Any]) -> str:
    user = item.get("user") or {}
    return str(user.get("username") or item.get("username") or "").strip().lower()


def build_holdout_from_raw(
    raw_items: list[dict[str, Any]],
    *,
    gold_path: Path,
    out_candidates_path: Path,
    out_sheet_path: Path,
    target: int = 25,
    max_per_seller: int = 7,
    exclude_usernames: set[str] | None = None,
    calls_used: int = 0,
) -> dict[str, Any]:
    """انتخاب نمونه‌های کورِ بچ ۲ (`split=test`) با تنوع فروشنده از هر منبع (Data API یا فایل)."""
    existing = json.loads(gold_path.read_text(encoding="utf-8")) if gold_path.exists() else []
    seen_captions = {str(s.get("caption") or "").strip() for s in existing}
    excluded = {u.lower() for u in (exclude_usernames or {"farmashop_aras"})}
    next_idx = len(existing) + 1

    raw_pool: list[dict[str, Any]] = []
    for it in raw_items:
        cap = _extract_caption(it)
        uname = _extract_username(it)
        if not cap or len(cap) < 20 or uname in excluded or not uname:
            continue
        if cap in seen_captions:
            continue
        img_paths = [str(p) for p in (it.get("image_paths") or []) if p]
        if not img_paths and it.get("image_path"):
            img_paths = [str(it["image_path"])]
        raw_pool.append(
            {
                "username": uname,
                "ig_media_id": str(it.get("pk") or it.get("id") or it.get("ig_media_id") or ""),
                "caption": cap,
                "image_path": img_paths[0] if img_paths else None,
                "image_paths": img_paths,
                "media_type": it.get("media_type"),
                "carousel_count": int(
                    it.get("carousel_count") or len(it.get("carousel_media") or [])
                ),
                "has_price_hint": bool(_PRICE_HINT_RE.search(cap)),
                "tag": str(it.get("_tag") or it.get("tag") or "imported"),
            }
        )

    # توزیع گردشی بین همه‌ی فروشندگان و ترکیب متعادل قیمت‌دار/غیرقیمت‌دار (جلوگیری از انحصار یک فروشنده یا فقط پست‌های قیمت‌دار)
    by_seller: dict[str, list[dict[str, Any]]] = {}
    for row in raw_pool:
        by_seller.setdefault(row["username"], []).append(row)
    interleaved: list[dict[str, Any]] = []
    for uname in sorted(by_seller):
        items_u = by_seller[uname]
        priced_u = [r for r in items_u if r["has_price_hint"]]
        unpriced_u = [r for r in items_u if not r["has_price_hint"]]
        mixed_u: list[dict[str, Any]] = []
        while priced_u or unpriced_u:
            if priced_u:
                mixed_u.append(priced_u.pop(0))
            if unpriced_u:
                mixed_u.append(unpriced_u.pop(0))
        by_seller[uname] = mixed_u

    seller_order = sorted(by_seller)
    while len(interleaved) < len(raw_pool):
        progressed = False
        for uname in seller_order:
            if by_seller[uname]:
                interleaved.append(by_seller[uname].pop(0))
                progressed = True
        if not progressed:
            break

    selected: list[dict[str, Any]] = []
    seller_counts: Counter[str] = Counter()
    for row in interleaved:
        if len(selected) >= target:
            break
        cap = row["caption"]
        uname = row["username"]
        if cap in seen_captions or seller_counts[uname] >= max_per_seller:
            continue
        seen_captions.add(cap)
        seller_counts[uname] += 1
        entry: dict[str, Any] = {
            "id": f"gold-{next_idx:03d}",
            "source_username": uname,
            "ig_media_id": row["ig_media_id"],
            "split": "test",
            "caption": cap,
            # قانون ۵ (§۲.۴): برچسب‌زنی کور — هیچ خروجی موتوری نوشته نمی‌شود
            "price_toman": None,
            "old_price_toman": None,
            "category": None,
            "brand": None,
            "colors": [],
            "shades": [],
            "sizes": [],
            "volume_ml": None,
            "spf": None,
            "stock_state": "unknown",
            "product_name": None,
            "products": [],
            "multi_product": False,
            "notes": f"بچ ۲ (#{row['tag']}) — در انتظار برچسب‌زنی کور",
        }
        if row.get("image_path"):
            entry["image_path"] = row["image_path"]
        if row.get("image_paths"):
            entry["image_paths"] = row["image_paths"]
        if row.get("media_type") is not None:
            entry["media_type"] = row["media_type"]
        if row.get("carousel_count"):
            entry["carousel_count"] = row["carousel_count"]
        selected.append(entry)
        next_idx += 1

    out_candidates_path.parent.mkdir(parents=True, exist_ok=True)
    out_candidates_path.write_text(
        json.dumps(selected, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    out_sheet_path.write_text(render_verification_html(selected), encoding="utf-8")

    return {
        "ok": True,
        "collected": len(selected),
        "distinct_sellers": len(seller_counts),
        "sellers": dict(seller_counts),
        "calls_used": calls_used,
        "candidates_path": str(out_candidates_path),
        "sheet_path": str(out_sheet_path),
    }


def build_holdout_batch3_from_db(
    db_path: Path,
    *,
    gold_dir: Path,
    out_candidates_path: Path,
    out_sheet_path: Path,
    target: int = 20,
    max_per_seller: int = 3,
    exclude_usernames: set[str] | None = None,
) -> dict[str, Any]:
    """استخراج خودکار بچ ۳ (`split=test` کاملاً کور) از آیتم‌های دیده‌نشده‌ی پایگاه‌داده (قانون ۵)."""
    import sqlite3

    if not db_path.exists():
        return {"ok": False, "error": f"فایل پایگاه داده یافت نشد: {db_path}"}

    gold_files = [
        gold_dir / "samples.json",
        gold_dir / "batch2-multimodal-gold.json",
        gold_dir / "batch2-candidates.json",
    ]
    seen_captions: set[str] = set()
    max_id_num = 99
    for gf in gold_files:
        if gf.exists():
            data = json.loads(gf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                for item in data:
                    cap = str(item.get("caption") or "").strip()
                    if cap:
                        seen_captions.add(cap)
                    sid = str(item.get("id") or "")
                    if sid.startswith("gold-") and sid[5:].isdigit():
                        max_id_num = max(max_id_num, int(sid[5:]))

    excluded = {u.lower() for u in (exclude_usernames or {"farmashop_aras"})}
    con = sqlite3.connect(str(db_path))
    rows = con.execute(
        """
        SELECT ri.id, ri.ig_id, p.username, ri.raw
        FROM raw_items ri
        JOIN pages p ON p.id = ri.page_id
        ORDER BY p.id, ri.id
        """
    ).fetchall()
    media_rows = con.execute(
        "SELECT raw_item_id, local_path FROM media_files WHERE local_path IS NOT NULL ORDER BY id"
    ).fetchall()
    con.close()

    media_by_raw: dict[int, list[str]] = {}
    videos_by_raw: dict[int, str] = {}
    for rid, lpath in media_rows:
        p_str = str(lpath)
        if p_str.lower().endswith(".mp4"):
            videos_by_raw.setdefault(int(rid), p_str)
        else:
            media_by_raw.setdefault(int(rid), []).append(p_str)

    from peyja.ingest.video import extract_video_audio, extract_video_keyframes

    work_root = db_path.parent / "video_cache"
    raw_items: list[dict[str, Any]] = []
    extra_meta: dict[str, dict[str, Any]] = {}
    for rid, ig_id, uname, raw_json in rows:
        raw_obj = json.loads(raw_json or "{}")
        cap_val = raw_obj.get("caption")
        cap = (
            str(cap_val.get("text") or "").strip()
            if isinstance(cap_val, dict)
            else str(cap_val or "").strip()
        )
        if not cap or len(cap) < 20 or cap in seen_captions:
            continue
        if str(uname or "").lower() in excluded:
            continue
        imgs = list(media_by_raw.get(int(rid), []))
        vpath_str = videos_by_raw.get(int(rid))
        apath_str: str | None = None
        if vpath_str and Path(vpath_str).is_file():
            item_work = work_root / f"raw_{rid}"
            fdir = item_work / "frames"
            existing_kfs = sorted(str(p) for p in fdir.glob("*.jpg")) if fdir.exists() else []
            if not existing_kfs:
                kfs = extract_video_keyframes(Path(vpath_str), fdir, max_frames=6, max_edge_px=1024)
                existing_kfs = [str(p) for p in kfs]
            for kf in existing_kfs:
                if kf not in imgs:
                    imgs.append(kf)
            aud = item_work / "audio.wav"
            if aud.is_file():
                apath_str = str(aud)
            else:
                extracted_aud = extract_video_audio(Path(vpath_str), aud)
                if extracted_aud:
                    apath_str = str(extracted_aud)
            if apath_str:
                mp3_sib = Path(apath_str).with_suffix(".mp3")
                if not mp3_sib.is_file():
                    import shutil
                    import subprocess

                    if shutil.which("ffmpeg"):
                        subprocess.run(
                            [
                                "ffmpeg",
                                "-y",
                                "-v",
                                "error",
                                "-i",
                                apath_str,
                                "-ac",
                                "1",
                                "-ar",
                                "16000",
                                "-b:a",
                                "48k",
                                str(mp3_sib),
                            ],
                            check=False,
                            timeout=20,
                        )

        extra_meta[str(ig_id)] = {
            "video_path": vpath_str,
            "audio_path": apath_str,
            "keyframes": imgs if vpath_str else [],
        }
        raw_items.append(
            {
                "username": uname,
                "ig_media_id": str(ig_id),
                "caption": cap,
                "image_path": imgs[0] if imgs else None,
                "image_paths": imgs,
                "media_type": raw_obj.get("media_type"),
                "carousel_count": len(imgs) if len(imgs) > 1 else 0,
                "_tag": "batch3_unseen",
            }
        )

    res = build_holdout_from_raw(
        raw_items,
        gold_path=gold_dir / "samples.json",
        out_candidates_path=out_candidates_path,
        out_sheet_path=out_sheet_path,
        target=target,
        max_per_seller=max_per_seller,
        exclude_usernames=excluded,
        calls_used=0,
    )
    # شماره‌گذاری بدون هم‌پوشانی از max_id_num + 1 به بعد + پاک‌سازی صریح برچسب‌های dev
    if out_candidates_path.exists():
        cand = json.loads(out_candidates_path.read_text(encoding="utf-8"))
        for idx, item in enumerate(cand, start=max_id_num + 1):
            item["id"] = f"gold-{idx:03d}"
            item["split"] = "test"
            meta = extra_meta.get(str(item.get("ig_media_id") or "")) or {}
            if meta.get("video_path"):
                item["video_path"] = meta["video_path"]
            if meta.get("audio_path"):
                item["audio_path"] = meta["audio_path"]
            if meta.get("keyframes"):
                item["keyframes"] = meta["keyframes"]
            item["notes"] = "بچ ۳ (holdout کاملاً کور — در انتظار برچسب‌زنی انسانی بدون مشاهده موتور)"
        out_candidates_path.write_text(
            json.dumps(cand, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        out_sheet_path.write_text(render_verification_html(cand), encoding="utf-8")
        res["first_id"] = cand[0]["id"] if cand else None
        res["last_id"] = cand[-1]["id"] if cand else None
    return res


async def enrich_db_videos_from_embed(
    db_path: Path,
    media_dir: Path,
    *,
    only_ig_ids: set[str] | None = None,
) -> dict[str, Any]:
    """دریافت و آرشیو خودکار فایل `.mp4` ویدیوهایی که فقط کاور دارند از صفحه‌ی embed عمومی اینستاگرام."""
    import hashlib
    import sqlite3

    import httpx

    from peyja.ingest.ig_lite import fetch_embed_video_url

    if not db_path.exists():
        return {"ok": False, "error": f"DB not found: {db_path}"}

    con = sqlite3.connect(str(db_path))
    rows = con.execute("SELECT id, ig_id, raw FROM raw_items ORDER BY id").fetchall()
    existing_mp4_rows = {
        int(r[0])
        for r in con.execute(
            "SELECT DISTINCT raw_item_id FROM media_files WHERE local_path LIKE '%.mp4'"
        ).fetchall()
    }

    targets: list[tuple[int, str, str, dict[str, Any]]] = []
    for rid, ig_id, raw_s in rows:
        if only_ig_ids and str(ig_id) not in only_ig_ids:
            continue
        if int(rid) in existing_mp4_rows:
            continue
        raw_obj = json.loads(raw_s or "{}")
        if raw_obj.get("media_type") in (2, "video") and raw_obj.get("code"):
            targets.append((int(rid), str(ig_id), str(raw_obj["code"]), raw_obj))

    downloaded = 0
    failed = 0
    details: list[dict[str, Any]] = []
    async with httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    ) as client:
        for rid, ig_id, code, raw_obj in targets:
            vurl = await fetch_embed_video_url(code, client=client)
            if not vurl:
                failed += 1
                details.append({"ig_id": ig_id, "code": code, "status": "no_embed_url"})
                continue
            try:
                resp = await client.get(vurl)
                if resp.status_code != 200 or len(resp.content) < 5_000:
                    failed += 1
                    details.append(
                        {"ig_id": ig_id, "code": code, "status": f"http_{resp.status_code}"}
                    )
                    continue
                data = resp.content
                sha = hashlib.sha256(data).hexdigest()
                sub = media_dir / sha[:2]
                sub.mkdir(parents=True, exist_ok=True)
                fpath = sub / f"{sha}.mp4"
                fpath.write_bytes(data)
                con.execute(
                    """
                    INSERT OR IGNORE INTO media_files (raw_item_id, url_original, sha256, local_path, downloaded_at)
                    VALUES (?, ?, ?, ?, datetime('now'))
                    """,
                    (rid, vurl, sha, str(fpath)),
                )
                raw_obj["video_versions"] = [{"url": vurl}]
                con.execute(
                    "UPDATE raw_items SET raw = ? WHERE id = ?",
                    (json.dumps(raw_obj, ensure_ascii=False), rid),
                )
                con.commit()
                downloaded += 1
                details.append(
                    {
                        "ig_id": ig_id,
                        "code": code,
                        "status": "ok",
                        "bytes": len(data),
                        "path": str(fpath),
                    }
                )
            except Exception as err:
                failed += 1
                details.append(
                    {"ig_id": ig_id, "code": code, "status": f"err:{type(err).__name__}"}
                )

    con.close()
    return {
        "ok": True,
        "targets": len(targets),
        "downloaded": downloaded,
        "failed": failed,
        "details": details,
    }


async def discover_holdout_batch2(
    provider: BoxApiDataProvider,
    *,
    gold_path: Path,
    out_candidates_path: Path,
    out_sheet_path: Path,
    hashtags: tuple[str, ...] = _DEFAULT_HASHTAGS,
    target: int = 25,
    max_per_seller: int = 7,
    exclude_usernames: set[str] | None = None,
) -> dict[str, Any]:
    """جمع‌آوریِ کورِ نمونه‌های `split=test` برای بچ ۲ از فروشندگان دیده‌نشده."""
    status = await provider.account_status()
    left = status.get("request_left")
    if left is not None and int(left) <= 0:
        return {
            "ok": False,
            "error": (
                f"سهمیه‌ی Data API تمام شده است (username={status.get('username')}, "
                f"used={status.get('request_used')}/{status.get('request_limit')}, "
                f"left={left}, expire={status.get('plan_expiration')})"
            ),
            "quota": status,
        }

    raw_items: list[dict[str, Any]] = []
    calls_used = 0
    for tag in hashtags:
        items = await provider.hashtag_media(tag)
        calls_used += 1
        for it in items:
            raw_items.append({**it, "_tag": tag})

    return build_holdout_from_raw(
        raw_items,
        gold_path=gold_path,
        out_candidates_path=out_candidates_path,
        out_sheet_path=out_sheet_path,
        target=target,
        max_per_seller=max_per_seller,
        exclude_usernames=exclude_usernames,
        calls_used=calls_used,
    )
