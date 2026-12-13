"""The treaty floor in `rag.search` (D-037 follow-up).

When a bilateral treaty regime governs, `TREATY_FLOOR` treaty chunks are kept at the head of
the final pool, ahead of general fact_sheet/law chunks. The source-type-aware per-source
caps (`MAX_PER_FACT_SHEET` vs `MAX_PER_SOURCE`) are covered in `test_precedence.py`.
"""

from dataclasses import dataclass, field
from datetime import date

from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.search import TREATY_FLOOR, diversify, search


def _chunk(
    source_type: str,
    source_id: str,
    idx: int,
    scope: str = "all",
    score: float = 0.9,
) -> RetrievedChunk:
    return RetrievedChunk(
        f"{source_type}:{source_id}:{idx}",
        source_type,
        source_id,
        f"Titre {source_id}",
        f"https://example.test/{source_id}",
        "Texte fictif.",
        scope,
        "official",
        score - idx * 0.01,
        idx + 1,
        idx + 1,
    )


def test_diversify_treaty_floor_keeps_treaty_chunks_ahead_of_a_flooding_sheet() -> None:
    # A governing treaty (here: partial exclusivity, Tunisia 1988): the first TREATY_FLOOR
    # slots are treaty chunks even though a huge fact sheet outranks them in fusion.
    pool = [_chunk("fact_sheet", "F2208", i, score=1.0) for i in range(8)]
    pool += [
        _chunk("treaty", f"accord-tn:article-{i}", 0, scope="tunisian", score=0.5) for i in range(4)
    ]
    result = diversify(pool, limit=10, treaty_floor=TREATY_FLOOR)
    assert [c.source_type for c in result[:TREATY_FLOOR]] == ["treaty"] * TREATY_FLOOR
    assert sum(c.source_type == "treaty" for c in result) >= TREATY_FLOOR
    # The flooding sheet is still capped, not erased: backfill keeps it present.
    assert any(c.source_id == "F2208" for c in result)


@dataclass
class _RecordingRetriever:
    """Returns the chunks matching the filter scopes, recording each fetch's regime scope."""

    chunks: list[RetrievedChunk]
    scopes: list[tuple[str, ...]] = field(default_factory=list)

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: object = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        self.scopes.append(filters.nationality_scopes)
        found = [
            c
            for c in self.chunks
            if c.nationality_scope in filters.nationality_scopes
            and (filters.source_types is None or c.source_type in filters.source_types)
        ]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


def test_search_with_retrieval_regimes_merges_regime_pools() -> None:
    """Phase 3: `search(retrieval_regimes=[...])` (from `TurnPlan.retrieval_regimes`) runs one
    hybrid search per regime and merges the pools — a partial regime (moroccan_1987) keeps
    its treaty chunks alongside the general CESEDA chunks (balanced dual bucket intact)."""
    treaty = _chunk("treaty", "accord-ma:article-1", 0, scope="moroccan", score=0.6)
    general_sheet = _chunk("fact_sheet", "F2208", 0, scope="all", score=0.9)
    retriever = _RecordingRetriever([treaty, general_sheet])
    found = search(
        retriever,
        "Quelle carte pour un Marocain ?",
        False,
        date(2026, 11, 27),
        retrieval_regimes=["moroccan_1987", "general"],
    )
    ids = [c.id for c in found.chunks]
    assert treaty.id in ids and general_sheet.id in ids
    # The primary (first) regime's decision governs the merged pool: agreement first.
    assert found.decision.regime_id == "moroccan_1987"
    assert found.decision.governing == "agreement"
    assert ids[0] == treaty.id
    # Both regime scopes were queried (moroccan scope union + general scope).
    assert ("all", "moroccan") in retriever.scopes
    assert ("all",) in retriever.scopes


def test_search_regime_id_kwarg_still_works_for_evals() -> None:
    """Backward compat: the legacy `regime_id=` keyword (used by evals/retrievers.py) is
    equivalent to `retrieval_regimes=[regime_id]` and returns a single-regime result."""
    treaty = _chunk("treaty", "accord-ma:article-1", 0, scope="moroccan", score=0.6)
    retriever = _RecordingRetriever([treaty, _chunk("fact_sheet", "F2208", 0, scope="all")])
    found = search(
        retriever,
        "Quelle carte pour un Marocain ?",
        False,
        date(2026, 11, 27),
        regime_id="moroccan_1987",
    )
    assert found.decision.regime_id == "moroccan_1987"
    assert any(c.id == treaty.id for c in found.chunks)
    assert all(s == ("all", "moroccan") for s in retriever.scopes)
