"""query_logs product-debugging columns (30-day rolling retention) + aggregate daily analytics.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REVOKE_NEW_TABLES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    REVOKE ALL ON TABLE public.query_logs FROM anon, authenticated, service_role;
    REVOKE ALL ON TABLE public.analytics_daily FROM anon, authenticated, service_role;
  END IF;
END
$$;
"""


def upgrade() -> None:
    # Product-debugging columns on query_logs (D-044; AGENTS.md rule 5 as amended): the
    # question text, the rewritten retrieval query, the top retrieval score, the cited
    # sources, the outcome and thumbs feedback. Every row is purged after 30 days
    # (`app/retention.py`); the table stays RLS-locked and unreachable from client roles.
    op.add_column("query_logs", sa.Column("tier", sa.Text, nullable=False, server_default="anon"))
    op.add_column("query_logs", sa.Column("question_text", sa.Text, nullable=True))
    op.add_column("query_logs", sa.Column("rewritten_query", sa.Text, nullable=True))
    op.add_column("query_logs", sa.Column("top_score", sa.Double, nullable=True))
    op.add_column(
        "query_logs", sa.Column("cited_sources", JSONB, nullable=False, server_default="[]")
    )
    op.add_column("query_logs", sa.Column("outcome", sa.Text, nullable=False, server_default="ok"))
    op.add_column("query_logs", sa.Column("feedback", sa.Text, nullable=True))
    op.create_check_constraint("ck_query_logs_tier", "query_logs", "tier IN ('anon', 'account')")
    op.create_check_constraint(
        "ck_query_logs_outcome",
        "query_logs",
        "outcome IN ('ok', 'refused', 'rate_limited', 'error')",
    )
    op.create_check_constraint(
        "ck_query_logs_feedback", "query_logs", "feedback IS NULL OR feedback IN ('up', 'down')"
    )
    # Idempotent re-assertion: query_logs was locked down in 0007 — keep the policy
    # explicit in the migration that widens its contents.
    op.execute("ALTER TABLE public.query_logs ENABLE ROW LEVEL SECURITY")

    # Aggregate-only counters (distinct visitors, questions, refusals): no visitor hash,
    # IP, account id or user text ever lands in this table (AGENTS.md, rule 5).
    op.create_table(
        "analytics_daily",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("visitors", sa.Integer, nullable=False, server_default="0"),
        sa.Column("questions", sa.Integer, nullable=False, server_default="0"),
        sa.Column("refused", sa.Integer, nullable=False, server_default="0"),
    )
    op.execute("ALTER TABLE public.analytics_daily ENABLE ROW LEVEL SECURITY")
    op.execute(_REVOKE_NEW_TABLES)


def downgrade() -> None:
    op.drop_constraint("ck_query_logs_feedback", "query_logs", type_="check")
    op.drop_constraint("ck_query_logs_outcome", "query_logs", type_="check")
    op.drop_constraint("ck_query_logs_tier", "query_logs", type_="check")
    op.drop_column("query_logs", "feedback")
    op.drop_column("query_logs", "outcome")
    op.drop_column("query_logs", "cited_sources")
    op.drop_column("query_logs", "top_score")
    op.drop_column("query_logs", "rewritten_query")
    op.drop_column("query_logs", "question_text")
    op.drop_column("query_logs", "tier")
    op.drop_table("analytics_daily")
