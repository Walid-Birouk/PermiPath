"""Retrieval as the app runs it: hybrid retrieval (D-016) followed by precedence (D-017).

Shared by the `retrieve` node of the graph and the `hybrid-precedence` eval pipeline, so the
evaluation measures the code that answers users.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from rag import precedence
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk

DEPTH = 10
MAX_PER_SOURCE = 4
"""At most this many chunks from one source (`source_ref`) in the final pool when other sources
are available: prevents large fact sheets (e.g. F2728, 55 chunks) from crowding out other
relevant sheets."""


def diversify(
    chunks: Sequence[RetrievedChunk], limit: int, max_per_source: int = MAX_PER_SOURCE
) -> list[RetrievedChunk]:
    """Keep at most `max_per_source` chunks per `source_ref`, preserving rank order; backfill
    from overflow only if fewer than `limit` chunks pass the cap."""
    kept: list[RetrievedChunk] = []
    overflow: list[RetrievedChunk] = []
    counts: dict[str, int] = {}
    for chunk in chunks:
        n = counts.get(chunk.source_ref, 0)
        if n < max_per_source:
            kept.append(chunk)
            counts[chunk.source_ref] = n + 1
        else:
            overflow.append(chunk)
    return [*kept, *overflow][:limit]


class Retriever(Protocol):
    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
    ) -> RetrievalResult: ...


@dataclass(frozen=True)
class SearchResult:
    chunks: list[RetrievedChunk]
    """Best first, after precedence; at most `depth`."""
    decision: precedence.PrecedenceDecision
    embedding_tokens: int


def search(
    retriever: Retriever,
    question: str,
    algerian: bool,
    on: date,
    depth: int = DEPTH,
    *,
    regime_id: str | None = None,
    domains: tuple[str, ...] | None = None,
    nationality_iso: str | None = None,
) -> SearchResult:
    """Hybrid retrieval under data-driven precedence. `nationality_iso` (the user's
    country, ISO alpha-2) attaches the unindexed-bilateral-agreement caveat to the
    decision when that country has a non-indexed Franco-bilateral agreement (D-033)."""
    decision = precedence.decide(
        question, algerian, regime_id=regime_id, nationality_iso=nationality_iso
    )
    scopes: tuple[str, ...] = (
        ("all", decision.nationality_scope) if decision.nationality_scope != "all" else ("all",)
    )
    result = retriever.retrieve(
        question,
        Filters(nationality_scopes=scopes, domains=domains, in_force_on=on),
        depth=depth * 2,
    )
    chunks = result.chunks
    tokens = result.embedding_tokens
    if decision.governing == "agreement":
        treaty = retriever.retrieve(
            question,
            Filters(
                nationality_scopes=scopes,
                source_types=("treaty",),
                domains=domains,
                in_force_on=on,
            ),
            depth=precedence.GOVERNING_CANDIDATES,
            query_vector=result.query_vector,
        )
        case_law = retriever.retrieve(
            question,
            Filters(
                nationality_scopes=scopes,
                source_types=("case_law",),
                domains=domains,
                in_force_on=on,
            ),
            depth=precedence.CASE_LAW_CANDIDATES,
            query_vector=result.query_vector,
        )
        chunks = precedence.merge(chunks, [*treaty.chunks, *case_law.chunks])
        tokens += treaty.embedding_tokens + case_law.embedding_tokens
    return SearchResult(diversify(precedence.order(chunks, decision), depth), decision, tokens)
