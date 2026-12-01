"""کلاینتِ یکپارچه‌ی LLM/VLM — «مغزِ هوشمندِ» پیجا.

قرارداد: هر endpointِ سازگار با OpenAI (`{base_url}/chat/completions`) —
vLLM / SGLang / LiteLLM / one-api / BoxAPI. مغزِ اصلی: مدلِ محلیِ **Qwen**
روی سرورِ خودمان (`qwen-local` — رایگان، داخلی، بدون وابستگیِ بیرونی)؛
BoxAPI AI = پشتیبان.

اصولِ مهندسی (قانون ۱):
- timeout سخت + retry با backoff نمایی برای 408/429/5xx/قطعی شبکه + احترام به Retry-After
- ضدِ تله‌ی پراکسی/WireGuard: برای IPهای داخلی/محلی `trust_env=False` تا HTTP_PROXY
  سیستمی ترافیکِ تونلِ WireGuard را نرباید
- خروجیِ JSONِ مقاومِ مدل‌های تفکرمحور (`<think>...</think>` در Qwen3.6): پاک‌سازیِ
  بلاکِ تفکر، حصارِ کد، متنِ حاشیه و جست‌وجوی شیءِ متوازن با `JSONDecoder.raw_decode`
- **شکستِ مغز ≠ شکستِ خطِ استخراج**: LlmError بالا می‌آید و pipeline با مسیرِ
  regex ادامه می‌دهد (fault isolation)
- تصویر: data URI داخلی (بدونِ URL منقضی‌شونده) — برای مدل‌های vision
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import os
import re
import socket
import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

import httpx

from peyja.config import get_settings


class LlmError(RuntimeError):
    """خطای غیرقابل‌بازگشتِ لایه‌ی مغز (پس از همه‌ی retryها)."""


@dataclass
class ChatResult:
    """پاسخِ غنیِ مدل به همراه تله‌متریِ زمان، توکن و تفکر."""

    content: str
    latency_ms: float = 0.0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    had_thinking: bool = False


@runtime_checkable
class AiProvider(Protocol):
    """قراردادِ حداقلیِ مغزِ هوشمند — هر provider باید این را رعایت کند."""

    async def chat(
        self, messages: list[dict[str, Any]], model: str | None = None, **kwargs: Any
    ) -> str: ...

    async def extract_from_image(
        self, image_path: str | Path, prompt: str, model: str | None = None
    ) -> str: ...


_THINK_CLOSED_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCED_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9_-]+)?\s*([\s\S]*?)```")


def _has_think_trace(text: str) -> bool:
    low = text.lower()
    return "<think>" in low or "</think>" in low


def _extract_balanced_dicts(text: str) -> list[dict[str, Any]]:
    """استخراجِ همه‌ی شیءهای JSONِ متوازنِ معتبر از داخل متن/حاشیه."""
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    idx = 0
    n = len(text)
    while idx < n:
        pos = text.find("{", idx)
        if pos == -1:
            break
        try:
            obj, end = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            idx = pos + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        idx = max(end, pos + 1)
    return found


def parse_json_loose(text: str) -> dict[str, Any]:
    """JSONِ مقاوم: حذف `<think>...</think>`، حصارِ کد، متنِ اضافه، شیءِ متوازن.

    مهم برای مدل‌های خانواده Qwen3/3.6: این مدل‌ها پیش از پاسخِ نهایی ممکن است
    بخش `<think>...</think>` تولید کنند که خودش حاوی `{...}` است — روشِ ساده‌ی
    `find("{")..rfind("}")` آنجا می‌شکند، ولی اینجا ابتدا `<think>` حذف می‌شود و
    سپس با `JSONDecoder.raw_decode` شیءِ معتبر پیدا می‌شود.
    """
    raw = text.strip()
    if not raw:
        raise ValueError("پاسخِ مدل خالی بود")

    had_unclosed_think = "<think>" in raw.lower() and "</think>" not in raw.lower()
    cleaned = _THINK_CLOSED_RE.sub("", raw).strip()
    # اگر فقط </think> در متن مانده (پیشوندِ تفکر بدون <think> باز)، پس از آخرین </think> را بردار
    if "</think>" in cleaned.lower():
        last_end = cleaned.lower().rfind("</think>")
        cleaned = cleaned[last_end + len("</think>") :].strip()

    candidates: list[dict[str, Any]] = []
    # ۱. بلاک‌های fenced (ممکن است چند بلاک در متن باشد)
    for m in _FENCED_BLOCK_RE.finditer(cleaned):
        inner = m.group(1).strip()
        try:
            obj = json.loads(inner)
            if isinstance(obj, dict):
                candidates.append(obj)
        except json.JSONDecodeError:
            candidates.extend(_extract_balanced_dicts(inner))

    # ۲. مستقیم کلِ متنِ پاک‌شده (یا بخش‌به‌بخشِ شیءهای متوازن)
    if not candidates:
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                candidates.append(obj)
            else:
                raise ValueError(f"JSON خروجی شیء نیست: {type(obj).__name__}")
        except json.JSONDecodeError:
            candidates.extend(_extract_balanced_dicts(cleaned))

    if not candidates:
        if had_unclosed_think:
            raise ValueError(
                "پاسخِ مدل وسطِ <think> قطع شد و به JSON نرسید — max_tokens را افزایش دهید یا --no-think بزنید"
            )
        raise ValueError(f"شیءِ JSONِ معتبری در پاسخ پیدا نشد: {cleaned[:160]}")

    for c in reversed(candidates):
        if "extraction_successful" in c:
            return c
    return candidates[-1]


_parse_json_loose = parse_json_loose  # سازگاری با ایمپورت‌های داخلیِ قبلی


def _is_private_or_local_url(base_url: str) -> bool:
    """تشخیصِ آدرسِ محلی/شبکه‌ی خصوصی (مثل WireGuard LAN) برای دورزدنِ HTTP_PROXY."""
    try:
        host = (urlparse(base_url).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def _retry_delay(resp: httpx.Response, attempt: int) -> float:
    """تأخیرِ هوشمند: Retry-After اگر باشد، وگرنه backoff نمایی (سقف ۱۰ ثانیه)."""
    ra = resp.headers.get("Retry-After")
    if ra:
        try:
            return min(float(ra), 10.0)
        except ValueError:
            pass
    return min(0.5 * (2**attempt), 10.0)


class OpenAICompatProvider:
    """کلاینتِ هر سرویسِ سازگار با OpenAI — مغزِ هوشمندِ قابلِ تعویض."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: float = 120.0,
        max_retries: int = 3,
        json_mode: bool = False,
        max_tokens: int | None = None,
        enable_thinking: bool | None = None,
        trust_env: bool | None = None,
        verify_ssl: bool = True,
        extra_headers: dict[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._max_retries = max(1, max_retries)
        self._json_mode = json_mode
        self._max_tokens = max_tokens if (max_tokens and max_tokens > 0) else None
        self._enable_thinking = enable_thinking
        self._verify_ssl = verify_ssl
        self._extra_headers = {str(k): str(v) for k, v in (extra_headers or {}).items()}
        effective_trust_env = (
            (not _is_private_or_local_url(self._base_url)) if trust_env is None else trust_env
        )
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            trust_env=effective_trust_env,
            verify=verify_ssl,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ── سلامت ────────────────────────────────────────────────────────────
    async def health(self) -> dict[str, Any]:
        """GET /models — پیش‌آزمونِ سریع (حداکثر ۱۲ ثانیه + ۱ بازتلاش روی timeout) برای doctor و بنچ‌مارک."""
        t0 = time.perf_counter()
        probe_timeout = min(float(self._timeout), 12.0)
        for attempt in range(2):
            try:
                resp = await self._client.get(
                    f"{self._base_url}/models", headers=self._headers(), timeout=probe_timeout
                )
                resp.raise_for_status()
                data = resp.json()
                raw_list = data.get("data", []) if isinstance(data, dict) else data
                ids = [str(m.get("id")) for m in raw_list if isinstance(m, dict) and m.get("id")]
                return {
                    "ok": True,
                    "models": ids,
                    "count": len(ids),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                }
            except httpx.TimeoutException as e:
                if attempt == 0:
                    await asyncio.sleep(0.35)
                    continue
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": False, "error": "health probe failed"}

    # ── گفت‌وگو ───────────────────────────────────────────────────────────
    async def chat_detailed(
        self, messages: list[dict[str, Any]], model: str | None = None, **kwargs: Any
    ) -> ChatResult:
        """ارسالِ پیام و بازگرداندنِ پاسخ همراه با متادیتای زمان و توکن."""
        payload: dict[str, Any] = {
            "model": model or self._model,
            "messages": messages,
            **kwargs,
        }
        if self._max_tokens is not None and "max_tokens" not in payload:
            payload["max_tokens"] = self._max_tokens
        if self._json_mode and "response_format" not in payload:
            payload["response_format"] = {"type": "json_object"}
        if self._enable_thinking is not None and "chat_template_kwargs" not in payload:
            payload["chat_template_kwargs"] = {"enable_thinking": self._enable_thinking}

        t0 = time.perf_counter()
        last: Exception | None = None
        dialect_stripped = False
        attempt = 0
        while attempt < self._max_retries:
            try:
                resp = await self._client.post(
                    f"{self._base_url}/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
                if (
                    resp.status_code in {400, 422}
                    and not dialect_stripped
                    and ("chat_template_kwargs" in payload or "response_format" in payload)
                ):
                    # درگاه‌های سازگار با OpenAI مثل LiteLLM/One-API گاهی پارامترهای غیر استاندارد را رد می‌کنند
                    dialect_stripped = True
                    if "chat_template_kwargs" in payload:
                        payload.pop("chat_template_kwargs", None)
                        self._enable_thinking = None
                    if "response_format" in payload:
                        payload.pop("response_format", None)
                        self._json_mode = False
                    continue
                if resp.status_code in {408, 429, 500, 502, 503, 504}:
                    last = LlmError(f"HTTP {resp.status_code}: {resp.text[:240]}")
                    attempt += 1
                    if attempt < self._max_retries:
                        await asyncio.sleep(_retry_delay(resp, attempt - 1))
                    continue
                if resp.status_code >= 400:
                    raise LlmError(f"HTTP {resp.status_code}: {resp.text[:300]}")
                data = resp.json()
                if not isinstance(data, dict) or "choices" not in data:
                    err = data.get("error") if isinstance(data, dict) else data
                    raise LlmError(f"پاسخِ غیرمنتظره‌ی سرور: {str(err)[:240]}")
                choice = data["choices"][0]
                msg = choice.get("message") or {}
                raw_content = msg.get("content")
                reasoning = msg.get("reasoning_content") or msg.get("reasoning")
                finish_reason = choice.get("finish_reason")
                if raw_content is None or not str(raw_content).strip():
                    hint = (
                        " (تمام بودجه‌ی توکن صرفِ reasoning_content شد؛ max_tokens را بالا ببرید یا --no-think بزنید)"
                        if reasoning
                        else ""
                    )
                    raise LlmError(f"فیلد content خالی است (finish_reason={finish_reason}){hint}")
                content = str(raw_content)
                usage = data.get("usage") or {}
                return ChatResult(
                    content=content,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                    prompt_tokens=usage.get("prompt_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    finish_reason=finish_reason,
                    had_thinking=bool(reasoning) or _has_think_trace(content),
                )
            except LlmError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = e
                attempt += 1
                if attempt < self._max_retries:
                    await asyncio.sleep(min(0.5 * (2 ** (attempt - 1)), 10.0))
            except (ValueError, KeyError, IndexError) as e:
                raise LlmError(f"خطای ساختارِ پاسخ JSON: {e}") from e
        raise LlmError(f"مغزِ هوشمند پس از {self._max_retries} تلاش پاسخ نداد: {last}")

    async def chat(
        self, messages: list[dict[str, Any]], model: str | None = None, **kwargs: Any
    ) -> str:
        res = await self.chat_detailed(messages, model=model, **kwargs)
        return res.content

    async def json_completion(
        self, system: str, user: str, model: str | None = None
    ) -> dict[str, Any]:
        """پاسخِ ساخت‌یافته‌ی JSON — برای pipeline استخراج."""
        text = await self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            model=model,
        )
        return parse_json_loose(text)

    async def extract_from_image(
        self, image_path: str | Path, prompt: str, model: str | None = None
    ) -> str:
        """تحلیلِ تصویر با VLM — data URI داخلی (برای مدل‌های vision)."""
        raw = Path(image_path).read_bytes()
        ext = Path(image_path).suffix.lstrip(".").lower() or "jpg"
        mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp", "gif": "gif"}.get(
            ext, "jpeg"
        )
        b64 = base64.b64encode(raw).decode()
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/{mime};base64,{b64}"},
                    },
                ],
            }
        ]
        return await self.chat(messages, model=model)

    # ── داخلی ─────────────────────────────────────────────────────────────
    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", **self._extra_headers}
        if self._api_key:
            h["Authorization"] = f"Bearer {self._api_key}"
        return h


def _parse_extra_headers(raw: str) -> dict[str, str]:
    """خواندن هدرهای اضافه از JSON (`{"K":"V"}`) یا قالب متنی (`K:V;K2:V2`)."""
    txt = (raw or "").strip()
    if not txt:
        return {}
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            return {str(k).strip(): str(v).strip() for k, v in parsed.items() if str(k).strip()}
    except ValueError:
        pass
    headers: dict[str, str] = {}
    for part in txt.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        if k.strip():
            headers[k.strip()] = v.strip()
    return headers


class QwenLocalProvider(OpenAICompatProvider):
    """مغزِ اصلی: مدلِ محلیِ Qwen روی سرورِ خودمان (رایگان — `qwen-local`)."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        json_mode: bool | None = None,
        max_tokens: int | None = None,
        enable_thinking: bool | None = None,
        trust_env: bool | None = None,
        verify_ssl: bool | None = None,
        extra_headers: dict[str, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        s = get_settings()
        eff_headers = (
            _parse_extra_headers(s.qwen_custom_headers) if extra_headers is None else extra_headers
        )
        super().__init__(
            base_url=base_url or s.qwen_base_url,
            model=model or s.qwen_model,
            api_key=s.qwen_api_key if api_key is None else api_key,
            timeout=s.qwen_timeout if timeout is None else timeout,
            max_retries=s.qwen_max_retries if max_retries is None else max_retries,
            json_mode=s.qwen_json_mode if json_mode is None else json_mode,
            max_tokens=s.qwen_max_tokens if max_tokens is None else max_tokens,
            enable_thinking=s.qwen_enable_thinking if enable_thinking is None else enable_thinking,
            trust_env=trust_env,
            verify_ssl=s.qwen_verify_ssl if verify_ssl is None else verify_ssl,
            extra_headers=eff_headers,
            client=client,
        )


def _detect_shared_cpanel_env() -> bool:
    """تشخیص محیط میزبانی اشتراکی cPanel/Passenger (فاقد تونل کرنل WireGuard)."""
    if os.getenv("PASSENGER_BASE_URI") or os.getenv("PASSENGER_APP_ENV"):
        return True
    home_val = os.getenv("HOME", "")
    return bool(home_val.startswith("/home/") and Path(home_val, "virtualenv").is_dir())


async def _tcp_probe(host: str, port: int, timeout: float = 2.5) -> dict[str, Any]:
    """بررسی سریع لایه‌ی TCP/DNS پیش از HTTP تا علتِ قطعی (DNS / فایروال / پورت بسته) دقیق جدا شود."""
    if not host:
        return {
            "tcp_reachable": False,
            "resolved_ip": None,
            "tcp_latency_ms": None,
            "tcp_error": "empty_host",
        }
    loop = asyncio.get_running_loop()
    resolved_ip: str | None = None
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if infos:
            resolved_ip = str(infos[0][4][0])
    except Exception as exc:
        return {
            "tcp_reachable": False,
            "resolved_ip": None,
            "tcp_latency_ms": None,
            "tcp_error": f"dns_error: {type(exc).__name__}: {exc}",
        }
    t0 = time.perf_counter()
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
        _ = reader
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return {
            "tcp_reachable": True,
            "resolved_ip": resolved_ip,
            "tcp_latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            "tcp_error": None,
        }
    except Exception as exc:
        return {
            "tcp_reachable": False,
            "resolved_ip": resolved_ip,
            "tcp_latency_ms": None,
            "tcp_error": f"{type(exc).__name__}: {exc}",
        }


def _probe_png_data_uri() -> str:
    """تولید تصویر ۶۴×۶۴ معتبر با stdlib (بدون وابستگی به Pillow و سازگار با پچ ۲۸×۲۸ Qwen-VL)."""
    w, h = 64, 64

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    row = b"\x00" + (b"\xd2\x50\x78" * w)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(row * h, level=6))
        + _chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode()


async def diagnose_llm_connectivity(
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    verify_ssl: bool | None = None,
    enable_thinking: bool | None = None,
    run_chat_test: bool = False,
    run_vision_test: bool = False,
    test_prompt: str | None = None,
    reload_settings: bool = False,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """تشخیص کامل وضعیت اتصال سرور/هاست به مدل Qwen + راهنمای دقیق رفع خطا روی cPanel."""
    if reload_settings:
        get_settings.cache_clear()
    s = get_settings()
    eff_url = (base_url or s.qwen_base_url).rstrip("/")
    eff_model = model or s.qwen_model
    eff_key = s.qwen_api_key if api_key is None else api_key
    eff_verify_ssl = s.qwen_verify_ssl if verify_ssl is None else verify_ssl
    eff_thinking = (
        (False if s.qwen_enable_thinking is None else s.qwen_enable_thinking)
        if enable_thinking is None
        else enable_thinking
    )
    eff_headers = _parse_extra_headers(s.qwen_custom_headers)
    parsed = urlparse(eff_url)
    host = parsed.hostname or ""
    is_private = _is_private_or_local_url(eff_url)
    is_cpanel = _detect_shared_cpanel_env()
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    tcp_info: dict[str, Any] = (
        await _tcp_probe(host, port)
        if client is None
        else {"tcp_reachable": None, "resolved_ip": host, "tcp_latency_ms": None, "tcp_error": None}
    )

    prov = QwenLocalProvider(
        base_url=eff_url,
        model=eff_model,
        api_key=eff_key,
        timeout=min(float(s.qwen_timeout), 25.0),
        max_retries=1,
        enable_thinking=eff_thinking,
        verify_ssl=eff_verify_ssl,
        extra_headers=eff_headers,
        client=client,
    )
    out: dict[str, Any] = {
        "provider": s.vlm_provider,
        "base_url": eff_url,
        "model": eff_model,
        "has_api_key": bool(eff_key),
        "verify_ssl": eff_verify_ssl,
        "think_enabled": eff_thinking,
        "is_private_ip": is_private,
        "is_shared_cpanel": is_cpanel,
        "port": port,
        **tcp_info,
        "reachable": False,
        "models": [],
        "model_matched": False,
        "chat_test_ok": None,
        "chat_latency_ms": None,
        "chat_preview": None,
        "vision_test_ok": None,
        "vision_latency_ms": None,
        "vision_preview": None,
        "diagnosis_code": "unknown",
        "diagnosis_fa": "",
        "recommendations": [],
    }
    try:
        health = await prov.health()
        out["models"] = health.get("models") or []
        out["latency_ms"] = health.get("latency_ms")
        if not health.get("ok"):
            err = str(health.get("error") or "")
            out["error"] = err
            low = err.lower()
            if is_private and is_cpanel:
                out["diagnosis_code"] = "private_ip_on_shared_cpanel"
                out["diagnosis_fa"] = (
                    "آدرس فعلی یک IP داخلی WireGuard است (10.x.x.x) و هاست اشتراکی cPanel به تونل WireGuard دسترسی ندارد."
                )
                out["recommendations"] = [
                    "روی سرور Qwen یا یک VPS دارای WireGuard یک پروکسی HTTPS روی پورت ۴۴۳ با احراز هویت Bearer راه‌اندازی کنید و QWEN_BASE_URL را به دامنهٔ HTTPS آن تغییر دهید.",
                    "یا از «پل کارگر بدون تونل» استفاده کنید: روی سیستم متصل به WireGuard دستور peyja bridge-worker را اجرا کنید.",
                ]
            elif "401" in low or "403" in low or "unauthorized" in low:
                out["diagnosis_code"] = "auth_failed"
                out["diagnosis_fa"] = (
                    "خطای احراز هویت (401/403) — مقدار QWEN_API_KEY با توکن پروکسی هم‌خوان نیست."
                )
                out["recommendations"] = [
                    "مقدار دقیق QWEN_API_KEY را در .env هاست ست کرده و اپ را Restart کنید."
                ]
            elif "ssl" in low or "certificate" in low or "tls" in low:
                out["diagnosis_code"] = "tls_error"
                out["diagnosis_fa"] = "خطای گواهی TLS/SSL هنگام اتصال HTTPS به مدل."
                out["recommendations"] = [
                    "گواهی معتبر Let's Encrypt روی پروکسی بگذارید یا موقتاً QWEN_VERIFY_SSL=false ست کنید."
                ]
            elif "connecttimeout" in low or "timeout" in low:
                out["diagnosis_code"] = "timeout_or_firewall"
                if port and port not in (80, 443):
                    out["diagnosis_fa"] = (
                        f"مهلت اتصال به پورت {port} تمام شد — فایروال CSF هاست‌های اشتراکی cPanel معمولاً پورت‌های خروجی غیر از ۴۴۳ را می‌بندد."
                    )
                    out["recommendations"] = [
                        "پروکسی Qwen را روی پورت استاندارد ۴۴۳ (HTTPS) قرار دهید."
                    ]
                elif is_private:
                    out["diagnosis_fa"] = (
                        "آدرس 10.1.231.22 داخلی است؛ از روی هاست بیرونی یا بدون روشن بودن WireGuard در دسترس نیست."
                    )
                    out["recommendations"] = [
                        "برای تست محلی: WireGuard را روشن کنید. برای تست از هاست cPanel: آدرس عمومی HTTPS در .env هاست بگذارید یا peyja bridge-worker بزنید."
                    ]
                elif tcp_info.get("tcp_reachable") and "readtimeout" in low:
                    out["diagnosis_code"] = "upstream_read_timeout"
                    out["diagnosis_fa"] = (
                        f"اتصال TCP به {host}:{port} در {tcp_info.get('tcp_latency_ms')}ms باز است، "
                        "اما سرویس Qwen/تانل پشت پروکسی به درخواست GET /models پاسخ نداد (ReadTimeout)."
                    )
                    out["recommendations"] = [
                        f"از ترمینال سلامت تانل و سرویس مدل را چک کنید: curl -i --max-time 15 {eff_url}/models",
                        "روی سرور GPU بررسی کنید پروکسی/تانل به پورت داخلی Qwen و سرویس vLLM/Ollama زنده باشد.",
                        "در صورت خاموش‌بودن موقت تانل HTTPS، می‌توانید با `peyja bridge-worker` از روی کامپیوترِ متصل به WireGuard کارهای معطل را پردازش کنید.",
                    ]
                else:
                    out["diagnosis_fa"] = (
                        "زمان اتصال به سرور مدل به پایان رسید (فایروال یا خاموشی مدل)."
                    )
                    out["recommendations"] = [
                        f"دسترسی از سرور را بررسی کنید: curl -i --max-time 15 {eff_url}/models"
                    ]
            else:
                out["diagnosis_code"] = "connect_error"
                out["diagnosis_fa"] = f"اتصال برقرار نشد: {err[:140]}"
            return out

        out["reachable"] = True
        models = list(out["models"])
        out["model_matched"] = (not models) or (eff_model in models)
        if not out["model_matched"]:
            out["diagnosis_code"] = "model_not_found"
            out["diagnosis_fa"] = f"سرور در دسترس است اما مدل «{eff_model}» در /models نیست."
            out["recommendations"] = [
                f"QWEN_MODEL را روی یکی از این‌ها بگذارید: {', '.join(models[:4])}"
            ]
            return out

        if run_chat_test or test_prompt:
            using_default_probe = not bool(test_prompt and test_prompt.strip())
            user_prompt = (test_prompt or "قیمت رژلب مای ۵۰۰ تومن").strip()
            try:
                res = await prov.chat_detailed(
                    [
                        {
                            "role": "system",
                            "content": (
                                "فقط یک JSON معتبر برگردان؛ در عرف آرایشی ایران قیمت‌های زیر ۱٬۰۰۰ مانند «۵۰۰ تومن» "
                                "به معنای ۵۰۰٬۰۰۰ تومان کامل است: "
                                '{"ok": true, "product_name": "...", "price_toman": 500000}'
                            ),
                        },
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0,
                    max_tokens=240,
                )
                out["chat_latency_ms"] = res.latency_ms
                out["chat_preview"] = res.content[:240]
                parsed_json = parse_json_loose(res.content)
                out["chat_parsed"] = parsed_json if isinstance(parsed_json, dict) else None
                out["chat_test_ok"] = isinstance(parsed_json, dict)
                if using_default_probe and isinstance(parsed_json, dict):
                    out["chat_price_toman_ok"] = parsed_json.get("price_toman") == 500_000
            except Exception as exc:
                out["chat_test_ok"] = False
                out["error"] = f"chat_test failed: {type(exc).__name__}: {exc}"
                out["diagnosis_code"] = "chat_test_failed"
                out["diagnosis_fa"] = (
                    f"لیست مدل‌ها پاسخ داد اما درخواست chat/completions با خطا مواجه شد: {str(exc)[:140]}"
                )
                return out

        if run_vision_test:
            try:
                vres = await prov.chat_detailed(
                    [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": 'تصویر را ببین و فقط JSON برگردان: {"vision_ok": true, "has_color": true}',
                                },
                                {"type": "image_url", "image_url": {"url": _probe_png_data_uri()}},
                            ],
                        }
                    ],
                    temperature=0,
                    max_tokens=120,
                )
                out["vision_latency_ms"] = vres.latency_ms
                out["vision_preview"] = vres.content[:200]
                vparsed = parse_json_loose(vres.content)
                out["vision_test_ok"] = isinstance(vparsed, dict)
            except Exception as exc:
                out["vision_test_ok"] = False
                out["vision_error"] = f"{type(exc).__name__}: {exc}"
                out["diagnosis_code"] = "vision_test_failed"
                out["diagnosis_fa"] = (
                    f"چت متنی سالم است اما ارسال تصویر (Vision) با خطا مواجه شد: {str(exc)[:140]}"
                )
                return out

        out["diagnosis_code"] = "ok"
        out["diagnosis_fa"] = "اتصال به Qwen کاملاً سالم و آماده بهره‌برداری است."
        return out
    finally:
        await prov.aclose()


def get_ai_provider(name: str | None = None) -> Any:
    """کارخانه‌ی مغزِ هوشمند — از تنظیمات (`vlm_provider`) یا نامِ صریح."""
    s = get_settings()
    name = name or s.vlm_provider
    if name == "boxapi":
        from peyja.provider.boxapi_ai import BoxApiAiProvider

        return BoxApiAiProvider()
    return QwenLocalProvider()
