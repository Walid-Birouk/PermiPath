"""Compiled-SQL check for the lexical query preprocessing — no database required.

The BM25 ranking itself is exercised end-to-end against a real database in the db-marked
`test_retrieval.py`; here only the deterministic query rewrite is asserted.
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


def test_lexical_splits_slashes_before_stemming() -> None:
    sql = _lexical_sql("titre/séjour étudiant")
    assert "to_tsvector(CAST('french' AS REGCONFIG), 'titre séjour étudiant')" in sql
