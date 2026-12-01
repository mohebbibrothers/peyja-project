"""بنچ‌مارکِ مغزِ هوشمند (VLM) روی gold — «منتقدِ بی‌رحم» (قانون ۵).

مسیر: هر نمونه → پرامپتِ استخراج → JSON ساخت‌یافته → SafeProductExtraction →
نگاشت به قالبِ نمره‌دهی → `evals.score` — کنارِ خروجیِ موتورِ آفلاین روی دقیقاً همان نمونه‌ها.

ویژگی‌ها (قانون ۱ و ۵):
- **ضدِ خطای بقاء (No survivorship bias):** همه‌ی نمونه‌های هدف در مخرجِ نمره می‌آیند؛
  نمونه‌ی شکست‌خورده با مقدارِ نامعتبر جریمه می‌شود تا روی برچسب‌های `null` امتیازِ مفت نگیرد.
- **امتناعِ آگاهانه (`extraction_successful=false`) ≠ شکست:** اگر مدل با JSONِ سالم
  گفت «پست محصولی ندارد»، به‌عنوانِ abstention با `category=None` نمره‌دهی می‌شود.
- **ازسرگیری‌پذیر:** کشِ `out/vlm-predictions.json` پس از هر نمونه ذخیره می‌شود؛
  نمونه‌های `failed` در اجرای بعدی خودکار retry می‌شوند.
- **تله‌متری و گزارشِ منتقدِ بی‌رحم:** p50/p95 تأخیر، مصرف توکن، نرخ `<think>`،
  و فهرستِ دقیقِ پیروزی‌ها/شکست‌های VLM در برابر موتور آفلاین در `vlm-report.md`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from peyja.extract.catalog import canonical_brand
from peyja.extract.pipeline import (
    VLM_RETRY_PROMPT,
    VLM_SYSTEM_PROMPT,
    ExtractionPipeline,
    _defensive_parse,
    format_vlm_retry_reason,
    hybrid_fuse_dict,
)
from peyja.extract.schema import SafeProductExtraction

_SCHEMA_JSON = json.dumps(
    SafeProductExtraction.model_json_schema(), ensure_ascii=False, separators=(",", ":")
)
_FAILED_SENTINEL_CAT = "__VLM_FAILED__"
_FAILED_SENTINEL_PRICE = -1


@dataclass
class VlmOutcome:
    """نتیجه‌ی استخراج یک نمونه با تله‌متری."""

    status: str  # "ok" | "abstained" | "failed"
    extraction: SafeProductExtraction | None = None
    error: str | None = None
    latency_ms: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    attempts: int = 0
    had_thinking: bool = False


def _to_pred(sample_id: str, r: SafeProductExtraction) -> dict[str, Any]:
    """نگاشتِ خروجیِ مغز به قالبِ نمره‌دهیِ `evals.score`."""
    if not r.extraction_successful:
        return {
            "id": sample_id,
            "price_toman": None,
            "old_price_toman": None,
            "category": None,
            "product_name": None,
            "brand": None,
            "colors": [],
            "shades": [],
            "sizes": [],
            "stock_state": "unknown",
            "confidence": 0.0,
            "method": "vlm",
            "abstained": True,
            "failure_reason": r.failure_reason,
            "products": [],
        }

    # نگاشت چندمحصوله ← اگر سطح بالا خالی ماند، از products استنتاج کن تا نمره‌ی دسته/برند نسوزد
    derived_cat = r.category
    if derived_cat is None and r.products:
        cats = [p.category for p in r.products if p.category]
        if cats:
            derived_cat = Counter(cats).most_common(1)[0][0]
    derived_brand = r.brand
    if derived_brand is None and r.products:
        derived_brand = next((p.brand for p in r.products if p.brand), None)
    derived_brand = canonical_brand(derived_brand) or derived_brand
    first_prod_name = next((p.name_fa for p in r.products if p.name_fa), None)
    derived_name = r.product_name or (first_prod_name if r.products else None) or r.title_fa
    derived_price = r.price_toman
    if derived_price is None and r.products:
        derived_price = next((p.price_toman for p in r.products if p.price_toman is not None), None)
    derived_old_price = r.old_price_toman
    if derived_old_price is None and r.products:
        derived_old_price = next(
            (p.old_price_toman for p in r.products if p.old_price_toman is not None), None
        )

    colors = list(dict.fromkeys([*r.colors, *(c for p in r.products for c in (p.colors or []))]))
    shades = list(dict.fromkeys([*r.shades, *(s for p in r.products for s in (p.shades or []))]))
    sizes = list(dict.fromkeys([*r.sizes, *(sz for p in r.products for sz in (p.sizes or []))]))
    for vol in [r.volume_ml, *(p.volume_ml for p in r.products)]:
        if vol is not None:
            v_str = str(int(vol)) if float(vol).is_integer() else str(vol)
            if v_str not in sizes:
                sizes.append(v_str)

    return {
        "id": sample_id,
        "price_toman": derived_price,
        "old_price_toman": derived_old_price,
        "category": derived_cat,
        "product_name": derived_name,
        "brand": derived_brand,
        "colors": colors,
        "shades": shades,
        "sizes": sizes,
        "stock_state": r.stock_state,
        "confidence": r.confidence,
        "method": "vlm",
        "abstained": False,
        "products": [
            {
                "product_name": p.name_fa,
                "brand": canonical_brand(p.brand) or p.brand,
                "category": p.category,
                "price_toman": p.price_toman,
                "colors": p.colors,
                "shades": p.shades,
                "sizes": p.sizes,
                "stock_state": p.stock_state,
            }
            for p in r.products
        ],
    }


_REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_media_path(raw: str | Path) -> Path:
    p = Path(raw)
    if p.is_file() or p.is_absolute():
        return p
    cand = _REPO_ROOT / p
    return cand if cand.is_file() else p


def _sample_image_paths(sample: dict[str, Any], *, max_images: int = 16) -> list[Path]:
    """جمع‌آوری همه‌ی اسلایدهای کاروسل، فریم‌های کلیدی ویدیو و تصویر کاور بدون تکرار."""
    raw_list: list[Any] = []
    for key in ("image_paths", "keyframes", "image_path"):
        val = sample.get(key)
        if not val:
            continue
        if isinstance(val, (str, Path)):
            raw_list.append(val)
        else:
            raw_list.extend(val)
    out: list[Path] = []
    seen: set[Path] = set()
    for item in raw_list:
        p = _resolve_media_path(item)
        if p in seen:
            continue
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and p.is_file():
            try:
                if p.stat().st_size <= 8 * 1024 * 1024:
                    seen.add(p)
                    out.append(p)
            except OSError:
                continue
    if len(out) <= max_images:
        return out
    if max_images <= 1:
        return out[:max_images]
    # نمونه‌برداری متوازن از ابتدا تا انتها تا اسلایدهای پایانی آلبوم‌های بزرگ از دست نروند
    idxs = sorted({round(i * (len(out) - 1) / (max_images - 1)) for i in range(max_images)})
    return [out[i] for i in idxs]


def _count_expected_and_found_images(sample: dict[str, Any]) -> tuple[int, int]:
    """تعداد مسیرهای تصویر اشاره‌شده در نمونه در برابر تعداد فایل‌های واقعی موجود روی دیسک."""
    raw_refs: list[str] = []
    seen_refs: set[str] = set()
    for key in ("image_paths", "keyframes", "image_path"):
        val = sample.get(key)
        if not val:
            continue
        items = [val] if isinstance(val, (str, Path)) else list(val)
        for it in items:
            s = str(it or "").strip()
            if s and s not in seen_refs:
                seen_refs.add(s)
                raw_refs.append(s)
    found = sum(1 for s in raw_refs if _resolve_media_path(s).is_file())
    return len(raw_refs), found


def _encode_image_for_vlm(img: Path, max_edge_px: int = 1024) -> tuple[str, str]:
    """فشرده‌سازی هوشمند تصویر تا ۱۰۲۴px تا کاروسل‌های چنداسلایده و فریم‌های ویدیو سبک بمانند."""
    import io

    try:
        from PIL import Image

        with Image.open(img) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > max_edge_px:
                rgb.thumbnail((max_edge_px, max_edge_px))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=82, optimize=True)
        return "jpeg", base64.b64encode(buf.getvalue()).decode()
    except Exception:
        ext = img.suffix.lstrip(".").lower() or "jpg"
        mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp"}.get(ext, "jpeg")
        return mime, base64.b64encode(img.read_bytes()).decode()


async def vlm_extract_detailed(
    provider: Any,
    caption: str,
    *,
    image_paths: list[Path] | None = None,
    video_transcript: str | None = None,
    few_shot_examples: list[dict[str, Any]] | None = None,
) -> VlmOutcome:
    """استخراج یک کپشن (+ همه‌ی اسلایدها/فریم‌های کلیدی + رونوشت ویدیو + few-shot پویا)."""
    transcript_block = f"\n\nرونوشت گفتار ویدیو:\n{video_transcript}" if video_transcript else ""
    slide_note = (
        f"\n(تعداد تصاویر پیوست‌شده — کاور/اسلایدهای کاروسل/فریم‌های ویدیو: {len(image_paths)})"
        if image_paths
        else ""
    )
    examples_block = ""
    if few_shot_examples:
        ex_lines = []
        for ex in few_shot_examples[:2]:
            truth_json = json.dumps(ex.get("truth") or {}, ensure_ascii=False)
            ex_lines.append(
                f"- کپشن نمونه: {str(ex.get('caption_text') or '')[:160]}\n  خروجی تاییدشده: {truth_json}"
            )
        examples_block = "\n\nنمونه‌های مشابه تاییدشده (فقط برای الگوگیری ساختاری):\n" + "\n".join(
            ex_lines
        )
    user_prompt = (
        f"اسکیمای JSON:\n{_SCHEMA_JSON}{slide_note}{examples_block}\n\n"
        f"کپشن:\n{caption or '(بدون کپشن)'}{transcript_block}"
    )
    user_content: str | list[dict[str, Any]] = user_prompt
    if image_paths:
        edge_px = 896 if len(image_paths) > 8 else 1024
        parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for img in image_paths:
            mime, b64 = _encode_image_for_vlm(img, max_edge_px=edge_px)
            parts.append(
                {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b64}"}}
            )
        user_content = parts

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": VLM_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
    used_vision = bool(image_paths)
    t0 = time.perf_counter()
    prompt_toks = 0
    comp_toks = 0
    has_toks = False
    had_thinking = False
    last_err = ""

    for attempt in range(1, 4):
        try:
            if hasattr(provider, "chat_detailed"):
                res = await provider.chat_detailed(messages, temperature=0)
                text = res.content
                had_thinking = had_thinking or res.had_thinking
                if res.prompt_tokens is not None:
                    prompt_toks += res.prompt_tokens
                    has_toks = True
                if res.completion_tokens is not None:
                    comp_toks += res.completion_tokens
                    has_toks = True
            else:
                text = await provider.chat(messages, temperature=0)
                if "<think>" in text.lower():
                    had_thinking = True
        except Exception as e:
            if used_vision:
                used_vision = False
                messages = [
                    {"role": "system", "content": VLM_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ]
                continue
            return VlmOutcome(
                status="failed",
                error=f"{type(e).__name__}: {e}",
                latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                prompt_tokens=prompt_toks if has_toks else None,
                completion_tokens=comp_toks if has_toks else None,
                attempts=attempt,
                had_thinking=had_thinking,
            )
        try:
            parsed = _defensive_parse(text)
            result = SafeProductExtraction.model_validate(parsed)
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:280]}"
            messages.append(
                {
                    "role": "user",
                    "content": VLM_RETRY_PROMPT.format(reason=format_vlm_retry_reason(e)),
                }
            )
            continue

        elapsed = round((time.perf_counter() - t0) * 1000, 1)
        status = "ok" if result.extraction_successful else "abstained"
        return VlmOutcome(
            status=status,
            extraction=result,
            latency_ms=elapsed,
            prompt_tokens=prompt_toks if has_toks else None,
            completion_tokens=comp_toks if has_toks else None,
            attempts=attempt,
            had_thinking=had_thinking,
        )

    return VlmOutcome(
        status="failed",
        error=last_err or "خروجی پس از ۳ تلاش معتبر نشد",
        latency_ms=round((time.perf_counter() - t0) * 1000, 1),
        prompt_tokens=prompt_toks if has_toks else None,
        completion_tokens=comp_toks if has_toks else None,
        attempts=3,
        had_thinking=had_thinking,
    )


async def vlm_extract(provider: Any, caption: str) -> SafeProductExtraction | None:
    """استخراجِ یک کپشن با مغز — سازگار با رابط قبلی."""
    out = await vlm_extract_detailed(provider, caption)
    if out.status == "ok":
        return out.extraction
    return None


def _compute_offline_preds(samples: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    preds: dict[str, dict[str, Any]] = {}
    for s in samples:
        sid = str(s["id"])
        cap = s.get("caption") or ""
        r = ExtractionPipeline.extract_signals_fa(cap)
        r["products"] = ExtractionPipeline.extract_multi_fa(cap)
        r["is_multi_product"] = len(r["products"]) > 1 or ExtractionPipeline.is_multi_caption(cap)
        preds[sid] = {"id": sid, **r}
    return preds


def _compute_hybrid_preds(
    samples: list[dict[str, Any]],
    vlm_preds: dict[str, dict[str, Any]],
    offline_preds: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """ترکیبِ تولیدیِ Regex قطعی + VLM معنایی (مشترک با `process_raw_item`)."""
    return {
        str(s["id"]): hybrid_fuse_dict(
            s.get("caption") or "",
            offline_preds.get(str(s["id"]), {}),
            vlm_preds.get(str(s["id"])),
        )
        for s in samples
    }


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, round((len(s) - 1) * p)))
    return round(s[idx], 1)


def _cat_ok(sample: dict[str, Any], pred: dict[str, Any]) -> bool:
    gold_cats = sample.get("categories") or ([sample["category"]] if sample.get("category") else [])
    p_cat = pred.get("category") or None
    return (p_cat in gold_cats) if gold_cats else (p_cat is None)


def _head_to_head(
    todo: list[dict[str, Any]],
    vlm_preds: dict[str, dict[str, Any]],
    offline_preds: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """مقایسه‌ی نقطه‌به‌نقطه: کجا VLM برد، کجا باخت، کجا هر دو خطا دادند."""
    from peyja.evals import price_within_tolerance

    vlm_wins: list[dict[str, Any]] = []
    offline_wins: list[dict[str, Any]] = []
    both_wrong: list[dict[str, Any]] = []

    for s in todo:
        sid = str(s["id"])
        vp = vlm_preds.get(sid, {})
        op = offline_preds.get(sid, {})
        v_ok = _cat_ok(s, vp) and price_within_tolerance(
            s.get("price_toman"), vp.get("price_toman")
        )
        o_ok = _cat_ok(s, op) and price_within_tolerance(
            s.get("price_toman"), op.get("price_toman")
        )
        row = {
            "id": sid,
            "gold_cat": s.get("categories") or s.get("category"),
            "gold_price": s.get("price_toman"),
            "offline_cat": op.get("category"),
            "offline_price": op.get("price_toman"),
            "vlm_cat": vp.get("category"),
            "vlm_price": vp.get("price_toman"),
            "abstained": bool(vp.get("abstained")),
            "caption": (s.get("caption") or "").replace("\n", " ")[:90],
        }
        if v_ok == o_ok:
            if not v_ok:
                both_wrong.append(row)
            continue
        if v_ok:
            vlm_wins.append(row)
        else:
            offline_wins.append(row)
    return {"vlm_wins": vlm_wins, "offline_wins": offline_wins, "both_wrong": both_wrong}


def _multi_product_stats(sample: dict[str, Any], pred: dict[str, Any]) -> tuple[int, int, int]:
    """بررسی دقیقِ تعداد تطابقِ محصولاتِ چندمحصوله (`matched_gold, total_gold, total_pred`)."""
    from peyja.evals import _product_match

    g_prods = sample.get("products") or []
    p_prods = pred.get("products") or []
    if not g_prods:
        return 0, 0, len(p_prods)
    distinct_brands = {str(g.get("brand") or "").strip().lower() for g in g_prods if g.get("brand")}
    same_brand_pack = len(distinct_brands) <= 1 and len(g_prods) >= 2
    used_p: set[int] = set()
    found = 0
    for g in g_prods:
        for pi, p in enumerate(p_prods):
            if pi in used_p:
                continue
            if _product_match(g, p, strict_multi=same_brand_pack):
                found += 1
                used_p.add(pi)
                break
    return found, len(g_prods), len(p_prods)


def _hybrid_regressions(
    todo: list[dict[str, Any]],
    hybrid_preds: dict[str, dict[str, Any]],
    offline_preds: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """پیدا کردن نمونه‌هایی که آفلاین درست بوده ولی ترکیب hybrid خراب کرده است (قانون ۵)."""
    from peyja.evals import _product_match, price_within_tolerance

    regs: list[dict[str, Any]] = []
    for s in todo:
        sid = str(s["id"])
        hp = hybrid_preds.get(sid, {})
        op = offline_preds.get(sid, {})
        reasons: list[str] = []
        if _cat_ok(s, op) and not _cat_ok(s, hp):
            reasons.append(f"cat:{op.get('category')}->{hp.get('category')}")
        if price_within_tolerance(s.get("price_toman"), op.get("price_toman")) and not (
            price_within_tolerance(s.get("price_toman"), hp.get("price_toman"))
        ):
            reasons.append(f"price:{op.get('price_toman')}->{hp.get('price_toman')}")
        if s.get("product_name"):
            g_n = {"name": s["product_name"], "brand": None}
            if _product_match(g_n, op) and not _product_match(g_n, hp):
                reasons.append(f"name:{op.get('product_name')}->{hp.get('product_name')}")
        if s.get("brand"):
            g_b = {"name": None, "brand": s["brand"]}
            if _product_match(g_b, op) and not _product_match(g_b, hp):
                reasons.append(f"brand:{op.get('brand')}->{hp.get('brand')}")
        if s.get("products"):
            o_found, _g_tot, o_tot = _multi_product_stats(s, op)
            h_found, _g_tot2, h_tot = _multi_product_stats(s, hp)
            if h_found < o_found:
                reasons.append(f"products_recall:{o_found}->{h_found}")
            elif o_found > 0 and h_found == o_found and h_tot > o_tot:
                reasons.append(f"products_precision:{o_found}/{o_tot}->{h_found}/{h_tot}")
        if reasons:
            regs.append({"id": sid, "reasons": reasons})
    return regs


async def run_vlm_benchmark(
    samples: list[dict[str, Any]],
    out_path: Path,
    provider: Any,
    fresh: bool = False,
    limit: int = 0,
    concurrency: int = 1,
    report_path: Path | None = None,
    on_progress: Callable[[int, int, str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """بنچ‌مارکِ کامل — نتیجه + تله‌متری + مقایسه‌ی هم‌ارز با موتور آفلاین."""
    from peyja.evals import score

    health = await provider.health() if hasattr(provider, "health") else {"ok": True}
    if not health.get("ok", False):
        return {"ok": False, "error": f"مغزِ هوشمند در دسترس نیست: {health.get('error')}"}

    cache: dict[str, dict[str, Any]] = {}
    if out_path.exists() and not fresh:
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            for p in loaded:
                if isinstance(p, dict) and p.get("id") and not p.get("failed"):
                    cache[str(p["id"])] = p
        except (json.JSONDecodeError, OSError):
            cache = {}

    todo = samples[:limit] if limit > 0 else samples
    total = len(todo)
    t_bench = time.perf_counter()
    done_count = sum(1 for s in todo if str(s.get("id")) in cache)
    sem = asyncio.Semaphore(max(1, concurrency))
    lock = asyncio.Lock()

    samples_expecting_images = 0
    samples_with_images_attached = 0
    images_referenced_total = 0
    images_attached_total = 0
    for s in todo:
        exp_n, fnd_n = _count_expected_and_found_images(s)
        if exp_n > 0:
            samples_expecting_images += 1
            images_referenced_total += exp_n
            if fnd_n > 0:
                samples_with_images_attached += 1
                images_attached_total += len(_sample_image_paths(s))

    def _flush_cache() -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(list(cache.values()), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    async def _run_one(sample: dict[str, Any]) -> None:
        nonlocal done_count
        sid = str(sample.get("id"))
        if sid in cache:
            return
        imgs = _sample_image_paths(sample)
        async with sem:
            outcome = await vlm_extract_detailed(
                provider,
                sample.get("caption") or "",
                image_paths=imgs,
                video_transcript=sample.get("video_transcript"),
            )
        if outcome.status == "failed" or outcome.extraction is None:
            entry: dict[str, Any] = {
                "id": sid,
                "method": "vlm",
                "failed": True,
                "error": outcome.error,
                "latency_ms": outcome.latency_ms,
                "attempts": outcome.attempts,
                "had_thinking": outcome.had_thinking,
                "images_attached": len(imgs),
            }
        else:
            entry = _to_pred(sid, outcome.extraction)
            entry["latency_ms"] = outcome.latency_ms
            entry["attempts"] = outcome.attempts
            entry["had_thinking"] = outcome.had_thinking
            entry["images_attached"] = len(imgs)
            if outcome.prompt_tokens is not None:
                entry["prompt_tokens"] = outcome.prompt_tokens
            if outcome.completion_tokens is not None:
                entry["completion_tokens"] = outcome.completion_tokens

        async with lock:
            cache[sid] = entry
            done_count += 1
            _flush_cache()
            if on_progress is not None:
                on_progress(done_count, total, sid, entry)

    await asyncio.gather(*(_run_one(s) for s in todo))

    todo_entries = [cache[str(s["id"])] for s in todo if str(s["id"]) in cache]
    failed_entries = [e for e in todo_entries if e.get("failed")]
    abstained_entries = [e for e in todo_entries if not e.get("failed") and e.get("abstained")]
    valid_entries = [e for e in todo_entries if not e.get("failed")]

    # ضدِ survivorship bias: برای نمونه‌های failed از sentinel خطادار استفاده می‌کنیم
    eval_preds: dict[str, dict[str, Any]] = {}
    for s in todo:
        sid = str(s["id"])
        e = cache.get(sid, {"failed": True})
        if e.get("failed"):
            eval_preds[sid] = {
                "id": sid,
                "category": _FAILED_SENTINEL_CAT,
                "price_toman": _FAILED_SENTINEL_PRICE,
                "products": [],
            }
        else:
            eval_preds[sid] = e

    full_score = score(todo, eval_preds) if todo else {}
    valid_preds = {str(e["id"]): e for e in valid_entries}
    valid_samples = [s for s in todo if str(s["id"]) in valid_preds]
    valid_score = score(valid_samples, valid_preds) if valid_samples and failed_entries else None

    offline_preds = _compute_offline_preds(todo)
    offline_score = score(todo, offline_preds) if todo else {}
    hybrid_preds = _compute_hybrid_preds(todo, eval_preds, offline_preds)
    hybrid_score = score(todo, hybrid_preds) if todo else {}

    latencies = [float(e["latency_ms"]) for e in todo_entries if e.get("latency_ms") is not None]
    prompt_toks = sum(int(e.get("prompt_tokens") or 0) for e in todo_entries)
    comp_toks = sum(int(e.get("completion_tokens") or 0) for e in todo_entries)
    think_calls = sum(1 for e in todo_entries if e.get("had_thinking"))
    images_missing_total = max(0, images_referenced_total - images_attached_total)
    mm_warning = None
    if samples_expecting_images > 0 and samples_with_images_attached == 0:
        mm_warning = (
            f"هشدار چندوجهی: هیچ‌یک از {images_referenced_total} فایل تصویر روی دیسک یافت نشد؛ "
            "این اجرا فقط روی متن (بدون تصویر) انجام شده است!"
        )
    elif images_missing_total > 0:
        mm_warning = f"هشدار چندوجهی: {images_missing_total} از {images_referenced_total} فایل تصویر روی دیسک یافت نشد."

    telemetry = {
        "total_s": round(time.perf_counter() - t_bench, 2),
        "p50_ms": _percentile(latencies, 0.50),
        "p95_ms": _percentile(latencies, 0.95),
        "mean_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "prompt_tokens": prompt_toks or None,
        "completion_tokens": comp_toks or None,
        "thinking_calls": think_calls,
    }
    multimodal = {
        "samples_expecting_images": samples_expecting_images,
        "samples_with_images_attached": samples_with_images_attached,
        "images_referenced": images_referenced_total,
        "images_attached": images_attached_total,
        "images_missing": images_missing_total,
        "warning": mm_warning,
    }
    diffs = _head_to_head(todo, eval_preds, offline_preds)
    hyb_regs = _hybrid_regressions(todo, hybrid_preds, offline_preds)
    target_report = report_path or (out_path.parent / "vlm-report.md")

    report = {
        "ok": True,
        "n_total": total,
        "n_scored": len(valid_entries),
        "n_abstained": len(abstained_entries),
        "n_failed": len(failed_entries),
        "coverage": round(len(valid_entries) / total, 4) if total else 0.0,
        "health": health,
        "telemetry": telemetry,
        "multimodal": multimodal,
        "vlm_score": full_score,
        "vlm_valid_only_score": valid_score,
        "comparison": {"offline": offline_score, "hybrid": hybrid_score},
        "head_to_head": {
            "vlm_wins": len(diffs["vlm_wins"]),
            "offline_wins": len(diffs["offline_wins"]),
            "both_wrong": len(diffs["both_wrong"]),
            "hybrid_regressions": len(hyb_regs),
        },
        "hybrid_regressions": hyb_regs,
        "out": str(out_path),
        "report_path": str(target_report),
    }
    _write_report_md(report, diffs, failed_entries, target_report)
    if report_path is None and out_path.name != "vlm-predictions.json":
        _write_report_md(report, diffs, failed_entries, out_path.with_suffix(".md"))
    return report


def _write_report_md(
    report: dict[str, Any],
    diffs: dict[str, list[dict[str, Any]]],
    failed_entries: list[dict[str, Any]],
    rp: Path,
) -> None:
    v = report.get("vlm_score") or {}
    comp = report.get("comparison") or {}
    o = comp.get("offline") or {}
    h = comp.get("hybrid") or {}
    t = report.get("telemetry") or {}
    mm = report.get("multimodal") or {}
    health = report.get("health") or {}
    models = ", ".join(health.get("models") or []) or "—"

    lines = [
        "# گزارشِ بنچ‌مارکِ مغزِ هوشمند (VLM — Qwen محلی)",
        "",
        f"- مدل‌های دیده‌شده روی سرور: `{models}`",
        f"- کل نمونه‌ها: **{report.get('n_total')}** · معتبر: **{report.get('n_scored')}** "
        f"(امتناعِ آگاهانه: {report.get('n_abstained')}) · شکستِ فنی: **{report.get('n_failed')}** "
        f"· پوشش: **{report.get('coverage', 0):.0%}**",
        f"- تأخیر: p50={t.get('p50_ms') or '—'}ms · p95={t.get('p95_ms') or '—'}ms · "
        f"کل اجرا={t.get('total_s') or '—'}s · فراخوانیِ با `<think>`: {t.get('thinking_calls', 0)}",
    ]
    if mm.get("samples_expecting_images"):
        lines.append(
            f"- پوشش چندوجهی (تصویر): {mm.get('samples_with_images_attached', 0)}/{mm.get('samples_expecting_images')} "
            f"نمونه ({mm.get('images_attached', 0)}/{mm.get('images_referenced', 0)} فایل پیوست شد)"
        )
    if mm.get("warning"):
        lines.append(f"- ⚠️ **{mm['warning']}**")
    if t.get("prompt_tokens") or t.get("completion_tokens"):
        lines.append(
            f"- مصرف توکن: ورودی={t.get('prompt_tokens')} · خروجی={t.get('completion_tokens')}"
        )
    lines += [
        "",
        "| معیار | موتورِ آفلاین (regex) | مغزِ VLM خالص | پایپ‌لاین ترکیبی (Regex + VLM) |",
        "|---|---|---|---|",
    ]
    for key, label in [
        ("price_within_2pct", "قیمت (±۲٪)"),
        ("category_accuracy", "دسته"),
        ("attribute_accuracy", "ویژگی"),
        ("product_recall", "بازیابیِ محصولات"),
        ("product_precision", "دقتِ تکه‌ها"),
        ("name_accuracy", "نامِ محصول"),
        ("brand_accuracy", "برند"),
    ]:
        ov = o.get(key)
        vv = v.get(key)
        hv = h.get(key)
        fmt = lambda x: "—" if x is None else f"{x:.0%}"  # noqa: E731
        lines.append(f"| {label} | {fmt(ov)} | {fmt(vv)} | {fmt(hv)} |")

    if v.get("test_only"):
        vt = v["test_only"]
        ot = o.get("test_only") or {}
        ht = h.get("test_only") or {}
        lines += [
            "",
            "## نمره‌ی رسمی (Holdout / `split=test` — قانون ۵)",
            f"- قیمت: آفلاین={ot.get('price_within_2pct', 0):.0%} · VLM={vt.get('price_within_2pct', 0):.0%} · ترکیبی={ht.get('price_within_2pct', 0):.0%}",
            f"- دسته: آفلاین={ot.get('category_accuracy', 0):.0%} · VLM={vt.get('category_accuracy', 0):.0%} · ترکیبی={ht.get('category_accuracy', 0):.0%}",
            f"- ویژگی: آفلاین={ot.get('attribute_accuracy', 0):.0%} · VLM={vt.get('attribute_accuracy', 0):.0%} · ترکیبی={ht.get('attribute_accuracy', 0):.0%}",
        ]

    lines += ["", "## مقایسه‌ی نقطه‌به‌نقطه (منتقدِ بی‌رحم)"]
    for title, key in [
        ("پیروزی‌های VLM بر آفلاین", "vlm_wins"),
        ("خطاهای VLM که آفلاین درست زده", "offline_wins"),
        ("خطای مشترک هر دو", "both_wrong"),
    ]:
        rows = diffs.get(key) or []
        lines.append(f"### {title} ({len(rows)})")
        if not rows:
            lines.append("- موردی نبود")
        else:
            for r in rows:
                tag = " [امتناع]" if r.get("abstained") else ""
                lines.append(
                    f"- `{r['id']}`{tag} · طلا={r['gold_cat']}/{r['gold_price']} · "
                    f"آفلاین={r['offline_cat']}/{r['offline_price']} · "
                    f"VLM={r['vlm_cat']}/{r['vlm_price']} · «{r['caption']}»"
                )

    hyb_regs = report.get("hybrid_regressions") or []
    if hyb_regs:
        lines += ["", f"### افت‌های ترکیب ترکیبی نسبت به آفلاین ({len(hyb_regs)})"]
        for hr in hyb_regs:
            lines.append(f"- `{hr.get('id')}`: {', '.join(hr.get('reasons') or [])}")

    if failed_entries:
        lines += ["", f"## شکست‌های فنی / پارس ({len(failed_entries)})"]
        for fe in failed_entries:
            lines.append(f"- `{fe.get('id')}`: {fe.get('error')}")

    lines += [
        "",
        "> نکته‌ی قانون ۵: `samples.json` و `batch2` روی **dev** هستند؛ نمره‌ی رسمی روی هولدآوتِ دیده‌نشده (`Batch-3` / `Batch-4`) قفل است.",
        "",
    ]
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text("\n".join(lines), encoding="utf-8")
