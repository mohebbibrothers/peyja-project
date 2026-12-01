"""تنظیمات مرکزی — نگاشت دقیق به متغیرهای محیطی BoxAPI/Sendbox."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ── BoxAPI / Sendbox (خط ① رسمی — DM/Comment) ─────────────────────────────
    boxapi_api_key: str = ""  # X-Api-Key برای /service/actions/{action}
    boxapi_login_token: str = ""  # جریان login-link اتصال پیج
    boxapi_base_url: str = "https://api.sendbox.chat/api/v1"
    boxapi_login_url: str = "https://api.sendbox.chat"
    boxapi_domain: str = ""  # دامنه/تونل وب‌هوک (ngrok یا دامنه‌ی VPS)
    app_url: str = ""
    demo_mode: bool = False
    enable_test_page: bool = False

    # ── خط ② دیتای عمومی (توکن جدا — طرح ۱۴ روزه‌ی boxapi.ir) ─────────────────
    boxapi_data_token: str = ""
    boxapi_data_url: str = "https://boxapi.ir"

    # ── خط ③ AI (gateway سازگار با OpenAI) ─────────────────────────────────────
    boxapi_ai_token: str = ""
    boxapi_ai_base_url: str = "https://ai.boxapi.ir"

    # ── وب‌هوک ─────────────────────────────────────────────────────────────────
    boxapi_webhook_secret: str = Field(
        default="",
        validation_alias=AliasChoices("BOXAPI_WEBHOOK_SECRET", "WEBHOOK_SECRET"),
    )  # ممکن است با whsec_ شروع شود
    # پنجره‌ی replay به ثانیه. اگر ساعت سرور میزبان منحرف است (doctor هشدار می‌دهد)
    # این مقدار را بزرگ‌تر کنید؛ هزینه‌اش: بازپخش رویدادهای قدیمی در همان بازه ممکن می‌شود.
    webhook_tolerance_seconds: int = 300
    # پاسخ خودکار اولیه (P0) به پیام‌های ورودی — خالی یعنی غیرفعال
    auto_reply_text: str = ""
    # اگر True باشد، برای پرسش‌های محصول از کاتالوگ تاییدشده پاسخ پیشنهادی می‌سازد (قانون صفر)
    catalog_auto_reply: bool = False

    # ── ذخیره‌سازی ─────────────────────────────────────────────────────────────
    database_url: str = ""  # اگر خالی باشد ← sqlite از db_path
    db_path: str = "./data/app.db"
    media_dir: str = "./data/media"

    # ── استخراج ───────────────────────────────────────────────────────────────
    extract_vlm_model: str = "gpt-4o-mini"
    extract_confidence_tau: float = 0.75  # بالای این ← تأییدشده
    extract_review_floor: float = 0.4  # زیر این ← رد/لاگ شکست

    # ── مغزِ هوشمند (LLM/VLM) — مدلِ محلیِ Qwen روی سرورِ خودمان ────────────────
    vlm_provider: str = "qwen-local"  # "qwen-local" (مغزِ اصلی) | "boxapi" (پشتیبان)
    qwen_base_url: str = "http://10.1.231.22:8000/v1"
    qwen_model: str = "qwen3.6-35b-a3b"
    qwen_api_key: str = ""  # سرورِ داخلی بدون کلید؛ در تونل/پروکسی cPanel حتماً Bearer بگذارید
    qwen_timeout: float = 120.0
    qwen_max_retries: int = 3
    qwen_max_tokens: int = 8192  # سقف کافی تا حتی پستِ ۶محصوله با تفکر قطع نشود
    qwen_json_mode: bool = False  # response_format=json_object اگر سرور پشتیبانی کند
    qwen_enable_thinking: bool | None = (
        None  # False برای سرعت بیشتر (برای cPanel اکیداً توصیه می‌شود)
    )
    qwen_context_length: int = 131072
    qwen_verify_ssl: bool = True  # اگر گواهی TLS تونل/پراکسی خودامضاست False بگذارید
    qwen_custom_headers: str = ""  # JSON اختیاری مثل {"CF-Access-Client-Id": "..."}
    worker_bridge_token: str = ""  # توکن احراز هویت پل کارگر WireGuard ↔ cPanel

    # ── تبدیل گفتار فارسی به متن (ASR برای ریلز/ویدیو) ───────────────────────
    asr_base_url: str = ""
    asr_api_key: str = ""
    asr_model: str = "whisper-1"

    # ── بودجه‌ها ───────────────────────────────────────────────────────────────
    crawl_max_requests: int = 300
    crawl_max_downloads: int = 120

    @property
    def effective_database_url(self) -> str:
        """Postgres اگر باشد، وگرنه SQLite محلی (برای VPS/لوکال بدون Docker)."""
        if self.database_url:
            return self.database_url
        db = Path(self.db_path)
        db.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{db}"

    @property
    def webhook_secret_key(self) -> str:
        """کلید HMAC — پیشوند whsec_ (فرمت متداول) حذف می‌شود."""
        s = self.boxapi_webhook_secret
        return s[6:] if s.startswith("whsec_") else s

    @property
    def effective_bridge_token(self) -> str:
        """توکن پل بدون‌تونل بین سرور cPanel و کلاینت WireGuard."""
        return (
            self.worker_bridge_token.strip()
            or self.webhook_secret_key.strip()
            or self.qwen_api_key.strip()
        )

    def effective_asr_url_and_key(self) -> tuple[str, str]:
        """نشانی و کلید فعال ASR برای ویدیو و ویس (صریح یا fallback استاندارد BoxAPI /api/v1)."""
        if self.asr_base_url.strip():
            raw_u = self.asr_base_url.strip().rstrip("/")
            if ("boxapi.ir" in raw_u or "boxpi.ir" in raw_u) and not (
                raw_u.endswith("/api/v1") or raw_u.endswith("/v1")
            ):
                raw_u = f"{raw_u}/api/v1"
            key = (
                self.asr_api_key.strip()
                or self.boxapi_ai_token.strip()
                or self.qwen_api_key.strip()
            )
            return raw_u, key
        if self.boxapi_ai_token.strip():
            base = self.boxapi_ai_base_url.strip().rstrip("/")
            if base.endswith("/api/v1") or base.endswith("/v1"):
                return base, self.boxapi_ai_token.strip()
            suffix = "/api/v1" if ("boxapi.ir" in base or "boxpi.ir" in base) else "/v1"
            return f"{base}{suffix}", self.boxapi_ai_token.strip()
        return "", ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
