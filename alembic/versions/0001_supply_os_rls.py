"""ساخت اسکیمای کامل Supply-Side OS + فعال‌سازی Row-Level Security (PostgreSQL).

Revision ID: 0001_supply_os_rls
Revises:
Create Date: 2026-11-15
"""

from __future__ import annotations

from alembic import op
from peyja.models import Base
from peyja.runtime.tenancy import build_postgres_rls_statements

revision = "0001_supply_os_rls"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "postgresql":
        for stmt in build_postgres_rls_statements():
            op.execute(stmt)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        from peyja.runtime.tenancy import TENANT_RLS_TABLES

        for tbl in TENANT_RLS_TABLES:
            op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {tbl};")
            op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")
    Base.metadata.drop_all(bind=bind)
