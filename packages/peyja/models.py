"""schema v1 — «حداقلی ولی درست» (از سند FINAL-PROPOSAL).

سه ستونی که هرگز نباید فراموش شوند:
  - evidence.confidence        (بدون آن صف تأیید ساخته نمی‌شود)
  - pages.sync_cursor          (ادامه‌ی pagination از همان‌جا که ماندیم)
  - raw_items (آرشیو خام)      (بدون آن هرگز نمی‌فهمیم چرا extraction اشتباه کرد)
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# قابل‌حمل: روی Postgres ← JSONB (GIN-indexable)؛ روی SQLite ← JSON
JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    pass


class Page(Base):
    """هر پیج اینستاگرام (منبع عمومی یا متصل‌شده)."""

    __tablename__ = "pages"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    ig_user_id: Mapped[str | None] = mapped_column(String(32), index=True)
    source: Mapped[str] = mapped_column(String(16), default="data")  # data | official
    account_id: Mapped[str | None] = mapped_column(String(64))  # UUID پیج متصل (BoxAPI official)
    admin_owner: Mapped[str | None] = mapped_column(String(64), index=True)  # ادمین/آژانس (B2B2C)
    plan_tier: Mapped[str] = mapped_column(
        String(24), default="free"
    )  # free|basic|growth|pro|agency
    niche: Mapped[str] = mapped_column(String(32), default="cosmetics")
    sync_cursor: Mapped[dict[str, Any] | None] = mapped_column(JSONType)  # {"next_max_id": ...}
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    raw_items: Mapped[list[RawItem]] = relationship(
        back_populates="page", cascade="all, delete-orphan"
    )
    products: Mapped[list[Product]] = relationship(
        back_populates="page", cascade="all, delete-orphan"
    )


class RawItem(Base):
    """آرشیو خام هر چیزی که از API آمده — منبع حقیقت اولیه برای reprocessing."""

    __tablename__ = "raw_items"
    __table_args__ = (UniqueConstraint("page_id", "kind", "ig_id", name="uq_raw_identity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # media | comment | profile | highlight | story
    ig_id: Mapped[str] = mapped_column(String(40), index=True)
    raw: Mapped[dict[str, Any]] = mapped_column(JSONType)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    page: Mapped[Page] = relationship(back_populates="raw_items")
    media_files: Mapped[list[MediaFile]] = relationship(
        back_populates="raw_item", cascade="all, delete-orphan"
    )


class MediaFile(Base):
    """رسانه‌های دانلودشده — ⚠️ هرگز فقط media_url (منقضی‌شونده) نگه نمی‌داریم."""

    __tablename__ = "media_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_item_id: Mapped[int] = mapped_column(
        ForeignKey("raw_items.id", ondelete="CASCADE"), index=True
    )
    url_original: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    local_path: Mapped[str] = mapped_column(Text)
    downloaded_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    raw_item: Mapped[RawItem] = relationship(back_populates="media_files")


class CaptionVersion(Base):
    """تاریخچه‌ی کپشن = تاریخچه‌ی قیمت — یک دارایی داده‌ای."""

    __tablename__ = "caption_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_item_id: Mapped[int] = mapped_column(
        ForeignKey("raw_items.id", ondelete="CASCADE"), index=True
    )
    caption_text: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    title_fa: Mapped[str] = mapped_column(Text)
    canonical_key: Mapped[str | None] = mapped_column(String(160), index=True)  # کلید dedup (M1)
    category: Mapped[str | None] = mapped_column(String(64))
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSONType)  # رنگ/سایز/جنس/...
    status: Mapped[str] = mapped_column(
        String(16), default="candidate"
    )  # candidate|confirmed|rejected

    page: Mapped[Page] = relationship(back_populates="products")
    variants: Mapped[list[Variant]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class Variant(Base):
    __tablename__ = "variants"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    sku: Mapped[str | None] = mapped_column(String(64))
    on_hand: Mapped[int | None] = mapped_column(Integer)  # موجودی قابل‌رزرو (None = کنترل دستی)
    version: Mapped[int] = mapped_column(Integer, default=1)  # قفل خوش‌بینانه برای تراکنش هم‌زمان
    options: Mapped[dict[str, Any] | None] = mapped_column(
        JSONType
    )  # {"سایز": "42", "رنگ": "مشکی"}

    product: Mapped[Product] = relationship(back_populates="variants")
    offers: Mapped[list[Offer]] = relationship(
        back_populates="variant", cascade="all, delete-orphan"
    )


class Offer(Base):
    """قیمت/موجودی — همیشه با Evidence و TTL."""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(
        ForeignKey("variants.id", ondelete="CASCADE"), index=True
    )
    price_minor: Mapped[int | None] = mapped_column(BigInteger)  # تومان
    currency: Mapped[str] = mapped_column(String(8), default="IRR")
    stock_state: Mapped[str] = mapped_column(
        String(16), default="unknown"
    )  # in_stock|out_of_stock|on_request|unknown
    valid_from: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ttl_hours: Mapped[int] = mapped_column(Integer, default=24)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)

    variant: Mapped[Variant] = relationship(back_populates="offers")
    evidence: Mapped[list[Evidence]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )


class Evidence(Base):
    """«استخراج‌شده ≠ تأییدشده» — مدرک هر ادعا."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int | None] = mapped_column(
        ForeignKey("offers.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    source_type: Mapped[str] = mapped_column(String(24))  # caption|ocr|vlm|seller_echo|comment
    source_id: Mapped[str | None] = mapped_column(String(64))  # ig_id مرجع
    method: Mapped[str] = mapped_column(String(48))
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    extracted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    verified_by: Mapped[str | None] = mapped_column(String(64))
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    offer: Mapped[Offer | None] = relationship(back_populates="evidence")


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    pipeline_version: Mapped[str] = mapped_column(String(32))
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class LabeledSample(Base):
    """داده‌ی طلایی ارزیابی (gold set) — «عدد سرنوشت» از اینجا می‌آید."""

    __tablename__ = "labeled_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_item_id: Mapped[int] = mapped_column(
        ForeignKey("raw_items.id", ondelete="CASCADE"), unique=True
    )
    gold: Mapped[dict[str, Any]] = mapped_column(
        JSONType
    )  # {"price_toman":..., "colors":[...], ...}
    labeled_by: Mapped[str | None] = mapped_column(String(64))


class WebhookEvent(Base):
    """رویدادهای وب‌هوک — برای حذف تکراری‌ها (dedup با event_id)."""

    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    ig_user_id: Mapped[str] = mapped_column(String(32), index=True)
    state: Mapped[str] = mapped_column(String(16), default="open")
    window_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    direction: Mapped[str] = mapped_column(String(8))  # in|out
    text: Mapped[str | None] = mapped_column(Text)
    mid: Mapped[str | None] = mapped_column(String(64), index=True)
    sent_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class ActionLog(Base):
    """گزارشِ ممیزیِ اکشن‌های خروجی (پاسخ دایرکت / private_reply کامنت / ردشده با دلیل)."""

    __tablename__ = "action_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str | None] = mapped_column(String(96), index=True)
    rule_id: Mapped[str] = mapped_column(String(64), default="auto_reply")
    channel: Mapped[str] = mapped_column(String(24), default="dm")  # dm|private_reply
    account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    target_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    target_media_id: Mapped[str | None] = mapped_column(String(64), index=True)
    comment_id: Mapped[str | None] = mapped_column(String(64), index=True)
    message_preview: Mapped[str | None] = mapped_column(String(240))
    status: Mapped[str] = mapped_column(String(24), index=True)  # sent|failed|skipped
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExperienceSample(Base):
    """حافظه‌ی خودیادگیریِ مبتنی بر واقعیت (فقط `split=dev` — هرگز `split=test` را لمس نمی‌کند).

    از echo فروشنده در دایرکت، تأیید فعال انسانی (۵٪ موارد مبهم) و اجماع دوگانه تغذیه می‌شود
    و برای k-NN Few-Shot پویا در VLM و ارزیابی محلی به‌کار می‌رود.
    """

    __tablename__ = "experience_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(
        String(32), index=True
    )  # seller_echo|active_verified|dual_consensus
    split: Mapped[str] = mapped_column(String(16), default="dev", index=True)
    account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    product_id: Mapped[int | None] = mapped_column(Integer, index=True)
    caption_text: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(32), index=True)
    truth: Mapped[dict[str, Any]] = mapped_column(JSONType)
    confidence: Mapped[float] = mapped_column(Float, default=0.9)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LexiconCandidate(Base):
    """کاندیدهای خودکشف‌شده‌ی برند/محصول خارج از واژگان (OOV) — با گیت رگرسیون پیش از ارتقا."""

    __tablename__ = "lexicon_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)  # brand|product_term
    term: Mapped[str] = mapped_column(String(120), index=True)
    normalized: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    support_count: Mapped[int] = mapped_column(Integer, default=1)
    seller_count: Mapped[int] = mapped_column(Integer, default=1)
    contexts: Mapped[list[str]] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    discovered_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SellerPolicy(Base):
    """سیاست‌های فروشنده به‌عنوان کد (L0/L3): نردبان خودمختاری A0..A4، ارسال، مرجوعی و Kill-Switch."""

    __tablename__ = "seller_policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(
        ForeignKey("pages.id", ondelete="CASCADE"), unique=True, index=True
    )
    autonomy_level: Mapped[str] = mapped_column(String(4), default="A2")  # A0|A1|A2|A3|A4
    kill_switch: Mapped[bool] = mapped_column(Boolean, default=False)
    impressions_24h: Mapped[int] = mapped_column(Integer, default=1000)
    shipping_tehran_toman: Mapped[int] = mapped_column(Integer, default=65_000)
    shipping_other_toman: Mapped[int] = mapped_column(Integer, default=85_000)
    free_shipping_threshold_toman: Mapped[int | None] = mapped_column(Integer)
    return_window_days: Mapped[int] = mapped_column(Integer, default=7)
    max_discount_pct: Mapped[float] = mapped_column(Float, default=0.0)
    escrow_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    channel_fees: Mapped[dict[str, float]] = mapped_column(JSONType, default=dict)
    policies_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KnowledgeRequest(Base):
    """پروتکل «یک‌بار بپرس، همیشه بدان» (L3) — صف روزانه‌ی تجمیعی شکاف دانش فروشنده."""

    __tablename__ = "knowledge_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    topic: Mapped[str] = mapped_column(String(48), index=True)  # shipping|price|return|stock|other
    question_fa: Mapped[str] = mapped_column(Text)
    product_id: Mapped[int | None] = mapped_column(Integer, index=True)
    blocking_conversations: Mapped[int] = mapped_column(Integer, default=1)
    urgency: Mapped[str] = mapped_column(String(16), default="normal")  # low|normal|high
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open|answered
    answer_text: Mapped[str | None] = mapped_column(Text)
    answered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InventoryReservation(Base):
    """رزرو کوتاه‌مدت موجودی با TTL و Idempotency پیش از تسویه‌ی سفارش (L6)."""

    __tablename__ = "inventory_reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(
        ForeignKey("variants.id", ondelete="CASCADE"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    buyer_ref: Mapped[str] = mapped_column(String(96), index=True)
    channel: Mapped[str] = mapped_column(String(24), default="storefront")
    idempotency_key: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    status: Mapped[str] = mapped_column(
        String(16), default="active", index=True
    )  # active|converted|released|expired
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    """ماشین حالت سفارش و متریک ستاره‌ی شمالی AICO (L6)."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    reservation_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_reservations.id", ondelete="SET NULL"), index=True
    )
    buyer_id: Mapped[str] = mapped_column(String(96), index=True)
    buyer_name: Mapped[str | None] = mapped_column(String(120))
    buyer_phone: Mapped[str | None] = mapped_column(String(32))
    buyer_city: Mapped[str] = mapped_column(String(64), default="تهران")
    channel: Mapped[str] = mapped_column(
        String(24), default="storefront", index=True
    )  # ig_dm|storefront|mcp|ucp|torob|telegram
    autonomy_tier: Mapped[str] = mapped_column(String(4), default="A2")
    agent_id: Mapped[str | None] = mapped_column(String(96))
    agent_initiated: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    status: Mapped[str] = mapped_column(
        String(24), default="awaiting_payment", index=True
    )  # draft|reserved|awaiting_payment|paid|packed|shipped|delivered|returned|disputed|cancelled
    subtotal_toman: Mapped[int] = mapped_column(BigInteger)
    discount_toman: Mapped[int] = mapped_column(BigInteger, default=0)
    shipping_toman: Mapped[int] = mapped_column(BigInteger, default=0)
    buyer_fee_toman: Mapped[int] = mapped_column(
        BigInteger, default=0
    )  # کارمزد خدمات/حفاظت از خریدار (سمت ۳)
    total_toman: Mapped[int] = mapped_column(BigInteger)
    escrow_held: Mapped[bool] = mapped_column(Boolean, default=False)
    payment_ref: Mapped[str | None] = mapped_column(String(96), index=True)
    tracking_code: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    items_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrderEvent(Base):
    """تاریخچه‌ی تغییر وضعیت سفارش (Append-Only برای حسابرسی مالی و دادهٔ نتیجه L6→L2)."""

    __tablename__ = "order_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), index=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    note: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentActionAudit(Base):
    """ممیزیِ کاملِ تصمیم‌ها و ابزارهای Agent (L7): مجوز P0-P3، رأی Verifier، هزینه و replay_ref."""

    __tablename__ = "agent_action_audits"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int | None] = mapped_column(Integer, index=True)
    agent_name: Mapped[str] = mapped_column(String(32), index=True)  # sales|ops|pricing|bi|mcp
    tool_name: Mapped[str] = mapped_column(String(48), index=True)
    permission_tier: Mapped[str] = mapped_column(String(4), default="P0")  # P0|P1|P2|P3
    effect: Mapped[str] = mapped_column(String(16), default="read")  # read|write|money|irreversible
    verifier_verdict: Mapped[str] = mapped_column(
        String(16), default="pass", index=True
    )  # pass|fail|escalate
    verifier_reason: Mapped[str | None] = mapped_column(Text)
    cost_micro_usd: Mapped[int] = mapped_column(Integer, default=0)
    replay_ref: Mapped[str] = mapped_column(String(96), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConversationMemory(Base):
    """حافظه‌ی ۴-لایه‌ی ایجنت (L3 — §2.3 و §4.1): حالت لحظه‌ای، خلاصه مکالمه، مصنوعات و ترجیحات خریدار."""

    __tablename__ = "conversation_memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    ig_user_id: Mapped[str] = mapped_column(String(96), index=True)
    working_state: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    summary_fa: Mapped[str | None] = mapped_column(Text)
    artifacts: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    buyer_preferences: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SemanticCacheEntry(Base):
    """کش معنایی لایه ۲ در Cascade چهارمرحله‌ای (کاهش شدید هزینه و تأخیر پاسخ تکراری)."""

    __tablename__ = "semantic_cache_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    query_hash: Mapped[str] = mapped_column(String(64), index=True)
    normalized_query: Mapped[str] = mapped_column(Text)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    ttl_hours: Mapped[int] = mapped_column(Integer, default=24)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxMessage(Base):
    """صف پایدار Offline-First (بخش ۱۵ سند نهایی — تاب‌آوری در قطعی اینترنت و اختلال API)."""

    __tablename__ = "outbox_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int | None] = mapped_column(Integer, index=True)
    channel: Mapped[str] = mapped_column(
        String(32), index=True
    )  # dm|private_reply|marketplace|webhook
    idempotency_key: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(
        String(16), default="pending", index=True
    )  # pending|sent|failed|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentClient(Base):
    """ثبت‌نام، کلید رمزنگاری RFC 9421 و تعرفه‌ی مالی سیستم‌های ایجنتی خریدار (سمت ۴ درآمدی)."""

    __tablename__ = "agent_clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(96), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    hmac_secret_enc: Mapped[str] = mapped_column(Text)  # رمزگذاری‌شده در TokenVault
    tier: Mapped[str] = mapped_column(String(24), default="verified")  # public|verified|enterprise
    rate_limit_rpm: Mapped[int] = mapped_column(Integer, default=120)
    fee_per_call_toman: Mapped[int] = mapped_column(Integer, default=100)
    fee_per_aico_toman: Mapped[int] = mapped_column(Integer, default=5_000)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentUsageLedger(Base):
    """دفترکل مصرف و صورتحساب سیستم‌های ایجنتی + ضدتکرار (Anti-Replay Nonce)."""

    __tablename__ = "agent_usage_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(96), index=True)
    page_id: Mapped[int | None] = mapped_column(Integer, index=True)
    protocol: Mapped[str] = mapped_column(String(16), default="mcp")  # mcp|a2a|ucp
    action: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str | None] = mapped_column(String(96), unique=True, index=True)
    fee_toman: Mapped[int] = mapped_column(Integer, default=0)
    aico_converted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MarketplaceBooth(Base):
    """غرفه‌سازی و توزیع کاتالوگ در پلتفرم‌ها (باسلام/ترب/ایمالز/تلگرام — سمت ۲ درآمدی)."""

    __tablename__ = "marketplace_booths"

    id: Mapped[int] = mapped_column(primary_key=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(
        String(32), index=True
    )  # basalam|torob|emalls|digikala|telegram
    booth_handle: Mapped[str] = mapped_column(String(120))
    booth_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="provisioned", index=True)
    partner_commission_toman: Mapped[int] = mapped_column(BigInteger, default=150_000)
    synced_skus_count: Mapped[int] = mapped_column(Integer, default=0)
    attributed_gmv_toman: Mapped[int] = mapped_column(BigInteger, default=0)
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BoothListing(Base):
    """وضعیت هر SKU همگام‌شده درون یک غرفه‌ی بازارگاهی با قیمت کانال‌آگاه و قفل موجودی."""

    __tablename__ = "booth_listings"

    id: Mapped[int] = mapped_column(primary_key=True)
    booth_id: Mapped[int] = mapped_column(
        ForeignKey("marketplace_booths.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    variant_id: Mapped[int | None] = mapped_column(Integer)
    external_sku_id: Mapped[str] = mapped_column(String(64), index=True)
    channel_price_toman: Mapped[int] = mapped_column(BigInteger)
    on_hand: Mapped[int | None] = mapped_column(Integer)
    sync_status: Mapped[str] = mapped_column(String(24), default="synced")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NegotiationSession(Base):
    """جلسه‌ی مذاکره‌ی دوجانبه‌ی ایجنت خریدار با ایجنت فروشنده (A2A Protocol)."""

    __tablename__ = "negotiation_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    page_id: Mapped[int] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    variant_id: Mapped[int] = mapped_column(Integer)
    buyer_agent_id: Mapped[str] = mapped_column(String(96), index=True)
    seller_agent_id: Mapped[str] = mapped_column(String(96), default="peyja-seller-agent")
    requested_qty: Mapped[int] = mapped_column(Integer, default=1)
    requested_discount_pct: Mapped[float] = mapped_column(Float, default=0.0)
    offered_price_toman: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(
        String(24), default="open", index=True
    )  # open|counter|accepted|rejected|escalated|converted
    transcript: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
