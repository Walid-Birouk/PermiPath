"""Decouple fixed journey-stage and nationality enums and add `domain` metadata (D-029).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_SOURCE_TYPES = "'law', 'treaty', 'fact_sheet', 'prefecture', 'case_law'"
_NEW_SOURCE_TYPES = (
    "'law', 'treaty', 'fact_sheet', 'prefecture', 'case_law', "
    "'eu_directive', 'circular', 'collective_agreement'"
)
_DOMAINS = "'immigration', 'labor', 'tax', 'social', 'civil_status', 'general'"
_OLD_STAGES = "'arriving', 'renewing', 'working', 'finishing', 'job_offer', 'settling'"
_OLD_PERMITS = (
    "'vls_ts_etudiant', 'cst_etudiant', 'csp_etudiant', 'rece', 'cst_salarie', "
    "'csp_salarie', 'talent_salarie_qualifie', 'stage_etudiant', 'cr_etudiant', "
    "'cr_salarie', 'cr_10_ans'"
)
_OLD_TOPICS = (
    "'work_limit', 'resources', 'deadline', 'fee', 'duration', 'salary_threshold', "
    "'residence_requirement', 'internship', 'documents'"
)
_SLUG = "^[a-z0-9_]+$"


def upgrade() -> None:
    op.add_column(
        "chunks",
        sa.Column("domain", sa.Text, nullable=False, server_default="immigration"),
    )
    op.add_column(
        "chunk_versions",
        sa.Column("domain", sa.Text, nullable=False, server_default="immigration"),
    )
    op.create_check_constraint("ck_chunks_domain", "chunks", f"domain IN ({_DOMAINS})")
    op.create_index(
        "ix_chunks_domain_filters", "chunks", ["domain", "nationality_scope", "source_type"]
    )

    op.drop_constraint("ck_chunks_source_type", "chunks", type_="check")
    op.create_check_constraint(
        "ck_chunks_source_type", "chunks", f"source_type IN ({_NEW_SOURCE_TYPES})"
    )
    op.drop_constraint("ck_changelog_source_type", "changelog", type_="check")
    op.create_check_constraint(
        "ck_changelog_source_type", "changelog", f"source_type IN ({_NEW_SOURCE_TYPES})"
    )
    op.drop_constraint("ck_rules_source_type", "rules", type_="check")
    op.create_check_constraint(
        "ck_rules_source_type", "rules", f"source_type IN ({_NEW_SOURCE_TYPES})"
    )

    op.drop_constraint("ck_chunks_nationality_scope", "chunks", type_="check")
    op.create_check_constraint(
        "ck_chunks_nationality_scope", "chunks", f"nationality_scope ~ '{_SLUG}'"
    )
    op.drop_constraint("ck_rules_nationality_scope", "rules", type_="check")
    op.create_check_constraint(
        "ck_rules_nationality_scope", "rules", f"nationality_scope ~ '{_SLUG}'"
    )

    op.drop_constraint("ck_chunks_stages", "chunks", type_="check")
    op.drop_constraint("ck_query_logs_stage", "query_logs", type_="check")
    op.create_check_constraint(
        "ck_query_logs_stage",
        "query_logs",
        f"journey_stage IS NULL OR journey_stage ~ '{_SLUG}'",
    )

    op.drop_constraint("ck_rules_permit", "rules", type_="check")
    op.create_check_constraint("ck_rules_permit", "rules", f"permit ~ '{_SLUG}'")
    op.drop_constraint("ck_rules_topic", "rules", type_="check")
    op.create_check_constraint("ck_rules_topic", "rules", f"topic ~ '{_SLUG}'")
    op.drop_constraint("ck_rules_stage", "rules", type_="check")
    op.create_check_constraint("ck_rules_stage", "rules", f"stage ~ '{_SLUG}'")


def downgrade() -> None:
    op.drop_constraint("ck_rules_stage", "rules", type_="check")
    op.create_check_constraint("ck_rules_stage", "rules", f"stage IN ({_OLD_STAGES})")
    op.drop_constraint("ck_rules_topic", "rules", type_="check")
    op.create_check_constraint("ck_rules_topic", "rules", f"topic IN ({_OLD_TOPICS})")
    op.drop_constraint("ck_rules_permit", "rules", type_="check")
    op.create_check_constraint("ck_rules_permit", "rules", f"permit IN ({_OLD_PERMITS})")

    op.drop_constraint("ck_query_logs_stage", "query_logs", type_="check")
    op.create_check_constraint(
        "ck_query_logs_stage",
        "query_logs",
        f"journey_stage IS NULL OR journey_stage IN ({_OLD_STAGES})",
    )
    op.create_check_constraint(
        "ck_chunks_stages",
        "chunks",
        f"journey_stages <@ ARRAY[{_OLD_STAGES}]::text[]",
    )

    op.drop_constraint("ck_rules_nationality_scope", "rules", type_="check")
    op.create_check_constraint(
        "ck_rules_nationality_scope", "rules", "nationality_scope IN ('all', 'algerian')"
    )
    op.drop_constraint("ck_chunks_nationality_scope", "chunks", type_="check")
    op.create_check_constraint(
        "ck_chunks_nationality_scope", "chunks", "nationality_scope IN ('all', 'algerian')"
    )

    op.drop_constraint("ck_rules_source_type", "rules", type_="check")
    op.create_check_constraint(
        "ck_rules_source_type", "rules", f"source_type IN ({_OLD_SOURCE_TYPES})"
    )
    op.drop_constraint("ck_changelog_source_type", "changelog", type_="check")
    op.create_check_constraint(
        "ck_changelog_source_type", "changelog", f"source_type IN ({_OLD_SOURCE_TYPES})"
    )
    op.drop_constraint("ck_chunks_source_type", "chunks", type_="check")
    op.create_check_constraint(
        "ck_chunks_source_type", "chunks", f"source_type IN ({_OLD_SOURCE_TYPES})"
    )

    op.drop_index("ix_chunks_domain_filters", table_name="chunks")
    op.drop_constraint("ck_chunks_domain", "chunks", type_="check")
    op.drop_column("chunk_versions", "domain")
    op.drop_column("chunks", "domain")
