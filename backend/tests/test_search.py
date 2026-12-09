"""Source-type-aware diversity caps and the treaty floor in `rag.search` (D-037 follow-up).

`diversify` caps chunks per `source_ref`, source-type-aware: large Service-Public sheets
(e.g. 94-chunk F2208) get at most `MAX_PER_FACT_SHEET`, while `treaty`/`law`/`case_law` keep
`MAX_PER_SOURCE`. When a bilateral treaty regime governs, `TREATY_FLOOR` treaty chunks are
kept at the head of the final pool, ahead of general fact_sheet/law chunks.
"""

from dataclasses import dataclass, field
from datetime import date

from rag.precedence import decide
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.search import (
    MAX_PER_FACT_SHEET,
    MAX_PER_SOURCE,
    TREATY_FLOOR,
    diversify,
    search,
)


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


def test_diversify_caps_fact_sheet_at_two_while_treaty_and_law_keep_four() -> None:
    # One huge fact sheet floods the ranking; treaty articles of one instrument and law chunks
    # fill the rest. limit=10 is reachable without backfill, so the caps are observable.
    pool = (
        [_chunk("fact_sheet", "F2208", i, score=1.0) for i in range(8)]
        + [
            _chunk("treaty", f"accord:article-{i}", 0, scope="tunisian", score=0.8)
            for i in range(5)
        ]
        + [_chunk("law", f"LEGIARTI{i:08d}", 0, score=0.7) for i in range(5)]
    )
    result = diversify(pool, limit=10, max_per_treaty=4)
    sheets = [c for c in result if c.source_type == "fact_sheet"]
    treaties = [c for c in result if c.source_type == "treaty"]
    laws = [c for c in result if c.source_type == "law"]
    assert len(sheets) == MAX_PER_FACT_SHEET == 2
    assert len(treaties) == 4  # treaty keeps up to MAX_PER_SOURCE slots (instrument cap 4)
    assert len(laws) == MAX_PER_SOURCE == 4
    assert MAX_PER_SOURCE == 4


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
class _FakeRetriever:
    chunks: list[RetrievedChunk]
    filters: list[Filters] = field(default_factory=list)

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: object = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        self.filters.append(filters)
        found = [
            c
            for c in self.chunks
            if c.nationality_scope in filters.nationality_scopes
            and (filters.source_types is None or c.source_type in filters.source_types)
        ]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


def test_search_partial_regime_keeps_treaty_floor_against_a_large_fact_sheet() -> None:
    # Partial-exclusivity regime (tunisian_1988), rights question -> governing agreement.
    # A 94-chunk-style carte-de-résident sheet floods the pool; the treaty must still lead.
    pool = [_chunk("fact_sheet", "F2208", i, score=1.0) for i in range(10)]
    pool += [
        _chunk("treaty", f"accord-franco-tunisien-1988:article-{i}", 0, scope="tunisian", score=0.8)
        for i in (1, 3, 10, 11)
    ]
    pool += [_chunk("fact_sheet", f"F{i}", 0, score=0.6) for i in range(6)]
    result = search(
        _FakeRetriever(pool),
        "Un ressortissant tunisien salarié peut-il obtenir la carte de résident de 10 ans ?",
        algerian=False,
        on=date(2026, 12, 9),
        regime_id="tunisian_1988",
        nationality_iso="TN",
    )
    decision = result.decision
    assert decision.exclusivity == "partial" and decision.governing == "agreement"
    head = result.chunks[:TREATY_FLOOR]
    assert sum(c.source_type == "treaty" for c in head) == TREATY_FLOOR
    f2208 = [c for c in result.chunks if c.source_id == "F2208"]
    assert len(f2208) <= MAX_PER_FACT_SHEET
    tn = decide("Un Tunisien peut-il travailler ?", regime_id="tunisian_1988")
    assert tn.exclusivity == "partial"
