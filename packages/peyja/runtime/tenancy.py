"""ایزوله‌سازی چندمستاجری PostgreSQL RLS (L0) و گاوصندوق رمزنگاری توکن‌ها (TokenVault)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from peyja.config import get_settings

TENANT_RLS_TABLES: tuple[str, ...] = (
    "raw_items",
    "products",
    "knowledge_requests",
    "seller_policies",
    "orders",
    "agent_action_audits",
    "conversation_memories",
    "semantic_cache_entries",
    "outbox_messages",
    "marketplace_booths",
    "negotiation_sessions",
)


def _derive_vault_keys(master: str, salt: bytes) -> tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", master.encode("utf-8"), salt, 100_000, dklen=64)
    return dk[:32], dk[32:]


def _keystream(enc_key: bytes, nonce: bytes, nbytes: int) -> bytes:
    out = bytearray()
    ctr = 0
    while len(out) < nbytes:
        blk = hmac.new(enc_key, nonce + ctr.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(blk)
        ctr += 1
    return bytes(out[:nbytes])


class TokenVault:
    """گاوصندوق رمزنگاری احرازشده (Authenticated Encryption) برای توکن OAuth و کلید ایجنت‌ها."""

    def __init__(self, master_secret: str | None = None) -> None:
        self.master = master_secret or get_settings().boxapi_webhook_secret or "peyja-vault-dev-key"

    def encrypt(self, plaintext: str) -> str:
        salt = secrets.token_bytes(16)
        nonce = secrets.token_bytes(16)
        enc_key, mac_key = _derive_vault_keys(self.master, salt)
        raw = plaintext.encode("utf-8")
        ks = _keystream(enc_key, nonce, len(raw))
        ct = bytes(a ^ b for a, b in zip(raw, ks, strict=True))
        mac = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
        return "pv1:" + base64.urlsafe_b64encode(salt + nonce + mac + ct).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token.startswith("pv1:"):
            raise ValueError("فرمت رمزنگاری ناشناخته است")
        blob = base64.urlsafe_b64decode(token[4:].encode("ascii"))
        if len(blob) < 64:
            raise ValueError("داده رمزنگاری‌شده مخدوش است")
        salt, nonce, mac, ct = blob[:16], blob[16:32], blob[32:64], blob[64:]
        enc_key, mac_key = _derive_vault_keys(self.master, salt)
        expected = hmac.new(mac_key, salt + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, mac):
            raise ValueError("برچسب اصالت توکن نامعتبر یا دست‌کاری شده است")
        ks = _keystream(enc_key, nonce, len(ct))
        raw = bytes(a ^ b for a, b in zip(ct, ks, strict=True))
        return raw.decode("utf-8")


@asynccontextmanager
async def tenant_session(session: AsyncSession, page_id: int) -> AsyncIterator[AsyncSession]:
    """ستون ایزولاسیون چندمستاجری: در PostgreSQL `SET LOCAL app.tenant_id` را برای RLS تنظیم می‌کند."""
    bind = session.get_bind()
    dialect = bind.dialect.name if bind is not None else "sqlite"
    if dialect == "postgresql":
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(int(page_id))}
        )
    yield session


def build_postgres_rls_statements() -> list[str]:
    """تولید دستورات SQL استاندارد PostgreSQL Row-Level Security برای همه جداول مستاجرمحور."""
    stmts: list[str] = []
    for tbl in TENANT_RLS_TABLES:
        stmts.append(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        stmts.append(f"DROP POLICY IF EXISTS tenant_isolation ON {tbl};")
        stmts.append(
            f"CREATE POLICY tenant_isolation ON {tbl} "
            f"USING (page_id IS NULL OR page_id = NULLIF(current_setting('app.tenant_id', true), '')::int);"
        )
    return stmts
