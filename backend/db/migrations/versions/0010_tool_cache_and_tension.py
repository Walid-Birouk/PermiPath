"""Shared Postgres TTL cache for read-only public API tools and official tension_jobs table (D-029).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REVOKE_NEW_TABLES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    REVOKE ALL ON TABLE public.tool_cache FROM anon, authenticated, service_role;
    REVOKE ALL ON TABLE public.tension_jobs FROM anon, authenticated, service_role;
  END IF;
END
$$;
"""


def upgrade() -> None:
    op.create_table(
        "tool_cache",
        sa.Column("tool_name", sa.Text, primary_key=True),
        sa.Column("cache_key", sa.Text, primary_key=True),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tool_cache_expires_at", "tool_cache", ["expires_at"])
    op.execute("ALTER TABLE public.tool_cache ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "tension_jobs",
        sa.Column("region_code", sa.Text, primary_key=True),
        sa.Column("rome_code", sa.Text, primary_key=True),
        sa.Column("fap_code", sa.Text, nullable=False),
        sa.Column("job_label", sa.Text, nullable=False),
        sa.Column("region_name", sa.Text, nullable=False),
        sa.Column("arrete_nor", sa.Text, nullable=False),
        sa.Column("arrete_date", sa.Date, nullable=False),
        sa.Column("source_url", sa.Text, nullable=False),
    )
    op.create_index("ix_tension_jobs_rome_code", "tension_jobs", ["rome_code"])
    op.execute("ALTER TABLE public.tension_jobs ENABLE ROW LEVEL SECURITY")
    op.execute(_REVOKE_NEW_TABLES)


def downgrade() -> None:
    op.drop_index("ix_tension_jobs_rome_code", table_name="tension_jobs")
    op.drop_table("tension_jobs")
    op.drop_index("ix_tool_cache_expires_at", table_name="tool_cache")
    op.drop_table("tool_cache")
