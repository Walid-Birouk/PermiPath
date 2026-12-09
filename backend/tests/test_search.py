"""The treaty floor in `rag.search` (D-037 follow-up).

When a bilateral treaty regime governs, `TREATY_FLOOR` treaty chunks are kept at the head of
the final pool, ahead of general fact_sheet/law chunks. The source-type-aware per-source
caps (`MAX_PER_FACT_SHEET` vs `MAX_PER_SOURCE`) are covered in `test_precedence.py`.
"""

from rag.retrieval import RetrievedChunk
from rag.search import TREATY_FLOOR, diversify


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
