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
"""Default cap: at most this many chunks from one source (`source_ref`) in the final pool when
other sources are available. Legal texts (`treaty`, `law`, `case_law`) keep this cap — a
complete-exclusivity treaty or a multi-article legal answer needs several chunks from one
source."""
MAX_PER_FACT_SHEET = 2
"""Service-Public fact sheets can be very large (F2208 alone has 94 chunks): they are capped
lower than legal texts so one sheet cannot crowd the final pool (golden_v3 governing-first
regressions on 10-year-card queries)."""
SOURCE_TYPE_MAX_PER_SOURCE: dict[str, int] = {
    "fact_sheet": MAX_PER_FACT_SHEET,
    "treaty": MAX_PER_SOURCE,
    "law": MAX_PER_SOURCE,
    "case_law": MAX_PER_SOURCE,
}
TREATY_FLOOR = 3
"""When a bilateral treaty regime governs (complete or partial exclusivity) and treaty chunks
are present in the candidate pool, at least this many treaty chunks are kept at the head of
the final pool, ahead of general `fact_sheet`/`law` chunks, so `precedence.order` holds
structurally for any treaty instead of depending on fusion rank."""
MAX_PER_TREATY = 3
"""At most this many chunks from one treaty instrument (the agreement a `treaty:` chunk's
`source_id` starts with, e.g. `accord:article-7`) in the final pool when other sources are
available. Complete exclusivity keeps up to 3 articles, so a base article (e.g. the Algerian
`article-7`) is not evicted behind its amendments (`article-7-ter` / `article-7-bis`) while
slots remain for case law and procedure sheets."""
PARTIAL_TREATY_SLOTS = 4
"""Treaty chunks kept in the final pool under a partial-exclusivity regime (Tunisia 1988 /
Morocco 1987): enough agreement articles to cover the rule, leaving the other slots to the
CESEDA/Service-Public sources that govern the points the agreement does not regulate."""


def _treaty_instrument_key(chunk: RetrievedChunk) -> str | None:
    """Grouping key of a treaty chunk (the instrument part of `source_id`), or None for
    non-treaty chunks, so `diversify` can cap chunks per agreement instead of per article."""
    if chunk.source_type != "treaty":
        return None
    return chunk.source_id.split(":", 1)[0]


def _cap_for(source_type: str, default: int) -> int:
    """Per-source-type chunk cap: `SOURCE_TYPE_MAX_PER_SOURCE` when listed, else `default`."""
    return SOURCE_TYPE_MAX_PER_SOURCE.get(source_type, default)


def diversify(
    chunks: Sequence[RetrievedChunk],
    limit: int,
    max_per_source: int = MAX_PER_SOURCE,
    *,
    max_per_treaty: int | None = None,
    treaty_floor: int = 0,
) -> list[RetrievedChunk]:
    """Keep at most `max_per_source` chunks per `source_ref` (source-type-aware: fact sheets are
    capped at `MAX_PER_FACT_SHEET`) and, when `max_per_treaty` is set, at most that many chunks
    per treaty instrument, preserving rank order; backfill from overflow only if fewer than
    `limit` chunks pass the caps. When `treaty_floor` > 0, up to that many `treaty` chunks (in
    rank order, respecting the caps) are additionally kept at the head of the result, ahead of
    `fact_sheet`/`law` chunks."""
    kept: list[RetrievedChunk] = []
    overflow: list[RetrievedChunk] = []
    floor: list[RetrievedChunk] = []
    counts: dict[str, int] = {}
    treaty_counts: dict[str, int] = {}
    for chunk in chunks:
        instrument = _treaty_instrument_key(chunk)
        if counts.get(chunk.source_ref, 0) >= _cap_for(chunk.source_type, max_per_source) or (
            max_per_treaty is not None
            and instrument is not None
            and treaty_counts.get(instrument, 0) >= max_per_treaty
        ):
            overflow.append(chunk)
            continue
        if treaty_floor > 0 and chunk.source_type == "treaty" and len(floor) < treaty_floor:
            floor.append(chunk)
        else:
            kept.append(chunk)
        counts[chunk.source_ref] = counts.get(chunk.source_ref, 0) + 1
        if instrument is not None:
            treaty_counts[instrument] = treaty_counts.get(instrument, 0) + 1
    return [*floor, *kept, *overflow][:limit]


def _balanced_dual_bucket(
    chunks: Sequence[RetrievedChunk],
    limit: int,
    residual_source_id: str | None = None,
    *,
    max_per_source: int = MAX_PER_SOURCE,
    treaty_floor: int = 0,
) -> list[RetrievedChunk]:
    """Balanced dual-bucket selection for a partial-exclusivity regime: `PARTIAL_TREATY_SLOTS`
    treaty chunks (the residual non-impediment clause always among them) plus general chunks
    fill the rest, backfilling from the overflow only when a bucket runs short. The treaty
    bucket always keeps at least `treaty_floor` chunks when that many are available."""
    if limit <= 0:
        return []
    # The floor only raises the bucket up to half the limit, so the depth scaling
    # (e.g. 2 treaty slots at depth 5) is preserved at small depths.
    treaty_slots = max(
        min(PARTIAL_TREATY_SLOTS, max(1, limit // 2)), min(treaty_floor, max(1, limit // 2))
    )

    def _split(
        pool: list[RetrievedChunk],
    ) -> tuple[list[RetrievedChunk], list[RetrievedChunk]]:
        kept: list[RetrievedChunk] = []
        unused: list[RetrievedChunk] = []
        counts: dict[str, int] = {}
        for chunk in pool:
            if counts.get(chunk.source_ref, 0) >= _cap_for(chunk.source_type, max_per_source):
                unused.append(chunk)
            else:
                kept.append(chunk)
                counts[chunk.source_ref] = counts.get(chunk.source_ref, 0) + 1
        return kept, unused

    treaty: list[RetrievedChunk] = []
    general: list[RetrievedChunk] = []
    for chunk in chunks:
        (treaty if chunk.source_type == "treaty" else general).append(chunk)
    treaty_kept, treaty_unused = _split(treaty)
    general_kept, general_unused = _split(general)

    treaty_bucket = treaty_kept[:treaty_slots]
    treaty_overflow = treaty_kept[treaty_slots:] + treaty_unused
    # The treaty's residual clause (the article deferring the rest to CESEDA) always stays:
    # it tells which points the general sources govern.
    if residual_source_id is not None and all(
        c.source_id != residual_source_id for c in treaty_bucket
    ):
        candidate = next(
            (c for c in treaty_overflow if c.source_id == residual_source_id),
            None,
        )
        if candidate is None:
            candidate = next((c for c in chunks if c.source_id == residual_source_id), None)
        if candidate is not None:
            treaty_overflow = [c for c in treaty_overflow if c.id != candidate.id]
            if len(treaty_bucket) < treaty_slots:
                treaty_bucket.append(candidate)
            else:
                treaty_overflow.insert(0, treaty_bucket.pop())
                treaty_bucket.append(candidate)

    general_slots = limit - len(treaty_bucket)
    general_bucket = general_kept[:general_slots]
    general_overflow = general_kept[general_slots:] + general_unused

    combined = treaty_bucket + general_bucket
    if len(combined) < limit:
        combined = [
            *combined,
            *(general_overflow + treaty_overflow)[: limit - len(combined)],
        ]
    return combined


def _filter_eu_out_of_regime(
    chunks: Sequence[RetrievedChunk], decision: precedence.PrecedenceDecision
) -> list[RetrievedChunk]:
    """Drop third-country immigration chunks when EU free-movement sources govern the pool.

    Under an `eu_free_movement` regime, a general CESEDA/Service-Public immigration chunk
    scoped to `all` describes permits that do not apply to an EU/EEA/Swiss citizen. It is
    dropped only when at least one EU-governed chunk is present (a directive or a chunk of
    the regime's nationality scope); chunks of other domains (`labor`, `tax`, `social`,
    `civil_status`, ...) always stay so EU citizens still receive SMIC, labor, tax and
    prefecture evidence. Any other regime, or a pool with no EU-governed chunk, is returned
    unchanged.
    """
    if precedence.get_regime(decision.regime_id).exclusivity != "eu_free_movement":
        return list(chunks)
    eu_governed = any(
        c.nationality_scope == decision.nationality_scope or c.source_type == "eu_directive"
        for c in chunks
    )
    if not eu_governed:
        return list(chunks)
    return [
        c
        for c in chunks
        if not (
            c.domain == "immigration"
            and c.nationality_scope == "all"
            and c.source_type != "eu_directive"
        )
    ]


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
    """Best first, after precedence; at most `depth` before regime-pack merge."""
    decision: precedence.PrecedenceDecision
    embedding_tokens: int
    pool_chunks: tuple[RetrievedChunk, ...] = ()
    """The merged candidate pool as it stood after the treaty/case-law top-up and before
    precedence ordering and diversity caps (eval observability, e.g. pool recall)."""


def search(
    retriever: Retriever,
    question: str,
    algerian: bool,
    on: date,
    depth: int = DEPTH,
    *,
    regime_id: str | None = None,
    retrieval_regimes: Sequence[str] | None = None,
    domains: tuple[str, ...] | None = None,
    nationality_iso: str | None = None,
    stage: str | None = None,
    retrieval_query: str | None = None,
    topic_override: precedence.Topic | None = None,
    domain: str | None = None,
) -> SearchResult:
    """Hybrid retrieval under data-driven precedence.

    `retrieval_regimes` (Phase 3, from `TurnPlan.retrieval_regimes`) is the list of regimes
    to retrieve: each regime runs a full hybrid search and the per-regime pools are merged
    (deduplicated by chunk id, re-ordered by the primary — first — regime's precedence
    decision), so a partial-exclusivity regime (moroccan_1987 / tunisian_1988) retrieves its
    treaty chunks alongside the general CESEDA chunks without starving non-treaty topics.
    `regime_id` is kept for backward compatibility (evals/`retrievers.py`): it is equivalent
    to `retrieval_regimes=[regime_id]`; when both are given, `retrieval_regimes` wins.

    `nationality_iso` (the user's country, ISO alpha-2) attaches the
    unindexed-bilateral-agreement caveat to the decision when that country has a
    non-indexed Franco-bilateral agreement (D-033).
    `retrieval_query` overrides only the French lexical query sent to the retriever (a
    standalone French query resolving follow-ups from history) while `precedence.decide`
    keeps running on `question` and the vector ranking embeds both texts when they differ;
    `topic_override` (the LLM-extracted `intent_topic`) replaces the regex topic fallback
    in `precedence.decide`; `stage` softly boosts chunks tagged with that journey stage;
    `domain` (the inferred question domain) gates treaty regimes whose `governed_domains`
    do not contain it back to `general`."""
    regimes = list(retrieval_regimes) if retrieval_regimes else [regime_id]
    results = [
        _search_single(
            retriever,
            question,
            algerian,
            on,
            depth,
            regime_id=regime,
            domains=domains,
            nationality_iso=nationality_iso,
            stage=stage,
            retrieval_query=retrieval_query,
            topic_override=topic_override,
            domain=domain,
        )
        for regime in regimes
    ]
    if len(results) == 1:
        return results[0]
    # Merge the per-regime pools: deduplicate by chunk id, keep the primary (first)
    # regime's decision, and re-apply its deterministic precedence order so a governing
    # treaty chunk still ranks ahead of general CESEDA chunks in the merged pool.
    all_chunks: list[RetrievedChunk] = []
    seen_ids: set[str] = set()
    for result in results:
        for chunk in result.chunks:
            if chunk.id not in seen_ids:
                seen_ids.add(chunk.id)
                all_chunks.append(chunk)
    all_chunks.sort(key=lambda c: -c.score)
    ordered = _filter_eu_out_of_regime(
        precedence.order(all_chunks, results[0].decision), results[0].decision
    )
    pool_chunks: list[RetrievedChunk] = []
    seen_pool: set[str] = set()
    for result in results:
        for chunk in result.pool_chunks:
            if chunk.id not in seen_pool:
                seen_pool.add(chunk.id)
                pool_chunks.append(chunk)
    return SearchResult(
        chunks=_select_diverse(ordered, depth, results[0].decision),
        decision=results[0].decision,
        embedding_tokens=sum(r.embedding_tokens for r in results),
        pool_chunks=tuple(pool_chunks),
    )


def _select_diverse(
    ordered: list[RetrievedChunk],
    depth: int,
    decision: precedence.PrecedenceDecision,
) -> list[RetrievedChunk]:
    """Apply per-source, per-treaty, and treaty-floor caps for `decision`."""
    # A governing bilateral treaty (complete or partial exclusivity) always keeps a floor of
    # treaty chunks at the head of the final pool when treaty chunks were retrieved.
    treaty_floor = (
        TREATY_FLOOR
        if decision.exclusivity in ("complete", "partial")
        and decision.governing == "agreement"
        and any(c.source_type == "treaty" for c in ordered)
        else 0
    )
    if decision.exclusivity == "partial" and decision.governing == "agreement":
        # Balanced dual bucket: a few agreement articles (residual clause guaranteed) plus
        # the CESEDA/Service-Public chunks governing the points the agreement leaves to
        # French law.
        residual_id = precedence.get_regime(decision.regime_id).residual_clause_source_id
        return _balanced_dual_bucket(
            ordered, depth, residual_id, max_per_source=MAX_PER_SOURCE, treaty_floor=treaty_floor
        )
    # Complete-exclusivity treaties (e.g. the Algerian agreement) flood the pool with
    # many articles of one instrument: cap them so procedure sheets keep slots.
    max_per_treaty = MAX_PER_TREATY if decision.exclusivity == "complete" else None
    return diversify(
        ordered,
        depth,
        max_per_source=MAX_PER_SOURCE,
        max_per_treaty=max_per_treaty,
        treaty_floor=treaty_floor,
    )


def _search_single(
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
    topic_override: precedence.Topic | None = None,
    domain: str | None = None,
) -> SearchResult:
    """Single-regime hybrid retrieval under data-driven precedence (see `search`)."""
    decision = precedence.decide(
        question,
        algerian,
        regime_id=regime_id,
        nationality_iso=nationality_iso,
        topic_override=topic_override,
        domain=domain,
    )
    # When `retrieval_query` differs from `question`, `HybridRetriever` uses it for the
    # French lexical ranking and batches a dual-vector embed (splitting vector weight 0.5/0.5).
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
    # Fetch at least 40 candidates before `diversify` so a single multi-chunk fact sheet
    # cannot saturate the pool at `depth=10`, without inflating `depth=20` past 40.
    result = fetch(
        Filters(nationality_scopes=scopes, domains=domains, in_force_on=on, journey_stages=stages),
        max(depth * 2, 40),
    )
    chunks = result.chunks
    tokens = result.embedding_tokens
    if decision.governing == "agreement":
        # Partial-exclusivity agreements are small: fetch wide so the balanced dual-bucket
        # selection can always include the residual clause and the best-covering articles.
        treaty_limit = (
            precedence.PARTIAL_TREATY_CANDIDATES
            if decision.exclusivity == "partial"
            else precedence.GOVERNING_CANDIDATES
        )
        treaty = fetch(
            Filters(
                nationality_scopes=scopes,
                source_types=("treaty",),
                domains=domains,
                in_force_on=on,
                journey_stages=stages,
            ),
            treaty_limit,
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
    pool_chunks = tuple(chunks)
    ordered = _filter_eu_out_of_regime(precedence.order(chunks, decision), decision)
    final = _select_diverse(ordered, depth, decision)
    return SearchResult(final, decision, tokens, pool_chunks=pool_chunks)
