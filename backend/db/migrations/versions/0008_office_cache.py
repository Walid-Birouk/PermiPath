"""TTL cache table for DINUM API Géo + API Annuaire local prefecture lookups.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REVOKE_OFFICE_CACHE = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    REVOKE ALL ON TABLE public.office_cache FROM anon, authenticated, service_role;
  END IF;
END
$$;
"""


def upgrade() -> None:
    op.create_table(
        "office_cache",
        sa.Column("commune_code", sa.Text, primary_key=True),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_office_cache_expires_at", "office_cache", ["expires_at"])
    op.execute("ALTER TABLE public.office_cache ENABLE ROW LEVEL SECURITY")
    op.execute(_REVOKE_OFFICE_CACHE)


def downgrade() -> None:
    op.drop_index("ix_office_cache_expires_at", table_name="office_cache")
    op.drop_table("office_cache")
