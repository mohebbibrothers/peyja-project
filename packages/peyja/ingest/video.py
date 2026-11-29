"""پردازشگرِ ویدیو/ریلز — استخراج فریم‌های کلیدی + صوت + رونوشت گفتار فارسی (ASR).

بیش از ۵۰٪ پست‌های واقعی فروشگاه‌های اینستاگرامی ویدیو/ریلز (`media_type=2`) هستند؛
تکیه‌ی صرف به کاور اول یعنی از دست‌دادن محصولاتِ وسط ویدیو و قیمت‌های گفتاری.
این ماژول روی سرورهای بدون `ffmpeg` (مثل cPanel اشتراکی) بدون خطا gracefully
کوتاه می‌آید و روی سرورِ پردازش (محلی/GPU) فریم‌ها و رونوشت را استخراج می‌کند.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx


def has_ffmpeg() -> bool:
    """بررسی در دسترس‌بودن ffmpeg و ffprobe روی سیستم."""
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def probe_video(video_path: Path) -> dict[str, Any]:
    """خواندن مدت‌زمان، ابعاد و وجود کانال صوتی با ffprobe."""
    if not video_path.is_file() or not has_ffmpeg():
        return {"duration_sec": None, "has_audio": False, "width": None, "height": None}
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
            return {"duration_sec": None, "has_audio": False, "width": None, "height": None}
        info = json.loads(proc.stdout)
    except Exception:
        return {"duration_sec": None, "has_audio": False, "width": None, "height": None}

    dur: float | None = None
    try:
        raw_dur = (info.get("format") or {}).get("duration")
        if raw_dur is not None:
            dur = float(raw_dur)
    except (TypeError, ValueError):
        dur = None

    has_audio = False
    width: int | None = None
    height: int | None = None
    for st in info.get("streams") or []:
        if st.get("codec_type") == "audio":
            has_audio = True
        elif st.get("codec_type") == "video" and width is None:
            width = st.get("width")
            height = st.get("height")
    return {"duration_sec": dur, "has_audio": has_audio, "width": width, "height": height}


def _run_keyframe_extract(
    src_video: Path,
    out_dir: Path,
    *,
    stem: str,
    dur: float,
    max_frames: int,
    max_edge_px: int,
) -> list[Path]:
    frames: list[Path] = []
    seen_sha: set[str] = set()
    scale_filter = (
        f"scale='if(gte(iw,ih),min({max_edge_px},iw),-2)':'if(lt(iw,ih),min({max_edge_px},ih),-2)'"
    )

    # گام ۱: شکار خودکارِ کات‌های تغییر محصول در دست فروشنده با فیلتر صحنه‌ی ffmpeg
    scene_pattern = str(out_dir / f"{stem}_sc%02d.jpg")
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(src_video),
                "-vf",
                f"select='gt(scene,0.28)',{scale_filter}",
                "-vsync",
                "vfr",
                "-frames:v",
                str(max_frames),
                "-q:v",
                "3",
                scene_pattern,
            ],
            capture_output=True,
            timeout=25,
            check=False,
        )
        for p in sorted(out_dir.glob(f"{stem}_sc*.jpg")):
            if not p.is_file() or p.stat().st_size == 0:
                continue
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if sha in seen_sha:
                p.unlink(missing_ok=True)
                continue
            seen_sha.add(sha)
            frames.append(p)
            if len(frames) >= max_frames:
                break
    except Exception:
        pass

    # گام ۲: پر کردن بودجه‌ی باقیمانده با نقاط زمانی توزیع‌شده (برای ویدیوهای بدون کات ناگهانی)
    if len(frames) < max_frames:
        if max_frames == 1 or dur <= 1.0:
            stamps = [max(0.1, dur * 0.25)]
        else:
            stamps = [
                round(dur * (0.08 + 0.84 * i / (max_frames - 1)), 2) for i in range(max_frames)
            ]
        for idx, ts in enumerate(stamps, 1):
            if len(frames) >= max_frames:
                break
            out_frame = out_dir / f"{stem}_kf{idx:02d}.jpg"
            try:
                proc = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-ss",
                        str(ts),
                        "-i",
                        str(src_video),
                        "-frames:v",
                        "1",
                        "-vf",
                        scale_filter,
                        "-q:v",
                        "3",
                        str(out_frame),
                    ],
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                if proc.returncode != 0 or not out_frame.is_file() or out_frame.stat().st_size == 0:
                    continue
                sha = hashlib.sha256(out_frame.read_bytes()).hexdigest()
                if sha in seen_sha:
                    out_frame.unlink(missing_ok=True)
                    continue
                seen_sha.add(sha)
                frames.append(out_frame)
            except Exception:
                continue
    return frames[:max_frames]


def extract_video_keyframes(
    video_path: Path,
    out_dir: Path,
    *,
    max_frames: int = 8,
    max_edge_px: int = 1024,
) -> list[Path]:
    """استخراج هیبریدیِ فریم‌های کلیدی: تشخیص تغییر صحنه (product switch) + لنگرهای یکنواخت."""
    if not has_ffmpeg() or not video_path.is_file() or max_frames <= 0:
        return []
    meta = probe_video(video_path)
    dur = meta.get("duration_sec") or 10.0
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = video_path.stem
    frames = _run_keyframe_extract(
        video_path,
        out_dir,
        stem=stem,
        dur=dur,
        max_frames=max_frames,
        max_edge_px=max_edge_px,
    )
    if frames:
        return frames
    # بازگشت خودکار برای استریم‌های H264 موبایلی با color_space=reserved در ffmpeg 7
    sanitized = out_dir / f"{stem}_sanitized.mp4"
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(video_path),
                "-bsf:v",
                "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
                "-c",
                "copy",
                str(sanitized),
            ],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if proc.returncode == 0 and sanitized.is_file() and sanitized.stat().st_size > 0:
            return _run_keyframe_extract(
                sanitized,
                out_dir,
                stem=stem,
                dur=dur,
                max_frames=max_frames,
                max_edge_px=max_edge_px,
            )
    except Exception:
        return []
    finally:
        sanitized.unlink(missing_ok=True)
    return []


def extract_video_audio(video_path: Path, out_path: Path) -> Path | None:
    """استخراج صدای ۱۶کیلوهرتز مونو از ویدیو برای ASR فارسی (در صورت وجود کانال صدا)."""
    if not has_ffmpeg() or not video_path.is_file():
        return None
    if not probe_video(video_path).get("has_audio"):
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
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
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 100:
            return out_path
    except Exception:
        return None
    return None


async def transcribe_video_audio(
    audio_path: Path,
    *,
    base_url: str,
    api_key: str = "",
    model: str = "whisper-1",
    language: str = "fa",
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """رونویسی گفتار فارسی از روی فایل صوتی از مسیر OpenAI-compatible `/audio/transcriptions`."""
    if not audio_path.is_file() or not base_url:
        return None
    url = base_url.rstrip("/") + "/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    own = client is None
    c = client or httpx.AsyncClient(timeout=90.0)
    try:
        files = {"file": (audio_path.name, audio_path.read_bytes(), "audio/wav")}
        data = {"model": model, "language": language}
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


async def process_video_item(
    video_path: Path,
    work_dir: Path,
    *,
    max_frames: int = 6,
    asr_base_url: str = "",
    asr_api_key: str = "",
    asr_model: str = "whisper-1",
) -> dict[str, Any]:
    """استخراج یکپارچه‌ی فریم‌ها + صدا + رونوشت برای یک فایل ویدیوی دانلودشده."""
    meta = probe_video(video_path)
    keyframes = extract_video_keyframes(video_path, work_dir / "frames", max_frames=max_frames)
    audio_path = extract_video_audio(video_path, work_dir / "audio" / f"{video_path.stem}.wav")
    transcript: str | None = None
    if audio_path and asr_base_url:
        transcript = await transcribe_video_audio(
            audio_path, base_url=asr_base_url, api_key=asr_api_key, model=asr_model
        )
    return {
        "duration_sec": meta.get("duration_sec"),
        "has_audio": bool(meta.get("has_audio")),
        "keyframes": [str(p) for p in keyframes],
        "audio_path": str(audio_path) if audio_path else None,
        "transcript": transcript,
    }
