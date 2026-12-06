"""Split slash-separated tokens before indexing chunks.tsv.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_TSV = (
    "to_tsvector(CASE lang WHEN 'en' THEN 'english'::regconfig ELSE 'french'::regconfig END, "
    "coalesce(title, '') || ' ' || text)"
)
_NEW_TSV = (
    "to_tsvector(CASE lang WHEN 'en' THEN 'english'::regconfig ELSE 'french'::regconfig END, "
    "translate(coalesce(title, '') || ' ' || text, '/', ' '))"
)


def upgrade() -> None:
    op.drop_index("ix_chunks_tsv", table_name="chunks")
    op.drop_column("chunks", "tsv")
    op.add_column("chunks", sa.Column("tsv", TSVECTOR, sa.Computed(_NEW_TSV, persisted=True)))
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_chunks_tsv", table_name="chunks")
    op.drop_column("chunks", "tsv")
    op.add_column("chunks", sa.Column("tsv", TSVECTOR, sa.Computed(_OLD_TSV, persisted=True)))
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")
