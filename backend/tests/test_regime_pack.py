"""Tests for the deterministic Regime Pack (CAG) layer (rag/regime_pack.py) and its
merge into the graph's retrieval result.

Chunk texts and figures are made up (AGENTS.md, rule 6). No DB: a fake pack source.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest

from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.graph import Deps, build_graph
from rag.precedence import decide
from rag.regime_pack import REGIME_PACKS, merge_pack, pack_context, select_pack_chunks
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.search import SearchResult

ON = date(2026, 11, 27)


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    from app.config import get_settings

    get_settings.cache_clear()


def _chunk(
    chunk_id: str, text: str, source_type: str, scope: str = "all", score: float = 0.5
) -> RetrievedChunk:
    parts = chunk_id.split(":")
    return RetrievedChunk(
        id=chunk_id,
        source_type=source_type,
        source_id=":".join(parts[1:-1]),
        title=f"Titre {chunk_id}",
        url=f"https://example.test/{chunk_id}",
        text=text,
        nationality_scope=scope,
        authority="official",
        score=score,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


GENERAL_SHEET = _chunk("fact_sheet:F9999:0", "Règle générale fictive.", "fact_sheet")
ARTICLE_7 = _chunk(
    "treaty:accord-franco-algerien-1968:article-7:0",
    "Article 7 fictif du traité.",
    "treaty",
    "algerian",
)
F2733 = _chunk(
    "fact_sheet:F2733:10",
    "Autorisation de travail fictive (fiche F2733).",
    "fact_sheet",
    "algerian",
)
F2215 = _chunk(
    "fact_sheet:F2215:0", "Certificat fictif d'un an (fiche F2215).", "fact_sheet", "algerian"
)
R5221_20 = _chunk("law:LEGIARTI000018495606:0", "Article R. 5221-20 fictif.", "law")
ARRETE_3 = _chunk(
    "law:arrete-2021-04-01-autorisation-travail:article-3:0",
    "Pièces fictives de l'arrêté du 1er avril 2021, article 3.",
    "law",
)


class _FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        found = [
            c
            for c in self.chunks
            if c.nationality_scope in filters.nationality_scopes
            and (filters.source_types is None or c.source_type in filters.source_types)
        ]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


class _FakeAnswerer:
    def __init__(self) -> None:
        self.seen_chunks: list[list[str]] = []

    def answer(
        self,
        question: str,
        lang: Any,
        chunks: Sequence[RetrievedChunk],
        decision: Any,
        rules: Sequence[Any] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[Any] = (),
    ) -> DraftAnswer:
        self.seen_chunks.append([c.id for c in chunks])
        first = chunks[0].id if chunks else GENERAL_SHEET.id
        return DraftAnswer(
            declined=False,
            sentences=[AnswerSentence("Réponse fictive.", (first,))],
        )


class _FakePackSource:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks
        self.calls: list[tuple[str, str]] = []

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]:
        self.calls.append((regime_id, context))
        return list(self.chunks)


# --------------------------------------------------------------------- unit: merge
def test_merge_pack_dedups_by_chunk_id_and_keeps_retrieval_version() -> None:
    decision = decide("question fictive", True, regime_id="algerian_1968")
    retrieved = SearchResult([GENERAL_SHEET, F2733], decision, 5)
    pack = [F2733, F2215, R5221_20, ARRETE_3]  # F2733 already retrieved
    merged, added = merge_pack(retrieved, pack)
    ids = [c.id for c in merged.chunks]
    assert ids.count(F2733.id) == 1
    assert set(added) == {F2215.id, R5221_20.id, ARRETE_3.id}
    # Governing treaty/agreement chunks still rank first after precedence re-order.
    assert ids[0] == F2733.id or merged.chunks[0].source_type in ("treaty", "fact_sheet")


def test_pack_context_work_vs_core() -> None:
    assert pack_context("job_offer", "immigration") == "work"
    assert pack_context("working", None) == "work"
    assert pack_context(None, "labor") == "work"
    assert pack_context("renewing", "immigration") == "core"
    assert pack_context(None, None) == "core"


def test_algerian_work_pack_contains_the_required_sources() -> None:
    entries = REGIME_PACKS["algerian_1968"]["work"]
    refs = {f"{st}:{sid}" for st, sid, _ in entries}
    assert "treaty:accord-franco-algerien-1968:article-7" in refs
    assert "fact_sheet:F2733" in refs
    assert "fact_sheet:F2215" in refs
    assert "law:LEGIARTI000018495606" in refs  # R. 5221-20
    assert any(r.startswith("law:arrete-2021-04-01-autorisation-travail:") for r in refs)
    # The governing sources are flagged `core`: they are guaranteed pack inclusion.
    core_refs = {f"{st}:{sid}" for st, sid, core in entries if core}
    assert core_refs == {
        "treaty:accord-franco-algerien-1968:article-7",
        "fact_sheet:F2733",
        "fact_sheet:F2215",
        "law:LEGIARTI000018495606",  # R. 5221-20
        "law:arrete-2021-04-01-autorisation-travail:article-3",
    }


def _row(source_type: str, source_id: str, index: int, text: str) -> Any:
    from db.models import Chunk

    return Chunk(
        id=f"{source_type}:{source_id}:{index}",
        source_type=source_type,
        source_id=source_id,
        chunk_index=index,
        title=f"Titre {source_id}",
        url=f"https://example.test/{source_id}",
        text=text,
    )


def test_select_pack_chunks_guarantees_core_sources_under_tiny_budget() -> None:
    entries = REGIME_PACKS["algerian_1968"]["work"]
    rows = [
        _row("treaty", "accord-franco-algerien-1968:article-7", 0, "x" * 5000),
        _row("fact_sheet", "F2733", 0, "y" * 5000),
        _row("fact_sheet", "F2733", 1, "y" * 5000),
        _row("fact_sheet", "F2215", 0, "z" * 5000),
        _row("law", "LEGIARTI000018495606", 0, "r" * 5000),  # R. 5221-20
        _row("law", "arrete-2021-04-01-autorisation-travail:article-3", 0, "a" * 5000),
        _row("law", "LEGIARTI000018495608", 0, "n" * 5000),  # R. 5221-21 (non-core)
    ]
    # Budget fits only one 5000-char chunk, yet every core source must appear once.
    selected = select_pack_chunks(rows, entries, max_chunks=10, budget_chars=6000)
    refs = {f"{r.source_type}:{r.source_id}" for r in selected}
    assert refs == {
        "treaty:accord-franco-algerien-1968:article-7",
        "fact_sheet:F2733",
        "fact_sheet:F2215",
        "law:LEGIARTI000018495606",
        "law:arrete-2021-04-01-autorisation-travail:article-3",
    }
    # Non-core R. 5221-21 is excluded by the budget; F2733's second chunk too.
    assert "law:LEGIARTI000018495608" not in refs


def test_select_pack_chunks_hard_caps_and_skips_over_budget() -> None:
    entries = REGIME_PACKS["algerian_1968"]["work"]
    rows = [
        _row("treaty", "accord-franco-algerien-1968:article-7", i, "t" * 100) for i in range(8)
    ] + [_row("fact_sheet", "F2733", 0, "f" * 9000)]
    selected = select_pack_chunks(rows, entries, max_chunks=3, budget_chars=12_000)
    assert len(selected) == 3  # hard chunk cap wins over budget
    # Over-budget non-core chunks are skipped, not fatal; core sources stay guaranteed.
    selected2 = select_pack_chunks(rows, entries, max_chunks=10, budget_chars=500)
    ids2 = [r.id for r in selected2]
    assert ids2[0] == "treaty:accord-franco-algerien-1968:article-7:0"
    assert "fact_sheet:F2733:0" in ids2  # core: admitted even though 9000 chars > budget
    # Non-core additions respect the 500-char budget (title + text).
    non_core_cost = sum(
        len(r.title or "") + len(r.text or "")
        for r in selected2
        if f"{r.source_type}:{r.source_id}" != "treaty:accord-franco-algerien-1968:article-7"
        and f"{r.source_type}:{r.source_id}" != "fact_sheet:F2733"
    )
    assert non_core_cost <= 500
    assert len(selected2) < 10  # far below the hard cap


# --------------------------------------------------------------------- graph wiring
def test_regime_pack_merged_on_algerian_work_query() -> None:
    pack = [ARTICLE_7, F2733, F2215, R5221_20, ARRETE_3]
    source = _FakePackSource(pack)
    answerer = _FakeAnswerer()
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), answerer, pack_source=source))
    state = graph.invoke(
        {
            "question": "Je suis algérien étudiant avec une offre d'emploi, puis-je travailler ?",
            "on": ON,
            "nationality": "algerian",
            "stage": "job_offer",
        }
    )
    assert ("algerian_1968", "work") in source.calls
    chunk_ids = [c.id for c in state["search"].chunks]
    for expected in (F2215.id, R5221_20.id, ARRETE_3.id, F2733.id):
        assert expected in chunk_ids
    assert set(state["regime_pack_chunk_ids"]) == {c.id for c in pack}
    # The answerer saw the merged context (pack chunks included).
    assert F2215.id in answerer.seen_chunks[-1]


def test_no_pack_for_general_regime_or_without_source() -> None:
    source = _FakePackSource([F2215])
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer(), pack_source=source))
    state = graph.invoke({"question": "Quels sont les titres de séjour ?", "on": ON})
    assert state["regime_pack_chunk_ids"] == []
    assert source.calls == []

    graph2 = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer()))
    state2 = graph2.invoke(
        {"question": "Je suis algérien, que puis-je faire ?", "on": ON, "nationality": "algerian"}
    )
    assert state2["regime_pack_chunk_ids"] == []


def test_select_pack_chunks_core_sources_not_starved_by_many_chunks() -> None:
    """A high-priority core source with many chunks must not consume the chunk cap before
    later core sources get their guaranteed first chunk."""
    entries = REGIME_PACKS["algerian_1968"]["work"]
    rows = (
        [_row("treaty", "accord-franco-algerien-1968:article-7", i, "t" * 100) for i in range(8)]
        + [_row("fact_sheet", "F2733", 0, "f" * 100)]
        + [_row("fact_sheet", "F2215", 0, "c" * 100)]
        + [_row("law", "LEGIARTI000018495606", 0, "r" * 100)]  # R. 5221-20
        + [_row("law", "arrete-2021-04-01-autorisation-travail:article-3", 0, "a" * 100)]
    )
    selected = select_pack_chunks(rows, entries, max_chunks=10, budget_chars=100_000)
    refs = [f"{r.source_type}:{r.source_id}" for r in selected]
    for core in (
        "treaty:accord-franco-algerien-1968:article-7",
        "fact_sheet:F2733",
        "fact_sheet:F2215",
        "law:LEGIARTI000018495606",
        "law:arrete-2021-04-01-autorisation-travail:article-3",
    ):
        assert core in refs
    assert len(selected) == 10  # hard cap still applies to the filler chunks
