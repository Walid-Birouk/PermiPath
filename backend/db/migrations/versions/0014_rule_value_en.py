"""Add optional English display value (`value_en`) to the rules table.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rules", sa.Column("value_en", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("rules", "value_en")
