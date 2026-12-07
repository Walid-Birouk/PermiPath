"""Compiled-SQL checks for the Okapi BM25 lexical ranking — no database required.

`HybridRetriever._lexical` builds the `q` CTE and evaluates `q.arr` through a scalar
subquery for an InitPlan lookup against `chunk_terms`, `term_idf`, and `doc_stats`.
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


def test_lexical_bm25_uses_scalar_subquery_and_stats_tables() -> None:
    sql = _lexical_sql("carte de séjour étudiant")
    assert "(SELECT q.arr FROM q)" in sql
    assert "CAST((SELECT q.arr FROM q) AS TEXT[])" in sql
    assert "JOIN chunk_terms ON chunk_terms.chunk_id = chunks.id" in sql
    assert "LEFT OUTER JOIN term_idf ON term_idf.lexeme = chunk_terms.lexeme" in sql
    assert "SELECT doc_stats.avg_len FROM doc_stats" in sql
    assert "GROUP BY chunks.id ORDER BY" in sql
    assert "DESC, chunks.id" in sql


def test_lexical_splits_slashes_before_stemming() -> None:
    sql = _lexical_sql("titre/séjour étudiant")
    assert "to_tsvector(CAST('french' AS REGCONFIG), 'titre séjour étudiant')" in sql
