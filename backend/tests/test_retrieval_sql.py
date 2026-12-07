"""Compiled-SQL checks for the lexical ranking — no database required.

`HybridRetriever._lexical` builds the `q` CTE and must reference `q.arr` through a
scalar subquery in the `ORDER BY` matched-terms count: PostgreSQL 12+ inlines a CTE
that is referenced exactly once, so a direct column reference would push
`to_tsvector(question)` into the per-row `ORDER BY` subplan and re-evaluate it for
every candidate row. The scalar subquery gives the CTE a second reference site and
keeps it materialized.
"""

import re
from typing import cast

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg

from rag.embeddings import Embedder
from rag.retrieval import Filters, HybridRetriever


def _lexical_sql(question: str) -> str:
    retriever = HybridRetriever(engine=cast(Engine, None), embedder=cast(Embedder, None))
    # SQLAlchemy's generated PG dialect constructors carry no type information.
    compiled = retriever._lexical(question, Filters()).compile(
        dialect=PGDialect_psycopg(),  # type: ignore[no-untyped-call]
        compile_kwargs={"literal_binds": True},
    )
    return re.sub(r"\s+", " ", str(compiled))


def test_lexical_matched_terms_uses_scalar_subquery_over_cte() -> None:
    sql = _lexical_sql("carte de séjour étudiant")
    # The scalar subquery keeps `q` referenced twice, so PostgreSQL cannot inline it
    # into the ORDER BY subplan and re-evaluate to_tsvector(question) per row.
    assert "(SELECT q.arr FROM q)" in sql
    assert "CAST((SELECT q.arr FROM q) AS TEXT[])" in sql
    # The full-text query ORs the stemmed terms of the question.
    assert "to_tsquery(CAST('french' AS REGCONFIG)" in sql
    assert "' | '" in sql


def test_lexical_splits_slashes_before_stemming() -> None:
    sql = _lexical_sql("titre/séjour étudiant")
    assert "to_tsvector(CAST('french' AS REGCONFIG), 'titre séjour étudiant')" in sql
