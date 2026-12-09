"""ORM models. The Alembic migrations in `db/migrations/versions/` are the source of truth
for the schema; these models mirror them for application code."""

from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 1024
"""Output dimension of `mistral-embed`."""

SOURCE_TYPES = (
    "law",
    "treaty",
    "fact_sheet",
    "prefecture",
    "case_law",
    "eu_directive",
    "circular",
    "collective_agreement",
)
DOMAINS = ("immigration", "labor", "tax", "social", "civil_status", "general")
AUTHORITIES = ("official", "secondary")
NATIONALITY_SCOPES = ("all", "algerian", "tunisian", "moroccan", "eu_eea")
JOURNEY_STAGES = ("arriving", "renewing", "working", "finishing", "job_offer", "settling")
_SLUG_RE = "^[a-z0-9_]+$"
RULE_PERMITS = (
    "vls_ts_etudiant",
    "cst_etudiant",
    "csp_etudiant",
    "rece",
    "cst_salarie",
    "cst_travailleur_temporaire",
    "csp_salarie",
    "talent_salarie_qualifie",
    "talent_chercheur",
    "carte_bleue_europeenne",
    "stage_etudiant",
    "visiteur",
    "vpf",
    "regroupement_familial",
    "naturalisation",
    "entrepreneur",
    "cr_etudiant",
    "cr_salarie",
    "cr_10_ans",
    "cr_tunisien_10_ans",
    "cr_marocain_10_ans",
    "cr_ld_ue",
    "eu_family",
)
RULE_TOPICS = (
    "work_limit",
    "resources",
    "deadline",
    "fee",
    "duration",
    "salary_threshold",
    "residence_requirement",
    "internship",
    "documents",
    "language_requirement",
    "family_resources",
    "contract_duration",
)
LANGS = ("fr", "en")
CHANGE_TYPES = ("added", "modified", "removed")
REVIEW_STATUSES = ("pending", "reviewed", "rejected")

TSV_EXPRESSION = (
    "to_tsvector(CASE lang WHEN 'en' THEN 'english'::regconfig ELSE 'french'::regconfig END, "
    "translate(coalesce(title, '') || ' ' || coalesce(search_context, '') || ' ' || text, "
    "'/', ' '))"
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _subset(column: str, values: tuple[str, ...]) -> str:
    return f"{column} <@ ARRAY[{', '.join(repr(v) for v in values)}]::text[]"


class Base(DeclarativeBase):
    pass


class Chunk(Base):
    """Current version of a retrievable passage from an official source."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", "chunk_index", name="uq_chunks_source_pos"),
        CheckConstraint(_in("source_type", SOURCE_TYPES), name="ck_chunks_source_type"),
        CheckConstraint(_in("domain", DOMAINS), name="ck_chunks_domain"),
        CheckConstraint(_in("lang", LANGS), name="ck_chunks_lang"),
        CheckConstraint(_in("authority", AUTHORITIES), name="ck_chunks_authority"),
        CheckConstraint(f"nationality_scope ~ '{_SLUG_RE}'", name="ck_chunks_nationality_scope"),
        Index("ix_chunks_filters", "nationality_scope", "source_type"),
        Index("ix_chunks_domain_filters", "domain", "nationality_scope", "source_type"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    chunk_index: Mapped[int] = mapped_column(Integer)
    domain: Mapped[str] = mapped_column(Text, server_default="immigration")
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    lang: Mapped[str] = mapped_column(Text)
    authority: Mapped[str] = mapped_column(Text, server_default="official")
    nationality_scope: Mapped[str] = mapped_column(Text, server_default="all")
    prefecture: Mapped[str | None] = mapped_column(Text)
    journey_stages: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    procedure_tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    in_force_from: Mapped[date | None] = mapped_column(Date)
    in_force_to: Mapped[date | None] = mapped_column(Date)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(Text)
    search_context: Mapped[str | None] = mapped_column(Text)
    search_context_hash: Mapped[str | None] = mapped_column(Text)
    tsv_len: Mapped[int] = mapped_column(Integer, server_default="0")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChunkVersion(Base):
    """Snapshot of a superseded chunk, kept for the changelog diff. No embedding is stored."""

    __tablename__ = "chunk_versions"
    __table_args__ = (UniqueConstraint("chunk_id", "content_hash", name="uq_chunk_versions"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chunk_id: Mapped[str] = mapped_column(Text, index=True)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    chunk_index: Mapped[int] = mapped_column(Integer)
    domain: Mapped[str] = mapped_column(Text, server_default="immigration")
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    lang: Mapped[str] = mapped_column(Text)
    authority: Mapped[str] = mapped_column(Text, server_default="official")
    nationality_scope: Mapped[str] = mapped_column(Text, server_default="all")
    prefecture: Mapped[str | None] = mapped_column(Text)
    journey_stages: Mapped[list[str]] = mapped_column(ARRAY(Text))
    procedure_tags: Mapped[list[str]] = mapped_column(ARRAY(Text))
    in_force_from: Mapped[date | None] = mapped_column(Date)
    in_force_to: Mapped[date | None] = mapped_column(Date)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content_hash: Mapped[str] = mapped_column(Text)
    superseded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ChangelogEntry(Base):
    """A detected change in an official source, published only once reviewed."""

    __tablename__ = "changelog"
    __table_args__ = (
        CheckConstraint(_in("source_type", SOURCE_TYPES), name="ck_changelog_source_type"),
        CheckConstraint(_in("change_type", CHANGE_TYPES), name="ck_changelog_change_type"),
        CheckConstraint(_in("status", REVIEW_STATUSES), name="ck_changelog_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    chunk_id: Mapped[str | None] = mapped_column(Text)
    change_type: Mapped[str] = mapped_column(Text)
    old_hash: Mapped[str | None] = mapped_column(Text)
    new_hash: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class QueryLog(Base):
    """Per-request log on a 30-day rolling retention (purged by `app.retention`; AGENTS.md
    rule 5 as amended, D-044): the question text, rewritten retrieval query, top retrieval
    score, cited sources, outcome and thumbs feedback are kept for product debugging and
    auto-purged after 30 days. The table stays RLS-locked and unreachable from Supabase
    client roles (D-022); the raw IP and the account id are never stored here."""

    __tablename__ = "query_logs"
    __table_args__ = (
        CheckConstraint(
            f"journey_stage IS NULL OR journey_stage ~ '{_SLUG_RE}'",
            name="ck_query_logs_stage",
        ),
        CheckConstraint(_in("tier", ("anon", "account")), name="ck_query_logs_tier"),
        CheckConstraint(
            _in("outcome", ("ok", "refused", "rate_limited", "error")),
            name="ck_query_logs_outcome",
        ),
        CheckConstraint(
            "feedback IS NULL OR feedback IN ('up', 'down')", name="ck_query_logs_feedback"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    tier: Mapped[str] = mapped_column(Text, server_default="anon")
    """Which rate-limit tier answered: `anon` or `account` (Supabase Auth user)."""
    question_text: Mapped[str | None] = mapped_column(Text)
    rewritten_query: Mapped[str | None] = mapped_column(Text)
    top_score: Mapped[float | None] = mapped_column(Double)
    cited_sources: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    outcome: Mapped[str] = mapped_column(Text, server_default="ok")
    """`ok` | `refused` (spend cap) | `rate_limited` | `error`."""
    feedback: Mapped[str | None] = mapped_column(Text)
    """Thumbs up/down from `POST /feedback`; first vote wins, NULL until voted."""
    journey_stage: Mapped[str | None] = mapped_column(Text)
    retrieved_chunk_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    eval_flags: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")


class Rule(Base):
    """One sourced fact of the journey (`sources/rules.yaml`, build step 5). `quote` is verbatim
    from the source; the agent uses only rows with `verified_at` set."""

    __tablename__ = "rules"
    __table_args__ = (
        CheckConstraint(f"permit ~ '{_SLUG_RE}'", name="ck_rules_permit"),
        CheckConstraint(f"topic ~ '{_SLUG_RE}'", name="ck_rules_topic"),
        CheckConstraint(f"nationality_scope ~ '{_SLUG_RE}'", name="ck_rules_nationality_scope"),
        CheckConstraint(f"stage ~ '{_SLUG_RE}'", name="ck_rules_stage"),
        CheckConstraint(_in("source_type", SOURCE_TYPES), name="ck_rules_source_type"),
        CheckConstraint(
            "(verified_by IS NULL) = (verified_at IS NULL)", name="ck_rules_verification"
        ),
        Index("ix_rules_lookup", "nationality_scope", "permit", "topic"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    permit: Mapped[str] = mapped_column(Text)
    nationality_scope: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(Text)
    label_fr: Mapped[str] = mapped_column(Text)
    label_en: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    source_title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    source_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    """`fetched_at` of the source chunk the quote was checked against."""
    verified_by: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[date | None] = mapped_column(Date)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UsageCounter(Base):
    """Questions per visitor per day for the rate limit. `visitor` is an HMAC of the client IP
    keyed with a daily salt: not linkable across days; rows of past days are deleted."""

    __tablename__ = "usage_counters"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    visitor: Mapped[str] = mapped_column(Text, primary_key=True)
    questions: Mapped[int] = mapped_column(Integer, server_default="0")


class AnalyticsDaily(Base):
    """Aggregate-only daily analytics for `/usage`: distinct visitors, questions served and
    refusals. No visitor hash, IP, account id or any user text is ever stored in it
    (AGENTS.md, rule 5)."""

    __tablename__ = "analytics_daily"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    visitors: Mapped[int] = mapped_column(Integer, server_default="0")
    questions: Mapped[int] = mapped_column(Integer, server_default="0")
    refused: Mapped[int] = mapped_column(Integer, server_default="0")


class OfficeCache(Base):
    """TTL cache for DINUM API Géo + API Annuaire local prefecture lookups, keyed by INSEE
    commune code. Holds public administration metadata only (zero user data)."""

    __tablename__ = "office_cache"

    commune_code: Mapped[str] = mapped_column(Text, primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ToolCache(Base):
    """Shared Postgres TTL cache for read-only public API tools (D-029). Keys are public reference
    identifiers (`siren:...`, `smic:current`), never user PII."""

    __tablename__ = "tool_cache"

    tool_name: Mapped[str] = mapped_column(Text, primary_key=True)
    cache_key: Mapped[str] = mapped_column(Text, primary_key=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TensionJob(Base):
    """Official regional shortage occupations (Arrêté du 21 mai 2025, NOR TSSD2508346A)."""

    __tablename__ = "tension_jobs"

    region_code: Mapped[str] = mapped_column(Text, primary_key=True)
    rome_code: Mapped[str] = mapped_column(Text, primary_key=True, index=True)
    fap_code: Mapped[str] = mapped_column(Text)
    job_label: Mapped[str] = mapped_column(Text)
    region_name: Mapped[str] = mapped_column(Text)
    arrete_nor: Mapped[str] = mapped_column(Text)
    arrete_date: Mapped[date] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(Text)


class ChunkTerm(Base):
    """Per-chunk stemmed term frequencies derived from `chunks.tsv` for Okapi BM25."""

    __tablename__ = "chunk_terms"
    __table_args__ = (
        Index(
            "ix_chunk_terms_lexeme_tf",
            "lexeme",
            "chunk_id",
            postgresql_include=["tf"],
        ),
        Index("ix_chunk_terms_chunk_id", "chunk_id"),
    )

    lexeme: Mapped[str] = mapped_column(Text, primary_key=True)
    chunk_id: Mapped[str] = mapped_column(
        Text, ForeignKey("chunks.id", ondelete="CASCADE"), primary_key=True
    )
    tf: Mapped[int] = mapped_column(Integer)


class TermIdf(Base):
    """Corpus-wide inverse document frequency for each stemmed lexeme in `chunks.tsv`."""

    __tablename__ = "term_idf"

    lexeme: Mapped[str] = mapped_column(Text, primary_key=True)
    ndoc: Mapped[int] = mapped_column(Integer)
    idf: Mapped[float] = mapped_column(Double)


class DocStats(Base):
    """Singleton corpus stats (`n_docs`, `avg_len`) for Okapi BM25 length normalization."""

    __tablename__ = "doc_stats"
    __table_args__ = (CheckConstraint("singleton", name="ck_doc_stats_singleton"),)

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default="true")
    n_docs: Mapped[int] = mapped_column(Integer)
    avg_len: Mapped[float] = mapped_column(Double)
