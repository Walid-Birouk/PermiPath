"""Add contextual retrieval prefix columns and pure-SQL Okapi BM25 stats tables.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TSV = (
    "to_tsvector(CASE lang WHEN 'en' THEN 'english'::regconfig ELSE 'french'::regconfig END, "
    "translate(coalesce(title, '') || ' ' || text, '/', ' '))"
)
_NEW_TSV = (
    "to_tsvector(CASE lang WHEN 'en' THEN 'english'::regconfig ELSE 'french'::regconfig END, "
    "translate(coalesce(title, '') || ' ' || coalesce(search_context, '') || ' ' || text, "
    "'/', ' '))"
)

_REVOKE_NEW_TABLES = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    REVOKE ALL ON TABLE public.chunk_terms FROM anon, authenticated, service_role;
    REVOKE ALL ON TABLE public.term_idf FROM anon, authenticated, service_role;
    REVOKE ALL ON TABLE public.doc_stats FROM anon, authenticated, service_role;
  END IF;
END
$$;
"""

_REFRESH_BM25_FUNCTION = """
CREATE OR REPLACE FUNCTION refresh_bm25_stats() RETURNS void
LANGUAGE plpgsql
AS $$
DECLARE
  total_docs INTEGER;
BEGIN
  TRUNCATE chunk_terms, term_idf, doc_stats;

  INSERT INTO chunk_terms (chunk_id, lexeme, tf)
  SELECT
    c.id,
    t.lexeme,
    GREATEST(COALESCE(cardinality(t.positions), 1), 1)::integer
  FROM chunks c,
  LATERAL unnest(c.tsv) AS t(lexeme, positions, weights);

  UPDATE chunks c
  SET tsv_len = COALESCE(sub.dl, 0)
  FROM (
    SELECT c2.id, SUM(ct.tf)::integer AS dl
    FROM chunks c2
    LEFT JOIN chunk_terms ct ON ct.chunk_id = c2.id
    GROUP BY c2.id
  ) sub
  WHERE c.id = sub.id;

  SELECT COUNT(*)::integer INTO total_docs FROM chunks;

  INSERT INTO term_idf (lexeme, ndoc, idf)
  SELECT
    ct.lexeme,
    COUNT(*)::integer AS df,
    ln(1.0 + ((total_docs::double precision - COUNT(*) + 0.5) / (COUNT(*) + 0.5)))
  FROM chunk_terms ct
  GROUP BY ct.lexeme;

  INSERT INTO doc_stats (singleton, n_docs, avg_len)
  SELECT
    TRUE,
    total_docs,
    GREATEST(COALESCE(AVG(tsv_len)::double precision, 1.0), 1.0)
  FROM chunks;
END;
$$;
"""


def upgrade() -> None:
    op.add_column("chunks", sa.Column("search_context", sa.Text(), nullable=True))
    op.add_column("chunks", sa.Column("search_context_hash", sa.Text(), nullable=True))
    op.add_column(
        "chunks",
        sa.Column("tsv_len", sa.Integer(), server_default="0", nullable=False),
    )

    op.drop_index("ix_chunks_tsv", table_name="chunks")
    op.drop_column("chunks", "tsv")
    op.add_column("chunks", sa.Column("tsv", TSVECTOR, sa.Computed(_NEW_TSV, persisted=True)))
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")

    op.create_table(
        "chunk_terms",
        sa.Column("lexeme", sa.Text(), primary_key=True),
        sa.Column(
            "chunk_id",
            sa.Text(),
            sa.ForeignKey("chunks.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("tf", sa.Integer(), nullable=False),
    )
    op.create_index(
        "ix_chunk_terms_lexeme_tf",
        "chunk_terms",
        ["lexeme", "chunk_id"],
        postgresql_include=["tf"],
    )
    op.create_index("ix_chunk_terms_chunk_id", "chunk_terms", ["chunk_id"])
    op.execute("ALTER TABLE public.chunk_terms ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "term_idf",
        sa.Column("lexeme", sa.Text(), primary_key=True),
        sa.Column("ndoc", sa.Integer(), nullable=False),
        sa.Column("idf", sa.Double(), nullable=False),
    )
    op.execute("ALTER TABLE public.term_idf ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "doc_stats",
        sa.Column(
            "singleton",
            sa.Boolean(),
            server_default=sa.text("true"),
            primary_key=True,
        ),
        sa.Column("n_docs", sa.Integer(), nullable=False),
        sa.Column("avg_len", sa.Double(), nullable=False),
        sa.CheckConstraint("singleton", name="ck_doc_stats_singleton"),
    )
    op.execute("ALTER TABLE public.doc_stats ENABLE ROW LEVEL SECURITY")
    op.execute(_REVOKE_NEW_TABLES)

    op.execute(_REFRESH_BM25_FUNCTION)
    op.execute("SELECT refresh_bm25_stats()")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS refresh_bm25_stats()")
    op.drop_table("doc_stats")
    op.drop_table("term_idf")
    op.drop_index("ix_chunk_terms_chunk_id", table_name="chunk_terms")
    op.drop_index("ix_chunk_terms_lexeme_tf", table_name="chunk_terms")
    op.drop_table("chunk_terms")

    op.drop_index("ix_chunks_tsv", table_name="chunks")
    op.drop_column("chunks", "tsv")
    op.add_column("chunks", sa.Column("tsv", TSVECTOR, sa.Computed(_OLD_TSV, persisted=True)))
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")

    op.drop_column("chunks", "tsv_len")
    op.drop_column("chunks", "search_context_hash")
    op.drop_column("chunks", "search_context")
