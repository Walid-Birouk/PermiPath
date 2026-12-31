"""Applies the migrations to a disposable database and checks the resulting schema.

Destructive: runs `downgrade base`. Only runs when TEST_DATABASE_URL is set.
"""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text

from app.config import Settings, get_settings

pytestmark = pytest.mark.db

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
BACKEND_DIR = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {
    "chunks",
    "chunk_versions",
    "changelog",
    "query_logs",
    "chunk_terms",
    "term_idf",
    "doc_stats",
}


def test_schema_has_expected_tables(migrated_engine: Engine) -> None:
    tables = inspect(migrated_engine).get_table_names()
    assert EXPECTED_TABLES.issubset(tables)
    # Accounts live in Supabase Auth now (D-044): no local `users` table.
    assert "users" not in tables


def test_query_logs_column_set(migrated_engine: Engine) -> None:
    """D-044: query_logs carries the product-debugging columns (question text, rewritten
    query, top score, cited sources, outcome, feedback — 30-day rolling retention) next to
    the original metadata columns. A test asserts the exact set so no column is added or
    dropped unnoticed."""
    columns = {c["name"] for c in inspect(migrated_engine).get_columns("query_logs")}
    assert columns == {
        "id",
        "created_at",
        "journey_stage",
        "retrieved_chunk_ids",
        "latency_ms",
        "prompt_tokens",
        "completion_tokens",
        "eval_flags",
        "tier",
        "question_text",
        "rewritten_query",
        "top_score",
        "cited_sources",
        "outcome",
        "feedback",
    }


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("tier", "bogus", "ck_query_logs_tier"),
        ("outcome", "bogus", "ck_query_logs_outcome"),
        ("feedback", "meh", "ck_query_logs_feedback"),
    ],
)
def test_query_logs_enforces_tier_outcome_feedback_constraints(
    migrated_engine: Engine, column: str, value: str, constraint: str
) -> None:
    with pytest.raises(Exception, match=constraint), migrated_engine.begin() as conn:
        conn.execute(text(f"INSERT INTO query_logs ({column}) VALUES (:v)"), {"v": value})


def test_query_logs_accepts_the_full_debugging_row(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO query_logs (tier, question_text, rewritten_query, top_score,"
                " cited_sources, outcome, feedback, journey_stage)"
                " VALUES ('account', 'Ma question ?', 'question réécrite', 0.87,"
                ' \'[{"n": 1, "ref": "law:L1", "title": "CESEDA", "url": "https://x"}]\'::jsonb,'
                " 'ok', 'up', 'renewing')"
            )
        )
        row = conn.execute(
            text(
                "SELECT tier, question_text, top_score, outcome, feedback,"
                " jsonb_array_length(cited_sources) FROM query_logs"
            )
        ).one()
    assert tuple(row) == ("account", "Ma question ?", 0.87, "ok", "up", 1)


def test_chunk_tsv_is_generated_with_language_config(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text,"
                " lang, journey_stages, fetched_at, content_hash)"
                " VALUES ('t:1:0', 'fact_sheet', 'F0000', 0, 'Titre', 'https://example.test',"
                " 'Les étudiants renouvellent leurs titres', 'fr', ARRAY['renewing'], :now, 'h')"
            ),
            {"now": datetime.now(UTC)},
        )
        matched = conn.execute(
            text("SELECT count(*) FROM chunks WHERE tsv @@ plainto_tsquery('french', 'étudiant')")
        ).scalar_one()
    assert matched == 1


def test_chunk_accepts_unscoped_stages_and_domain_defaults_to_immigration(
    migrated_engine: Engine,
) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text,"
                " lang, journey_stages, nationality_scope, fetched_at, content_hash)"
                " VALUES ('t:1:1', 'eu_directive', '2021-1883', 1, 'T', 'u', 'x', 'fr',"
                " ARRAY['blue_card'], 'tunisian', now(), 'h')"
            )
        )
        domain = conn.execute(text("SELECT domain FROM chunks WHERE id = 't:1:1'")).scalar_one()
    assert domain == "immigration"


def test_chunk_metadata_defaults_to_official_and_all(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text,"
                " lang, fetched_at, content_hash)"
                " VALUES ('t:2:0', 'law', 'LEGIARTI000000000001', 0, 'T', 'u', 'x', 'fr',"
                " now(), 'h')"
            )
        )
        row = conn.execute(
            text("SELECT authority, nationality_scope, prefecture FROM chunks WHERE id = 't:2:0'")
        ).one()
    assert tuple(row) == ("official", "all", None)


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("source_type", "sp_sheet", "ck_chunks_source_type"),
        ("authority", "forum", "ck_chunks_authority"),
        ("nationality_scope", "Bad Scope!", "ck_chunks_nationality_scope"),
        ("domain", "invalid_domain", "ck_chunks_domain"),
    ],
)
def test_chunk_rejects_unknown_metadata(
    migrated_engine: Engine, column: str, value: str, constraint: str
) -> None:
    values = {
        "source_type": "law",
        "authority": "official",
        "nationality_scope": "all",
        "domain": "immigration",
    }
    values[column] = value
    with pytest.raises(Exception, match=constraint), migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, authority, nationality_scope, domain,"
                " source_id, chunk_index, title, url, text, lang, fetched_at, content_hash)"
                " VALUES ('t:3:0', :source_type, :authority, :nationality_scope, :domain, 'S', 0,"
                " 'T', 'u', 'x', 'fr', now(), 'h')"
            ),
            values,
        )


def test_upgrade_remaps_existing_source_types(monkeypatch: pytest.MonkeyPatch) -> None:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    get_settings.cache_clear()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    engine = create_engine(Settings(database_url=TEST_DATABASE_URL).database_url)
    insert = text(
        "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text, lang,"
        " fetched_at, content_hash) VALUES (:id, :st, :id, 0, 'T', 'u', 'x', 'fr', now(), 'h')"
    )
    try:
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "0001")
        with engine.begin() as conn:
            conn.execute(
                insert, [{"id": "a", "st": "ceseda_article"}, {"id": "b", "st": "sp_sheet"}]
            )
        command.upgrade(cfg, "0002")
        with engine.begin() as conn:
            result = conn.execute(text("SELECT id, source_type FROM chunks")).all()
        rows = {str(row[0]): str(row[1]) for row in result}
        assert rows == {"a": "law", "b": "fact_sheet"}
    finally:
        engine.dispose()
        command.downgrade(cfg, "base")
        get_settings.cache_clear()


def test_settling_stage_is_accepted(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text,"
                " lang, journey_stages, fetched_at, content_hash)"
                " VALUES ('t:4:0', 'fact_sheet', 'F0000', 0, 'T', 'u', 'x', 'fr',"
                " ARRAY['job_offer', 'settling'], now(), 'h')"
            )
        )
        conn.execute(text("INSERT INTO query_logs (journey_stage) VALUES ('settling')"))


def test_case_law_source_type_is_accepted(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url, text,"
                " lang, journey_stages, fetched_at, content_hash)"
                " VALUES ('case_law:CETATEXT0:0', 'case_law', 'CETATEXT0', 0, 'T', 'u', 'x',"
                " 'fr', ARRAY['finishing'], now(), 'h')"
            )
        )


def test_every_table_has_row_level_security(migrated_engine: Engine) -> None:
    """No table may be reachable through the Supabase Data API (D-022): a new table must be
    created with RLS enabled (and its client-role grants revoked on Supabase)."""
    with migrated_engine.connect() as conn:
        without_rls = (
            conn.execute(
                text(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity"
                )
            )
            .scalars()
            .all()
        )
    assert without_rls == []


def test_search_context_and_bm25_stats_migration(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chunks (id, source_type, source_id, chunk_index, title, url,"
                " search_context, text, lang, fetched_at, content_hash)"
                " VALUES ('t:ctx:0', 'fact_sheet', 'F2209', 0, 'VPF', 'u',"
                " 'Époux conjoint de français vie privée et familiale',"
                " 'Carte de séjour pluriannuelle.', 'fr', now(), 'h1')"
            )
        )
        matched = conn.execute(
            text("SELECT count(*) FROM chunks WHERE tsv @@ plainto_tsquery('french', 'époux')")
        ).scalar_one()
        conn.execute(text("SELECT refresh_bm25_stats()"))
        stats = conn.execute(text("SELECT n_docs, avg_len FROM doc_stats")).one()
        tsv_len = conn.execute(text("SELECT tsv_len FROM chunks WHERE id = 't:ctx:0'")).scalar_one()
    assert matched == 1
    assert stats[0] == 1 and stats[1] > 0
    assert tsv_len > 0


def test_refresh_bm25_stats_not_executable_by_public_or_client_roles(
    migrated_engine: Engine,
) -> None:
    """D-022: `public.refresh_bm25_stats()` must not be callable by PUBLIC or Supabase client
    roles through PostgREST."""
    with migrated_engine.connect() as conn:
        public_exec = conn.execute(
            text(
                "SELECT has_function_privilege("
                "'public', 'public.refresh_bm25_stats()', 'EXECUTE')"
            )
        ).scalar_one()
        assert public_exec is False

        existing_client_roles = (
            conn.execute(
                text(
                    "SELECT rolname FROM pg_roles"
                    " WHERE rolname IN ('anon', 'authenticated', 'service_role')"
                )
            )
            .scalars()
            .all()
        )
        for role in existing_client_roles:
            role_exec = conn.execute(
                text(
                    "SELECT has_function_privilege(:role, 'public.refresh_bm25_stats()', 'EXECUTE')"
                ),
                {"role": role},
            ).scalar_one()
            assert role_exec is False, f"{role} must not have EXECUTE on refresh_bm25_stats()"
