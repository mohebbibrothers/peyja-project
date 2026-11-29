"""اتصال دیتابیس (async) — SQLAlchemy 2 + مهاجرت ایمن ستون‌های جدید روی SQLite/Postgres."""

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from peyja.config import get_settings

_engine = None
_session_factory: async_sessionmaker[AsyncSession] | None = None

# ستون‌های افزایشی نسخه‌های بعد از v0.1 تا دیتابیس‌های موجود بدون از دست‌رفتن داده به‌روز شوند
_INCREMENTAL_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("pages", "admin_owner", "VARCHAR(64)"),
    ("pages", "plan_tier", "VARCHAR(24) NOT NULL DEFAULT 'free'"),
    ("pages", "niche", "VARCHAR(32) NOT NULL DEFAULT 'cosmetics'"),
    ("products", "canonical_key", "VARCHAR(160)"),
    ("variants", "on_hand", "INTEGER"),
    ("variants", "version", "INTEGER NOT NULL DEFAULT 1"),
    ("orders", "buyer_fee_toman", "BIGINT NOT NULL DEFAULT 0"),
)


def get_engine():
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        url = settings.effective_database_url
        kwargs: dict = {"echo": False, "pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs.pop("pool_pre_ping", None)
        _engine = create_async_engine(url, **kwargs)
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def _sync_upgrade_columns(sync_conn: Any) -> None:
    insp = inspect(sync_conn)
    existing_tables = set(insp.get_table_names())
    for tbl, col, col_def in _INCREMENTAL_COLUMNS:
        if tbl not in existing_tables:
            continue
        cols = {c["name"] for c in insp.get_columns(tbl)}
        if col not in cols:
            sync_conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_def}"))


async def ensure_schema() -> None:
    """ساخت جداول و افزودن ستون‌های جدید در صورت نبود (راحتی SQLite — برای Postgres: Alembic)."""
    from peyja.models import Base

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_sync_upgrade_columns)


async def session_scope() -> AsyncIterator[AsyncSession]:
    """جلسه‌ی کاری کوتاه برای CLI/worker."""
    factory = get_session_factory()
    async with factory() as session:
        yield session
