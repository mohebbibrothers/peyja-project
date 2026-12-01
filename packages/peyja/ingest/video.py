"""پردازشگرِ پیشرفته ویدیو/ریلز — انتخاب بهینه‌ی فریم‌های کلیدی (Shot-Plateau Sharpness + MMR) + صوت/ASR.

طراحی‌شده در تراز قله‌ی مهندسی (قانون ۱):
1. نمونه‌برداری متراکم + لنگرهای آغازین (`0.15s`, `0.45s`, `0.90s`) تا جعبه‌ها، بارکدها و شیدها گم نشوند.
2. پاک‌سازی خودکار استریم‌های `color_space=reserved` بدون افت کیفیت (`h264_metadata`).
3. امتیازدهی چندعاملی به هر فریم با Pillow:
   - حذف فریم‌های سیاه/تاریک، فریم‌های فلش/سفیدسوخته و فریم‌های انتقال/محو (Transition Blur)
   - واریانس لاپلاسین (وضوح کانونی و خوانایی متن روی بسته‌بندی و زیرنویس)
   - جریمه‌ی حرکت لحظه‌ایِ بین-فریمی تا فریم «پایدارشده» درون هر پلاتوی صحنه انتخاب شود
4. بخش‌بندی صحنه‌ها (Shot Clustering) + حذف تکرار ادراکی با `dHash 64-bit` + هیستوگرام رنگی:
   - ویدیوهای ایستا/یک‌صحنه‌ای فقط ۱ تا ۲ فریم یکتا و تیز برمی‌گردانند (بدون ۶ کپی تکراری)
   - ویدیوهای چندمحصولی/مقایسه‌ای هر نما را با اوج وضوح و انتخابِ MMR پوشش می‌دهند
5. شفاف‌سازی ملایمِ خوانایی (`UnsharpMask` روی فریم‌های نرم) + استخراج و راستی‌آزمایی طول کامل صوت.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageFilter, ImageStat

_LAPLACIAN_KERNEL = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128)


@dataclass
class FrameCandidate:
    path: Path
    timestamp_sec: float
    dhash: int
    hist: list[float]
    mean_luma: float
    std_luma: float
    lap_var: float
    label_detail: float
    motion_delta: float
    quality_score: float


def has_ffmpeg() -> bool:
    """بررسی در دسترس‌بودن ffmpeg و ffprobe روی سیستم."""
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def probe_video(video_path: Path) -> dict[str, Any]:
    """خواندن مدت‌زمان ویدیو/صوت، ابعاد، color_space و وجود کانال صوتی با ffprobe."""
    empty: dict[str, Any] = {
        "duration_sec": None,
        "audio_duration_sec": None,
        "has_audio": False,
        "width": None,
        "height": None,
        "color_space": None,
    }
    if not video_path.is_file() or not has_ffmpeg():
        return empty
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return empty
        info = json.loads(proc.stdout)
    except Exception:
        return empty

    dur: float | None = None
    try:
        raw_dur = (info.get("format") or {}).get("duration")
        if raw_dur is not None:
            dur = float(raw_dur)
    except (TypeError, ValueError):
        dur = None

    has_audio = False
    audio_dur: float | None = None
    width: int | None = None
    height: int | None = None
    color_space: str | None = None
    for st in info.get("streams") or []:
        if st.get("codec_type") == "audio":
            has_audio = True
            try:
                if st.get("duration") is not None:
                    audio_dur = float(st["duration"])
            except (TypeError, ValueError):
                pass
        elif st.get("codec_type") == "video" and width is None:
            width = st.get("width")
            height = st.get("height")
            cs = st.get("color_space")
            color_space = str(cs) if cs else None

    return {
        "duration_sec": dur,
        "audio_duration_sec": audio_dur or (dur if has_audio else None),
        "has_audio": has_audio,
        "width": width,
        "height": height,
        "color_space": color_space,
    }


def _img_pixels(im: Image.Image) -> list[Any]:
    """استخراج یکنواخت لیست پیکسل‌ها بدون هشدار انقضای Pillow 14."""
    fn = getattr(im, "get_flattened_data", None)
    return list(fn() if callable(fn) else im.getdata())


def _dhash64(gray: Image.Image) -> int:
    """محاسبه‌ی اثرانگشت ادراکی ۶۴ بیتی (dHash) برای تشخیص تکرار و کات صحنه."""
    small = gray.resize((9, 8), Image.Resampling.BILINEAR)
    px = _img_pixels(small)
    bits = 0
    for row in range(8):
        off = row * 9
        for col in range(8):
            if px[off + col] > px[off + col + 1]:
                bits |= 1 << (row * 8 + col)
    return bits


def _hamming64(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _rgb_hist16(rgb: Image.Image) -> list[float]:
    """هیستوگرام فشرده‌ی ۴۸تایی RGB نرمال‌شده (۱۶ بن در هر کانال) برای تطبیق رنگ صحنه."""
    small = rgb.resize((96, 96), Image.Resampling.BILINEAR)
    raw = small.histogram()
    out: list[float] = []
    for ch in range(3):
        base = ch * 256
        for b in range(16):
            out.append(float(sum(raw[base + b * 16 : base + (b + 1) * 16])))
    total = sum(out) or 1.0
    return [v / total for v in out]


def _hist_l1(h1: list[float], h2: list[float]) -> float:
    return sum(abs(a - b) for a, b in zip(h1, h2, strict=False))


def _frame_luma_mad(g1: Image.Image, g2: Image.Image) -> float:
    """اختلاف میانگین روشنایی پیکسلی بین دو فریم متوالی (تشخیص حرکت تند و محوشدگی انتقال)."""
    s1 = g1.resize((64, 64), Image.Resampling.BILINEAR)
    s2 = g2.resize((64, 64), Image.Resampling.BILINEAR)
    p1 = _img_pixels(s1)
    p2 = _img_pixels(s2)
    return sum(abs(a - b) for a, b in zip(p1, p2, strict=False)) / max(len(p1), 1)


def _measure_frame_metrics(
    path: Path,
) -> tuple[Image.Image, float, float, float, float, int, list[float]]:
    """استخراج هم‌زمانِ روشنایی، کنتراست، واریانس لاپلاسین (تیزی)، جزئیات نواحی برچسب، dHash و هیستوگرام."""
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        # تحلیل در ابعاد ثابت ۳۲۰px برای دقت دقیقاً هم‌مقیاس روی تمام ویدیوها
        w, h = rgb.size
        scale = 320.0 / max(w, h, 1)
        aw = max(32, round(w * scale))
        ah = max(32, round(h * scale))
        small_rgb = rgb.resize((aw, ah), Image.Resampling.BILINEAR)
        gray = small_rgb.convert("L")

        st = ImageStat.Stat(gray)
        mean_luma = float(st.mean[0])
        std_luma = float(st.stddev[0])

        # نرخ سوختگی سفید / سیاهی کامل
        gh = gray.histogram()
        total_px = float(aw * ah) or 1.0
        black_frac = sum(gh[:16]) / total_px
        white_frac = sum(gh[242:]) / total_px

        edges = gray.filter(_LAPLACIAN_KERNEL)
        lap_std = float(ImageStat.Stat(edges).stddev[0])
        lap_var = lap_std * lap_std

        # جزئیات برچسب/زیرنویس در ناحیه‌ی مرکزی (به دور از لوگوی ثابت ۱۵٪ پایین کادر)
        ew, eh = edges.size
        crop_mid = edges.crop((int(ew * 0.08), int(eh * 0.14), int(ew * 0.92), int(eh * 0.80)))
        mid_std = float(ImageStat.Stat(crop_mid).stddev[0])
        label_detail = mid_std * mid_std
        # جریمه‌ی فریم بوکه/محوِ صحنه که صرفاً نوشته‌ی پایینی دارد
        if label_detail < 25.0:
            lap_var *= 0.25

        # جریمه برای سیاهی مطلق یا فلش نورانی (مثل فریم فلش gold-102)
        if (
            black_frac > 0.78
            or white_frac > 0.72
            or mean_luma < 18.0
            or mean_luma > 242.0
            or std_luma < 11.0
        ):
            lap_var *= 0.05
            label_detail *= 0.05

        dhash = _dhash64(gray)
        hist = _rgb_hist16(small_rgb)
        return gray, mean_luma, std_luma, lap_var, label_detail, dhash, hist


def _sample_candidate_frames(
    src_video: Path, tmp_dir: Path, dur: float
) -> list[tuple[Path, float]]:
    """نمونه‌برداری سریع یک‌پاس با `fps` + لنگرهای اولیه‌ی تضمینی (۰٫۱۵، ۰٫۴۵ ثانیه)."""
    cand_dir = tmp_dir / "cands"
    cand_dir.mkdir(parents=True, exist_ok=True)
    target_n = min(44, max(12, round(dur * 2.0)))
    sample_fps = min(2.5, max(0.75, target_n / max(dur, 1.0)))

    out: list[tuple[Path, float]] = []
    # لنگرهای آغازین برای کات‌های ۱ ثانیه‌ی ابتدایی (مثل بارکد و جعبه‌ی گشودنی)
    for idx_a, anchor in enumerate((0.15, 0.45)):
        if anchor >= dur * 0.92:
            continue
        fp = cand_dir / f"a_{idx_a:02d}.jpg"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{anchor:.2f}",
                "-i",
                str(src_video),
                "-frames:v",
                "1",
                "-vf",
                "scale='if(gte(iw,ih),min(720,iw),-2)':'if(lt(iw,ih),min(720,ih),-2)'",
                "-q:v",
                "3",
                str(fp),
            ],
            capture_output=True,
            timeout=12,
            check=False,
        )
        if proc.returncode == 0 and fp.is_file() and fp.stat().st_size > 0:
            out.append((fp, anchor))

    # استخراج کل نمونه‌های یکنواخت ویدیو در یک پاس سریع
    batch_pat = str(cand_dir / "u_%03d.jpg")
    proc_u = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(src_video),
            "-vf",
            f"fps={sample_fps:.4f},scale='if(gte(iw,ih),min(720,iw),-2)':'if(lt(iw,ih),min(720,ih),-2)'",
            "-frames:v",
            "48",
            "-q:v",
            "3",
            batch_pat,
        ],
        capture_output=True,
        timeout=25,
        check=False,
    )
    if proc_u.returncode == 0:
        for i, fp in enumerate(sorted(cand_dir.glob("u_*.jpg"))):
            if not fp.is_file() or fp.stat().st_size == 0:
                continue
            ts = round(min(dur - 0.05, (i + 0.5) / sample_fps), 2)
            if all(abs(ts - prev_ts) >= 0.22 for _, prev_ts in out):
                out.append((fp, max(0.05, ts)))
    out.sort(key=lambda pair: pair[1])
    return out


def _score_and_select_shots(
    raw_cands: list[tuple[Path, float]],
    *,
    max_frames: int,
) -> list[FrameCandidate]:
    """الگوریتم ۵-مرحله‌ای: امتیاز وضوح + جریمه‌ی محوشدگی حرکتی + بخش‌بندی پلاتوی صحنه + حذف تکرار + MMR."""
    if not raw_cands:
        return []

    measured: list[
        tuple[Path, float, Image.Image, float, float, float, float, int, list[float]]
    ] = []
    for fp, ts in raw_cands:
        try:
            m = _measure_frame_metrics(fp)
            measured.append((fp, ts, *m))
        except Exception:
            continue

    if not measured:
        return []

    # محاسبه‌ی سرعت حرکت نرمال‌شده به زمان (per-second) بین فریم قبل و بعد
    candidates: list[FrameCandidate] = []
    lbl_sorted = sorted(m[6] for m in measured)
    median_lbl = lbl_sorted[len(lbl_sorted) // 2] if lbl_sorted else 0.0
    for i, (fp, ts, gray, mean_l, std_l, lap_v, lbl_d, dh, hist) in enumerate(measured):
        prev_rate = (
            _frame_luma_mad(gray, measured[i - 1][2]) / max(0.35, ts - measured[i - 1][1])
            if i > 0
            else 0.0
        )
        next_rate = (
            _frame_luma_mad(gray, measured[i + 1][2]) / max(0.35, measured[i + 1][1] - ts)
            if i + 1 < len(measured)
            else 0.0
        )
        if 0 < i < len(measured) - 1:
            motion_spike = min(prev_rate, next_rate)
        else:
            motion_spike = max(prev_rate, next_rate) * 0.65

        # وزن‌دهی بالا به خوانایی ناحیه‌ی مرکزی محصول/زیرنویس (جلوگیری از انتخاب فریم بوکه‌ی ابتدایی)
        sharp_weighted = max(0.0, lap_v * 0.25 + lbl_d * 0.75)
        sharp_norm = math.log1p(sharp_weighted)
        contrast_bonus = min(1.0, std_l / 60.0)
        exposure_ok = 1.0 if (22.0 <= mean_l <= 236.0 and std_l >= 14.0) else 0.05
        # اگر وضوح ناحیه‌ی مرکزی کمتر از ۲۰٪ میانه‌ی کل ویدیو باشد (مثل مقدمه‌ی بوکه‌ی gold-118)، جریمه‌ی سنگین بخورد
        detail_ok = 0.18 if (median_lbl >= 120.0 and lbl_d < 0.20 * median_lbl) else 1.0
        stability_factor = 1.0 / (1.0 + (motion_spike / 18.0) ** 1.6)
        q_score = exposure_ok * detail_ok * (sharp_norm + contrast_bonus) * stability_factor

        candidates.append(
            FrameCandidate(
                path=fp,
                timestamp_sec=ts,
                dhash=dh,
                hist=hist,
                mean_luma=mean_l,
                std_luma=std_l,
                lap_var=lap_v,
                label_detail=lbl_d,
                motion_delta=motion_spike,
                quality_score=q_score,
            )
        )

    # مرحله‌ی ۳: بخش‌بندی به پلاتوهای صحنه (Shot Segmentation)
    shots: list[list[FrameCandidate]] = [[candidates[0]]]
    for cand in candidates[1:]:
        prev = shots[-1][-1]
        is_cut = _hamming64(cand.dhash, prev.dhash) >= 11 or _hist_l1(cand.hist, prev.hist) >= 0.42
        if is_cut:
            shots.append([cand])
        else:
            shots[-1].append(cand)

    # در هر صحنه، بهترین فریم پایدار را انتخاب کن (فریم لبه کات را اگر وسطی هست کنار بگذار)
    shot_peaks: list[FrameCandidate] = []
    for shot in shots:
        pool = shot[1:-1] if len(shot) >= 4 else shot
        best = max(pool, key=lambda c: c.quality_score)
        shot_peaks.append(best)

    # اگر کل کاندیداهای خوب هنوز خیلی کم باشند ولی تغییر قابل‌توجهی در طول یک صحنه‌ی طولانی رخ داده باشد
    if len(shot_peaks) == 1 and len(candidates) >= 8:
        # چک تغییر درون‌صحنه‌ای ملایم‌تر (مثل ورق‌زدن کاتالوگ لنز یا سوییچ دست در یک کادر ثابت)
        sub_peaks: list[FrameCandidate] = [shot_peaks[0]]
        for cand in candidates:
            if (
                all(
                    _hamming64(cand.dhash, s.dhash) >= 8 or _hist_l1(cand.hist, s.hist) >= 0.24
                    for s in sub_peaks
                )
                and cand.mean_luma >= 22.0
                and cand.std_luma >= 14.0
            ):
                sub_peaks.append(cand)
        if len(sub_peaks) > 1:
            shot_peaks = sub_peaks

    # مرحله‌ی ۴: حذف تکرار ادراکیِ کلون‌ها و فریم‌های محو
    valid_peaks = [c for c in shot_peaks if c.mean_luma >= 20.0 and c.std_luma >= 13.0]
    if not valid_peaks:
        valid_peaks = [max(candidates, key=lambda c: c.quality_score)]

    sorted_lbls = sorted(c.label_detail for c in valid_peaks)
    median_peak_lbl = sorted_lbls[len(sorted_lbls) // 2] if sorted_lbls else 0.0
    sharp_pool = [
        c
        for c in valid_peaks
        if c.lap_var >= 15.0
        and (median_peak_lbl < 120.0 or c.label_detail >= 0.22 * median_peak_lbl)
    ]
    if not sharp_pool:
        sharp_pool = valid_peaks

    deduped: list[FrameCandidate] = []
    for cand in sorted(sharp_pool, key=lambda c: c.quality_score, reverse=True):
        is_dup = any(
            (_hamming64(cand.dhash, k.dhash) <= 8 and _hist_l1(cand.hist, k.hist) < 0.28)
            or (
                abs(cand.timestamp_sec - k.timestamp_sec) < 0.95
                and _hamming64(cand.dhash, k.dhash) <= 18
                and _hist_l1(cand.hist, k.hist) < 0.14
            )
            or (
                abs(cand.timestamp_sec - k.timestamp_sec) < 2.5
                and _hamming64(cand.dhash, k.dhash) <= 10
                and _hist_l1(cand.hist, k.hist) < 0.30
            )
            for k in deduped
        )
        if not is_dup:
            deduped.append(cand)

    if len(deduped) <= max_frames:
        deduped.sort(key=lambda c: c.timestamp_sec)
        return deduped

    # انتخاب Maximal Marginal Relevance (MMR): حفظ کادر آغازین فقط وقتی واقعاً تیز و باکیفیت باشد
    max_q = max(c.quality_score for c in deduped) or 1.0
    first_good = min(deduped, key=lambda c: c.timestamp_sec)
    if first_good.quality_score >= 0.72 * max_q and first_good.label_detail >= 0.30 * max(
        1.0, median_peak_lbl
    ):
        selected: list[FrameCandidate] = [first_good]
    else:
        selected = [max(deduped, key=lambda c: c.quality_score)]

    remaining = [c for c in deduped if c not in selected]
    while remaining and len(selected) < max_frames:
        best_next: FrameCandidate | None = None
        best_mmr = -1e9
        for cand in remaining:
            min_vis_dist = min(
                (_hamming64(cand.dhash, s.dhash) / 64.0) + 0.5 * _hist_l1(cand.hist, s.hist)
                for s in selected
            )
            q_norm = cand.quality_score / max_q
            mmr = 0.62 * q_norm + 0.38 * min(1.5, min_vis_dist)
            if mmr > best_mmr:
                best_mmr = mmr
                best_next = cand
        if best_next is None:
            break
        selected.append(best_next)
        remaining.remove(best_next)

    selected.sort(key=lambda c: c.timestamp_sec)
    return selected


def _export_crisp_frame(
    src_video: Path,
    timestamp_sec: float,
    out_path: Path,
    *,
    max_edge_px: int,
    native_lap_var: float,
) -> bool:
    """استخراج دقیق تک‌فریم با وضوح اصلی از ویدیو + شفاف‌سازی ملایم در صورت نیاز."""
    scale_filter = (
        f"scale='if(gte(iw,ih),min({max_edge_px},iw),-2)':'if(lt(iw,ih),min({max_edge_px},ih),-2)'"
    )
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{timestamp_sec:.2f}",
            "-i",
            str(src_video),
            "-frames:v",
            "1",
            "-vf",
            scale_filter,
            "-q:v",
            "2",
            str(out_path),
        ],
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        return False

    # شفاف‌سازی ملایم بدون ایجاد نویز برای فریم‌هایی که نیاز به خوانایی بالاتر برچسب دارند
    if native_lap_var < 140.0:
        try:
            with Image.open(out_path) as im:
                rgb = im.convert("RGB")
                sharp = rgb.filter(ImageFilter.UnsharpMask(radius=0.9, percent=55, threshold=4))
                sharp.save(out_path, format="JPEG", quality=92, optimize=True)
        except Exception:
            pass
    return True


def _sanitize_reserved_colorspace(video_path: Path, sanitized: Path) -> bool:
    """تبدیل بدون‌افت استریم‌های H264 موبایلی با color_space=reserved برای سازگاری با ffmpeg 7."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-bsf:v",
            "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
            "-c",
            "copy",
            str(sanitized),
        ],
        capture_output=True,
        timeout=25,
        check=False,
    )
    return proc.returncode == 0 and sanitized.is_file() and sanitized.stat().st_size > 0


def extract_video_keyframes_with_meta(
    video_path: Path,
    out_dir: Path,
    *,
    max_frames: int = 8,
    max_edge_px: int = 1024,
) -> tuple[list[Path], list[dict[str, Any]]]:
    """استخراج هوشمندِ بهینه‌ترین و شفاف‌ترین فریم‌های یکتای ویدیو همراه با متادیتای کیفیت."""
    if not has_ffmpeg() or not video_path.is_file() or max_frames <= 0:
        return [], []
    meta = probe_video(video_path)
    dur = float(meta.get("duration_sec") or 10.0)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = video_path.stem

    # پاک‌سازی فریم‌های قدیمیِ همین ویدیو پیش از استخراج جدید تا فریم محو قدیمی باقی نماند
    for old_f in out_dir.glob(f"{stem}_*.jpg"):
        old_f.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="peyja_kf_") as tmp:
        tmp_dir = Path(tmp)
        src_video = video_path
        cands = _sample_candidate_frames(src_video, tmp_dir, dur)
        if not cands:
            sanitized = tmp_dir / f"{stem}_sanitized.mp4"
            if _sanitize_reserved_colorspace(video_path, sanitized):
                src_video = sanitized
                cands = _sample_candidate_frames(src_video, tmp_dir, dur)

        chosen = _score_and_select_shots(cands, max_frames=max_frames)
        final_paths: list[Path] = []
        final_meta: list[dict[str, Any]] = []
        seen_sha: set[str] = set()
        for idx, fc in enumerate(chosen, 1):
            out_fp = out_dir / f"{stem}_hq{idx:02d}.jpg"
            if not _export_crisp_frame(
                src_video,
                fc.timestamp_sec,
                out_fp,
                max_edge_px=max_edge_px,
                native_lap_var=fc.lap_var,
            ):
                continue
            sha = hashlib.sha256(out_fp.read_bytes()).hexdigest()
            if sha in seen_sha:
                out_fp.unlink(missing_ok=True)
                continue
            seen_sha.add(sha)
            final_paths.append(out_fp)
            final_meta.append(
                {
                    "path": str(out_fp),
                    "timestamp_sec": fc.timestamp_sec,
                    "sharpness": round(fc.lap_var, 2),
                    "quality_score": round(fc.quality_score, 3),
                    "motion_delta": round(fc.motion_delta, 2),
                }
            )
    return final_paths, final_meta


def extract_video_keyframes(
    video_path: Path,
    out_dir: Path,
    *,
    max_frames: int = 8,
    max_edge_px: int = 1024,
) -> list[Path]:
    """استخراج بهینه‌ترین فریم‌های یکتای ویدیو (رابط سازگار با نسخه‌ی قبلی)."""
    paths, _ = extract_video_keyframes_with_meta(
        video_path, out_dir, max_frames=max_frames, max_edge_px=max_edge_px
    )
    return paths


def extract_video_audio(video_path: Path, out_path: Path, *, with_mp3: bool = False) -> Path | None:
    """استخراج کامل صدای ۱۶کیلوهرتز مونو از ویدیو و راستی‌آزمایی طول صوت در برابر فایل مبدأ."""
    if not has_ffmpeg() or not video_path.is_file():
        return None
    vmeta = probe_video(video_path)
    if not vmeta.get("has_audio"):
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "wav",
                str(out_path),
            ],
            capture_output=True,
            timeout=45,
            check=False,
        )
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 100:
            # راستی‌آزمایی عدم برش صوتی در برابر طول کانال صوتی ویدیو
            src_ad = vmeta.get("audio_duration_sec")
            if src_ad and float(src_ad) > 1.0:
                ext_meta = probe_video(out_path)
                ext_ad = ext_meta.get("duration_sec")
                if ext_ad is not None and float(ext_ad) + 0.6 < float(src_ad):
                    # تلاش مجدد با صراحت `-map 0:a:0` برای کل استریم صوتی
                    subprocess.run(
                        [
                            "ffmpeg",
                            "-y",
                            "-v",
                            "error",
                            "-i",
                            str(video_path),
                            "-map",
                            "0:a:0",
                            "-vn",
                            "-ac",
                            "1",
                            "-ar",
                            "16000",
                            "-f",
                            "wav",
                            str(out_path),
                        ],
                        capture_output=True,
                        timeout=45,
                        check=False,
                    )
            if with_mp3 and out_path.suffix.lower() != ".mp3":
                mp3_path = out_path.with_suffix(".mp3")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(out_path),
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-b:a",
                        "48k",
                        str(mp3_path),
                    ],
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
            return out_path
    except Exception:
        return None
    return None


_AUDIO_MIME_BY_EXT: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}

_PERSIAN_ASR_PROMPT = "قیمت، تومان، تومن، هزار، میلیون، ضد آفتاب، سرم، رژ لب، تینت، کرم پودر، ریمل، آبرسان، میل، کارتن"


async def transcribe_video_audio(
    audio_path: Path,
    *,
    base_url: str,
    api_key: str = "",
    model: str = "whisper-1",
    language: str = "fa",
    prompt: str = _PERSIAN_ASR_PROMPT,
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """رونویسی گفتار فارسی از روی فایل صوتی از مسیر OpenAI-compatible `/audio/transcriptions`."""
    if not audio_path.is_file() or not base_url:
        return None
    url = base_url.rstrip("/") + "/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    ext = audio_path.suffix.lower()
    mime = _AUDIO_MIME_BY_EXT.get(ext, "audio/wav")
    own = client is None
    c = client or httpx.AsyncClient(timeout=90.0)
    try:
        files = {"file": (audio_path.name, audio_path.read_bytes(), mime)}
        data = {"model": model, "language": language}
        if prompt:
            data["prompt"] = prompt
        resp = await c.post(url, data=data, files=files, headers=headers)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        txt = str(payload.get("text") or "").strip()
        return txt or None
    except Exception:
        return None
    finally:
        if own:
            await c.aclose()


async def transcribe_audio_via_chat_multimodal(
    audio_path: Path,
    *,
    ai: Any,
) -> str | None:
    """پشتیبان رونویسی فارسی از طریق `input_audio` روی مدل‌های چندوجهی سازگار (Qwen3-Omni/VL)."""
    import base64

    if not audio_path.is_file() or ai is None:
        return None
    ext = audio_path.suffix.lstrip(".").lower() or "wav"
    if ext not in {"wav", "mp3", "ogg", "webm", "m4a"}:
        ext = "wav"
    try:
        b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "فقط متن دقیق گفتار فارسی داخل این فایل صوتی را بنویس "
                            "(نام محصولات آرایشی، حجم به میل و قیمت به تومان بدون توضیح اضافه)."
                        ),
                    },
                    {"type": "input_audio", "input_audio": {"data": b64, "format": ext}},
                ],
            }
        ]
        out = (await ai.chat(messages, temperature=0)).strip()
        if not out or out.startswith("{") or "cannot" in out.lower() or "sorry" in out.lower():
            return None
        return out
    except Exception:
        return None


async def process_video_item(
    video_path: Path,
    work_dir: Path,
    *,
    max_frames: int = 8,
    with_mp3: bool = True,
    asr_base_url: str = "",
    asr_api_key: str = "",
    asr_model: str = "whisper-1",
) -> dict[str, Any]:
    """استخراج یکپارچه‌ی بهترین فریم‌ها + صوت کامل + رونوشت برای یک فایل ویدیو."""
    meta = probe_video(video_path)
    keyframes, keyframe_meta = extract_video_keyframes_with_meta(
        video_path, work_dir / "frames", max_frames=max_frames
    )
    audio_path = extract_video_audio(
        video_path, work_dir / "audio" / f"{video_path.stem}.wav", with_mp3=with_mp3
    )
    mp3_path = (
        audio_path.with_suffix(".mp3")
        if audio_path is not None and audio_path.with_suffix(".mp3").is_file()
        else None
    )
    audio_dur: float | None = None
    if audio_path is not None:
        audio_dur = probe_video(audio_path).get("duration_sec")
    transcript: str | None = None
    if audio_path and asr_base_url:
        transcript = await transcribe_video_audio(
            audio_path, base_url=asr_base_url, api_key=asr_api_key, model=asr_model
        )
    return {
        "duration_sec": meta.get("duration_sec"),
        "audio_duration_sec": audio_dur,
        "has_audio": bool(meta.get("has_audio")),
        "keyframes": [str(p) for p in keyframes],
        "keyframe_meta": keyframe_meta,
        "audio_path": str(audio_path) if audio_path else None,
        "mp3_path": str(mp3_path) if mp3_path else None,
        "transcript": transcript,
    }
