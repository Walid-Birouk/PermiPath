"""Revoke PUBLIC and Supabase client-role EXECUTE privileges on `refresh_bm25_stats()`.

In PostgreSQL, `CREATE FUNCTION` grants `EXECUTE` to `PUBLIC` by default, and migration 0007's
`ALTER DEFAULT PRIVILEGES ... REVOKE ALL ON FUNCTIONS FROM anon, authenticated, service_role`
does not revoke the implicit `PUBLIC` grant inherited by client roles. Revoking `EXECUTE` from
`PUBLIC` and each Supabase client role closes the PostgREST RPC exposure while keeping the
function owner (used by direct `DATABASE_URL` ingestion) unaffected (D-022).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REVOKE_CLIENT_ROLES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    REVOKE EXECUTE ON FUNCTION public.refresh_bm25_stats() FROM anon;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    REVOKE EXECUTE ON FUNCTION public.refresh_bm25_stats() FROM authenticated;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    REVOKE EXECUTE ON FUNCTION public.refresh_bm25_stats() FROM service_role;
  END IF;
END
$$;
"""


def upgrade() -> None:
    op.execute("REVOKE EXECUTE ON FUNCTION public.refresh_bm25_stats() FROM PUBLIC")
    op.execute(_REVOKE_CLIENT_ROLES)


def downgrade() -> None:
    """Revoked Data API grants are not restored (they were never used)."""
