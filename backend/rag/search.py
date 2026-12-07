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
MAX_PER_TREATY = 2
"""At most this many chunks from one treaty instrument (the agreement a `treaty:` chunk's
`source_id` starts with, e.g. `accord:article-7`) in the final pool: a governing agreement has
many articles and must not crowd out the procedure sheets alongside it."""


def _treaty_instrument_key(chunk: RetrievedChunk) -> str | None:
    """Grouping key of a treaty chunk (the instrument part of `source_id`), or None for
    non-treaty chunks, so `diversify` can cap chunks per agreement instead of per article."""
    if chunk.source_type != "treaty":
        return None
    return chunk.source_id.split(":", 1)[0]


def diversify(
    chunks: Sequence[RetrievedChunk],
    limit: int,
    max_per_source: int = MAX_PER_SOURCE,
    *,
    max_per_treaty: int | None = None,
) -> list[RetrievedChunk]:
    """Keep at most `max_per_source` chunks per `source_ref` and, when `max_per_treaty` is set,
    at most that many chunks per treaty instrument, preserving rank order; backfill from
    overflow only if fewer than `limit` chunks pass the caps."""
    kept: list[RetrievedChunk] = []
    overflow: list[RetrievedChunk] = []
    counts: dict[str, int] = {}
    treaty_counts: dict[str, int] = {}
    for chunk in chunks:
        instrument = _treaty_instrument_key(chunk)
        if counts.get(chunk.source_ref, 0) >= max_per_source or (
            max_per_treaty is not None
            and instrument is not None
            and treaty_counts.get(instrument, 0) >= max_per_treaty
        ):
            overflow.append(chunk)
            continue
        kept.append(chunk)
        counts[chunk.source_ref] = counts.get(chunk.source_ref, 0) + 1
        if instrument is not None:
            treaty_counts[instrument] = treaty_counts.get(instrument, 0) + 1
    return [*kept, *overflow][:limit]


class Retriever(Protocol):
    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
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
    stage: str | None = None,
    retrieval_query: str | None = None,
) -> SearchResult:
    """Hybrid retrieval under data-driven precedence. `nationality_iso` (the user's
    country, ISO alpha-2) attaches the unindexed-bilateral-agreement caveat to the
    decision when that country has a non-indexed Franco-bilateral agreement (D-033).
    `retrieval_query` overrides only the French lexical query sent to the retriever (a
    standalone French query resolving follow-ups from history) while `precedence.decide`
    keeps running on `question` and the vector ranking keeps embedding `question`;
    `stage` softly boosts chunks tagged with that journey stage."""
    decision = precedence.decide(
        question, algerian, regime_id=regime_id, nationality_iso=nationality_iso
    )
    # The retrieval override reaches only the French lexical ranking; the vector ranking
    # always embeds the original question (multilingual mistral-embed handles English).
    lexical = retrieval_query.strip() if retrieval_query and retrieval_query.strip() else None

    def fetch(
        filters: Filters, depth: int, query_vector: Sequence[float] | None = None
    ) -> RetrievalResult:
        if lexical is not None:
            return retriever.retrieve(
                question, filters, depth=depth, query_vector=query_vector, lexical_query=lexical
            )
        return retriever.retrieve(question, filters, depth=depth, query_vector=query_vector)

    stages = (stage,) if stage else None
    scopes: tuple[str, ...] = (
        ("all", decision.nationality_scope) if decision.nationality_scope != "all" else ("all",)
    )
    result = fetch(
        Filters(nationality_scopes=scopes, domains=domains, in_force_on=on, journey_stages=stages),
        depth * 2,
    )
    chunks = result.chunks
    tokens = result.embedding_tokens
    if decision.governing == "agreement":
        treaty = fetch(
            Filters(
                nationality_scopes=scopes,
                source_types=("treaty",),
                domains=domains,
                in_force_on=on,
                journey_stages=stages,
            ),
            precedence.GOVERNING_CANDIDATES,
            result.query_vector,
        )
        case_law = fetch(
            Filters(
                nationality_scopes=scopes,
                source_types=("case_law",),
                domains=domains,
                in_force_on=on,
                journey_stages=stages,
            ),
            precedence.CASE_LAW_CANDIDATES,
            result.query_vector,
        )
        chunks = precedence.merge(chunks, [*treaty.chunks, *case_law.chunks])
        tokens += treaty.embedding_tokens + case_law.embedding_tokens
    # Complete-exclusivity treaties (e.g. the Algerian agreement) flood the pool with many
    # articles of one instrument: cap them so procedure sheets (F2733/F2728) keep slots.
    # Partial-exclusivity treaties stay uncapped so a governing article (e.g. the
    # franco-tunisian article-11) is never crowded out.
    max_per_treaty = MAX_PER_TREATY if decision.exclusivity == "complete" else None
    return SearchResult(
        diversify(
            precedence.order(chunks, decision),
            depth,
            max_per_source=MAX_PER_SOURCE,
            max_per_treaty=max_per_treaty,
        ),
        decision,
        tokens,
    )
