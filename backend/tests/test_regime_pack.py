"""Tests for the deterministic Regime Pack (CAG) layer (rag/regime_pack.py) and its
merge into the graph's retrieval result.

Chunk texts and figures are made up (AGENTS.md, rule 6). No DB: a fake pack source.
"""

from collections.abc import Sequence
from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, Literal, cast

import pytest

from rag import regime_pack
from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.graph import Deps, build_graph
from rag.precedence import decide
from rag.regime_pack import (
    MERGED_MAX_CHUNKS,
    REGIME_PACKS,
    PostgresRegimePackSource,
    merge_pack,
    select_pack_chunks,
)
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
        self.seen_pack_chunk_ids: list[tuple[str, ...]] = []
        self.seen_dossiers: list[Any] = []

    def answer(
        self,
        question: str,
        lang: Any,
        chunks: Sequence[RetrievedChunk],
        decision: Any,
        rules: Sequence[Any] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[Any] = (),
        dossier: Any = None,
        pack_chunk_ids: Any = (),
    ) -> DraftAnswer:
        self.seen_chunks.append([c.id for c in chunks])
        self.seen_pack_chunk_ids.append(tuple(pack_chunk_ids))
        self.seen_dossiers.append(dossier)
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
def test_merge_pack_dedups_by_chunk_id_and_keeps_full_pack_order() -> None:
    decision = decide("question fictive", True, regime_id="algerian_1968")
    retrieved = SearchResult([GENERAL_SHEET, F2733], decision, 5)
    pack = [F2733, F2215, R5221_20, ARRETE_3]  # F2733 already retrieved
    merged, pack_ids = merge_pack(retrieved, pack)
    ids = [c.id for c in merged.chunks]
    assert ids.count(F2733.id) == 1
    # Retrieved copy wins (preserves its real fusion score), while `pack_ids` keeps EVERY
    # pack chunk in deterministic pack priority order so `<regime_pack>` stays byte-identical
    # across requests (prefix cache) and never drops a retrieved core chunk out of the pack.
    f2733_merged = next(c for c in merged.chunks if c.id == F2733.id)
    assert f2733_merged.score == F2733.score
    assert pack_ids == [F2733.id, F2215.id, R5221_20.id, ARRETE_3.id]
    # Governing treaty/agreement chunks still rank first after precedence re-order.
    assert ids[0] == F2733.id or merged.chunks[0].source_type in ("treaty", "fact_sheet")


def test_merge_pack_caps_total_preserves_pack_order_and_drops_lowest_hybrid_tail() -> None:
    decision = decide("question fictive", True, regime_id="algerian_1968")
    pack = [
        _chunk(f"treaty:accord-franco-algerien-1968:article-{i}:0", f"T{i}", "treaty", "algerian")
        for i in range(1, 5)
    ]
    # 2 overlapping pack chunks + 8 distinct hybrid chunks (10 retrieved total).
    hybrid_only = [
        _chunk(f"fact_sheet:F900{i}:0", f"H{i}", "fact_sheet", "all", score=1.0 - i * 0.05)
        for i in range(8)
    ]
    retrieved = SearchResult([pack[0], pack[1], *hybrid_only], decision, 5)
    merged, pack_ids = merge_pack(retrieved, pack, max_chunks=8)
    ids = {c.id for c in merged.chunks}
    # (a) Total capped at max_chunks.
    assert len(merged.chunks) == 8
    # (b) Every pack_id preserved in exact deterministic pack order (prefix-cache invariant).
    assert pack_ids == [c.id for c in pack]
    assert set(pack_ids) <= ids
    # (c) Overlapping chunks do not consume hybrid slots: 4 pack + 4 non-pack hybrid kept.
    kept_hybrid = [c.id for c in merged.chunks if c.id not in set(pack_ids)]
    assert len(kept_hybrid) == 4
    # (d) Dropped chunks come strictly from the lowest-ranked non-pack hybrid tail.
    assert set(kept_hybrid) == {c.id for c in hybrid_only[:4]}
    assert {c.id for c in hybrid_only[4:]}.isdisjoint(ids)


def test_merge_pack_default_cap_bounds_worst_case_20_chunks_to_14() -> None:
    decision = decide("question fictive", False, regime_id="general")
    pack = [_chunk(f"law:L{i}:0", f"P{i}", "law", "all") for i in range(10)]
    hybrid = [
        _chunk(f"fact_sheet:F800{i}:0", f"H{i}", "fact_sheet", "all", score=1.0 - i * 0.05)
        for i in range(10)
    ]
    merged, pack_ids = merge_pack(SearchResult(hybrid, decision, 5), pack)
    assert len(merged.chunks) == MERGED_MAX_CHUNKS == 14
    assert pack_ids == [c.id for c in pack]
    assert set(pack_ids) <= {c.id for c in merged.chunks}


def test_merge_pack_when_pack_meets_or_exceeds_max_chunks_keeps_all_pack_and_zero_hybrid() -> None:
    decision = decide("question fictive", True, regime_id="algerian_1968")
    pack = [
        _chunk(f"treaty:accord-franco-algerien-1968:article-{i}:0", f"T{i}", "treaty", "algerian")
        for i in range(1, 6)
    ]
    hybrid = [_chunk(f"fact_sheet:F700{i}:0", f"H{i}", "fact_sheet", "all") for i in range(4)]

    # Equal: len(pack_ids) == max_chunks -> 5 pack, 0 hybrid.
    merged_eq, pack_ids_eq = merge_pack(SearchResult(hybrid, decision, 5), pack, max_chunks=5)
    assert len(merged_eq.chunks) == 5
    assert pack_ids_eq == [c.id for c in pack]
    assert {c.id for c in merged_eq.chunks} == set(pack_ids_eq)

    # Exceeds: len(pack_ids) > max_chunks -> all 5 pack chunks survive intact, 0 hybrid added.
    merged_gt, pack_ids_gt = merge_pack(SearchResult(hybrid, decision, 5), pack, max_chunks=3)
    assert len(merged_gt.chunks) == 5
    assert pack_ids_gt == [c.id for c in pack]
    assert {c.id for c in merged_gt.chunks} == set(pack_ids_gt)


def test_merge_pack_partial_exclusivity_keeps_residual_and_general_hybrid_chunks() -> None:
    """Under a partial-exclusivity agreement (`tunisian_1988`) with a full 10-chunk pack
    already supplying treaty coverage, extra non-pack treaty articles must NOT consume all
    remaining `hybrid_slots` and evict general CESEDA / Service-Public chunks."""
    decision = decide("Et si je change d'employeur ?", False, regime_id="tunisian_1988")
    assert decision.exclusivity == "partial"
    assert decision.governing == "agreement"

    # Full 10-chunk pack: treaty work articles + generic common-work chunks
    # (no article-11, no F15898).
    pack = [
        _chunk(
            "treaty:accord-franco-tunisien-1988:article-3:0",
            "Article 3 fictif.",
            "treaty",
            "tunisian",
        ),
        _chunk(
            "treaty:accord-franco-tunisien-1988:protocole-2008-article-2-3:0",
            "P2-3.",
            "treaty",
            "tunisian",
        ),
        _chunk(
            "treaty:accord-franco-tunisien-1988:protocole-2008-annexe-1:0",
            "Annexe 1.",
            "treaty",
            "tunisian",
        ),
        _chunk(
            "treaty:accord-franco-tunisien-1988:article-3-bis:0", "Art 3 bis.", "treaty", "tunisian"
        ),
        _chunk(
            "treaty:accord-franco-tunisien-1988:protocole-2008-article-2-2:0",
            "P2-2.",
            "treaty",
            "tunisian",
        ),
        *[_chunk(f"law:L522{i}:0", f"Code travail fictif {i}.", "law", "all") for i in range(5)],
    ]
    assert len(pack) == 10

    # Hybrid pool has 4 non-pack treaty chunks (including the configured residual clause article-11)
    # plus 4 general CESEDA / Service-Public employer-change chunks.
    residual = _chunk(
        "treaty:accord-franco-tunisien-1988:article-11:0",
        "Article 11 résiduel fictif.",
        "treaty",
        "tunisian",
        score=0.9,
    )
    extra_treaties = [
        _chunk(
            f"treaty:accord-franco-tunisien-1988:article-{n}:0",
            f"Art {n} fictif.",
            "treaty",
            "tunisian",
            score=0.85,
        )
        for n in (1, 5, 7)
    ]
    general_employer = [
        _chunk(
            "fact_sheet:F15898:6",
            "Changement d'employeur salarié fictif.",
            "fact_sheet",
            "all",
            score=0.95,
        ),
        _chunk(
            "fact_sheet:F15898:15",
            "Renouvellement salarié fictif.",
            "fact_sheet",
            "all",
            score=0.88,
        ),
        _chunk(
            "law:LEGIARTI000042771000:0",
            "CESEDA changement employeur fictif.",
            "law",
            "all",
            score=0.80,
        ),
        _chunk(
            "fact_sheet:F2728:12",
            "Autorisation travail nouvel employeur fictif.",
            "fact_sheet",
            "all",
            score=0.70,
        ),
    ]
    retrieved = SearchResult([residual, *extra_treaties, *general_employer], decision, 5)

    merged, pack_ids = merge_pack(retrieved, pack)
    ids = {c.id for c in merged.chunks}

    assert len(merged.chunks) == MERGED_MAX_CHUNKS == 14
    assert pack_ids == [c.id for c in pack]
    # Residual clause (configured in regimes.yaml) is preserved alongside 3 general-law chunks.
    assert residual.id in ids
    kept_general = [c.id for c in general_employer if c.id in ids]
    assert len(kept_general) == 3
    assert "fact_sheet:F15898:6" in kept_general
    assert "fact_sheet:F15898:15" in kept_general
    # Extra non-pack treaty articles did not evict the general-law chunks.
    assert {c.id for c in extra_treaties}.isdisjoint(ids)


def test_merge_pack_partial_residual_in_pack_gives_all_slots_to_general() -> None:
    decision = decide("Conditions carte 10 ans ?", False, regime_id="tunisian_1988")
    residual = _chunk(
        "treaty:accord-franco-tunisien-1988:article-11:0",
        "Article 11 résiduel fictif.",
        "treaty",
        "tunisian",
    )
    pack = [
        _chunk("treaty:accord-franco-tunisien-1988:article-1:0", "Art 1.", "treaty", "tunisian"),
        _chunk("treaty:accord-franco-tunisien-1988:article-10:0", "Art 10.", "treaty", "tunisian"),
        residual,
    ]
    extra_treaty = _chunk(
        "treaty:accord-franco-tunisien-1988:article-7:0", "Art 7.", "treaty", "tunisian"
    )
    general_chunks = [
        _chunk("fact_sheet:F2208:0", "Carte résident fictive.", "fact_sheet", "all", score=0.9),
        _chunk("fact_sheet:F15898:6", "Salarié fictif.", "fact_sheet", "all", score=0.8),
    ]
    merged, _ = merge_pack(
        SearchResult([extra_treaty, *general_chunks], decision, 5), pack, max_chunks=5
    )
    ids = {c.id for c in merged.chunks}
    assert len(merged.chunks) == 5
    assert {"fact_sheet:F2208:0", "fact_sheet:F15898:6"} <= ids
    assert extra_treaty.id not in ids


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


def test_answer_node_forwards_pack_ids_and_dossier_to_answerer() -> None:
    """Priority 1 wiring: the answerer receives the regime-pack chunk ids (so it can render
    the `<regime_pack>` block right after the static system prefix) and the merged dossier
    (so it can render the `<dossier>` block and trim history)."""
    pack = [ARTICLE_7, F2215]
    source = _FakePackSource(pack)
    answerer = _FakeAnswerer()
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), answerer, pack_source=source))
    state = graph.invoke(
        {
            "question": "Je suis algérien salarié, quels documents pour renouveler ?",
            "on": ON,
            "nationality": "algerian",
            "permit_type": "employee",
            "stage": "renewing",
            "dossier": {
                "nationality": "algerian",
                "regime_id": "algerian_1968",
                "permit": "employee",
            },
        }
    )
    assert answerer.seen_pack_chunk_ids[-1] == tuple(state["regime_pack_chunk_ids"])
    assert set(answerer.seen_pack_chunk_ids[-1]) == {ARTICLE_7.id, F2215.id}
    dossier = answerer.seen_dossiers[-1]
    assert dossier is not None
    assert dossier.nationality == "algerian"
    assert dossier.permit == "employee"


def test_dossier_regime_drives_pack_on_status_change_followup() -> None:
    """A follow-up that names no nationality ("changer de statut vers salarié") must
    still use the regime persisted in the dossier: the algerian_1968 WORK pack
    (agreement article 7 included) is merged, so common-law Service-Public student
    rules and the métiers-en-tension list do not misapply to an Algerian national."""
    pack = [ARTICLE_7, F2733, F2215, R5221_20, ARRETE_3]
    source = _FakePackSource(pack)
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer(), pack_source=source))
    state = graph.invoke(
        {
            "question": "Et si je veux changer de statut vers salarié ?",
            "on": ON,
            # The client sends back the full legacy dossier (nationality + regime_id);
            # the regime is re-derived from the nationality, never from a stored leaf.
            "dossier": {
                "nationality": "algerian",
                "regime_id": "algerian_1968",
                "journey_stage": "job_offer",
            },
        }
    )
    assert state["regime_id"] == "algerian_1968"
    assert state["nationality"] == "algerian"
    assert ("algerian_1968", "work") in source.calls
    assert ARTICLE_7.id in state["regime_pack_chunk_ids"]
    assert set(state["regime_pack_chunk_ids"]) == {c.id for c in pack}


def test_explicit_nationality_beats_dossier_regime_on_followup() -> None:
    """An explicit nationality in the request wins over a stale dossier regime: the
    dossier fallback must not resurrect algerian_1968 for a CESEDA "other" caller."""
    source = _FakePackSource([ARTICLE_7])
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer(), pack_source=source))
    state = graph.invoke(
        {
            "question": "Et si je veux changer de statut vers salarié ?",
            "on": ON,
            "nationality": "other",
            "dossier": {"regime_id": "algerian_1968", "journey_stage": "job_offer"},
        }
    )
    assert state["regime_id"] == "general"
    assert all(call[0] != "algerian_1968" for call in source.calls)


def test_general_regime_gets_no_pack_and_no_pack_without_source() -> None:
    """Phase 3: the regime pack key comes from `plan.regime_pack_key`, which is None for
    the general regime (no bilateral/EU pack applies), so no pack is fetched for a
    general-regime turn even when a pack source is wired."""
    pack_chunk = _chunk("fact_sheet:F2208:0", "Carte de résident fictive.", "fact_sheet")
    source = _FakePackSource([pack_chunk])
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer(), pack_source=source))
    state = graph.invoke({"question": "Quels sont les titres de séjour ?", "on": ON})
    assert state["plan"] is not None and state["plan"].regime_pack_key is None
    assert source.calls == []
    assert state["regime_pack_chunk_ids"] == []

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


# ------------------------------------------------------------- multi-regime packs
ALL_REGIMES = ("algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss", "general")


@pytest.mark.parametrize("regime_id", ALL_REGIMES)
def test_every_regime_has_core_and_work_packs(regime_id: str) -> None:
    pack = REGIME_PACKS[regime_id]
    assert set(pack) == {"core", "work"}
    for context in ("core", "work"):
        entries = pack[context]
        assert entries, f"{regime_id}/{context} must not be empty"
        core_refs = [f"{st}:{sid}" for st, sid, core in entries if core]
        assert core_refs, f"{regime_id}/{context} needs at least one core source"
        # Core reservations must fit the hard chunk cap (PACK_MAX_CHUNKS = 10).
        assert len(core_refs) <= 10


@pytest.mark.parametrize("regime_id", ALL_REGIMES)
def test_core_sources_guaranteed_under_tiny_budget_all_regimes(regime_id: str) -> None:
    for context in ("core", "work"):
        entries = REGIME_PACKS[regime_id][context]
        rows = [_row(st, sid, 0, "x" * 5000) for st, sid, _ in entries]
        selected = select_pack_chunks(rows, entries, max_chunks=10, budget_chars=6000)
        refs = {f"{r.source_type}:{r.source_id}" for r in selected}
        for st, sid, core in entries:
            if core:
                assert f"{st}:{sid}" in refs, f"{regime_id}/{context}: core {st}:{sid} dropped"
        assert len(selected) <= 10


def test_tunisian_1988_pack_refs() -> None:
    core_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["tunisian_1988"]["core"]}
    assert "treaty:accord-franco-tunisien-1988:article-1" in core_refs
    assert (
        "treaty:accord-franco-tunisien-1988:article-10" in core_refs
    )  # 10-year residence in France
    assert (
        "treaty:accord-franco-tunisien-1988:article-9" not in core_refs
    )  # French nationals in Tunisia
    assert "treaty:accord-franco-tunisien-1988:article-11" in core_refs  # residual clause
    work_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["tunisian_1988"]["work"]}
    assert "treaty:accord-franco-tunisien-1988:article-3" in work_refs
    assert "treaty:accord-franco-tunisien-1988:protocole-2008-annexe-1" in work_refs
    assert "treaty:accord-franco-tunisien-1988:protocole-2008-article-2-2" in work_refs
    assert "law:LEGIARTI000018495606" in work_refs  # R. 5221-20
    assert "law:arrete-2021-04-01-autorisation-travail:article-3" in work_refs
    assert "fact_sheet:F2728" in work_refs


def test_moroccan_1987_pack_refs() -> None:
    core_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["moroccan_1987"]["core"]}
    assert "treaty:accord-franco-marocain-1987:article-1" in core_refs
    assert "treaty:accord-franco-marocain-1987:article-9" in core_refs  # residual clause
    work_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["moroccan_1987"]["work"]}
    assert "treaty:accord-franco-marocain-1987:article-3" in work_refs
    assert "law:LEGIARTI000018495606" in work_refs  # R. 5221-20
    assert "law:arrete-2021-04-01-autorisation-travail:article-3" in work_refs
    assert "fact_sheet:F2728" in work_refs


def test_eu_eea_swiss_pack_refs() -> None:
    core_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["eu_eea_swiss"]["core"]}
    assert core_refs == {"fact_sheet:F16003", "fact_sheet:F2651", "fact_sheet:F19315"}
    work_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["eu_eea_swiss"]["work"]}
    assert "fact_sheet:F16003" in work_refs
    assert "fact_sheet:F13519" in work_refs
    assert "fact_sheet:F22116" in work_refs


def test_general_pack_refs() -> None:
    core_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["general"]["core"]}
    assert "law:LEGIARTI000042801368" in core_refs  # CESEDA R. 432-2
    assert "law:LEGIARTI000042801306" in core_refs  # CESEDA R. 431-2
    assert "fact_sheet:F2208" in core_refs
    work_refs = {f"{st}:{sid}" for st, sid, _ in REGIME_PACKS["general"]["work"]}
    assert "law:LEGIARTI000018495606" in work_refs  # R. 5221-20
    assert "law:LEGIARTI000018495608" in work_refs  # R. 5221-21
    assert "law:arrete-2021-04-01-autorisation-travail:article-3" in work_refs
    assert "law:arrete-2021-04-01-autorisation-travail:article-7" in work_refs
    assert "fact_sheet:F2215" not in work_refs  # Algerian-specific sheet stays DZ-only
    assert "fact_sheet:F2728" in work_refs
    assert "fact_sheet:F16922" in work_refs
    assert "fact_sheet:F17319" in work_refs


def test_tunisian_work_query_uses_work_pack() -> None:
    pack = [_chunk("treaty:accord-franco-tunisien-1988:article-3:0", "Article 3 fictif.", "treaty")]
    source = _FakePackSource(pack)
    graph = build_graph(Deps(_FakeRetriever([GENERAL_SHEET]), _FakeAnswerer(), pack_source=source))
    state = graph.invoke(
        {
            "question": "Je suis tunisien avec une offre d'emploi, faut-il une autorisation ?",
            "on": ON,
            "nationality": "tunisian",
            "stage": "job_offer",
        }
    )
    assert ("tunisian_1988", "work") in source.calls
    assert pack[0].id in state["regime_pack_chunk_ids"]


# ------------------------------------------- PostgresRegimePackSource instance TTL cache
class _FakeScalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _FakeExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeScalars:
        return _FakeScalars(self._rows)


def _install_fake_session(
    monkeypatch: pytest.MonkeyPatch, rows: list[Any], counter: list[int]
) -> None:
    """Replace `regime_pack.Session` with a fake that returns `rows` and counts how many
    times a session (i.e. a DB query) was opened. No Postgres is touched."""

    class _FakeSession:
        def __init__(self, engine: Any) -> None:
            counter.append(1)

        def __enter__(self) -> "_FakeSession":
            return self

        def __exit__(self, *exc: Any) -> Literal[False]:
            return False

        def execute(self, stmt: Any) -> _FakeExecuteResult:
            return _FakeExecuteResult(rows)

    monkeypatch.setattr(regime_pack, "Session", _FakeSession)


def _pack_rows(regime_id: str, context: str) -> list[Any]:
    """One fake `Chunk` row per pack entry (texts are made up, AGENTS.md rule 6)."""
    entries = REGIME_PACKS[regime_id][context]
    return [_row(st, sid, 0, f"Texte fictif {sid}.") for st, sid, _ in entries]


def _source(**kwargs: Any) -> PostgresRegimePackSource:
    # The engine is never used: Session is faked. Cast keeps the call type-clean.
    return PostgresRegimePackSource(cast(Any, None), **kwargs)


def test_pack_cache_hit_queries_session_once(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("algerian_1968", "work"), counter)
    source = _source()
    first = source.pack_chunks("algerian_1968", "work", ON)
    second = source.pack_chunks("algerian_1968", "work", ON)
    assert counter == [1]  # one SELECT served both calls
    assert first and [c.id for c in first] == [c.id for c in second]


def test_pack_cache_isolated_per_regime_and_context(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("algerian_1968", "work"), counter)
    source = _source()
    for key in (("algerian_1968", "work"), ("tunisian_1988", "work"), ("general", "core")):
        source.pack_chunks(*key, ON)
    assert len(counter) == 3  # one query per distinct key
    for key in (("algerian_1968", "work"), ("tunisian_1988", "work"), ("general", "core")):
        source.pack_chunks(*key, ON)
    assert len(counter) == 3  # repeats served from cache


def test_pack_cache_is_instance_scoped_and_clear_is_local(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("general", "core"), counter)
    a = _source()
    b = _source()
    a.pack_chunks("general", "core", ON)
    b.pack_chunks("general", "core", ON)
    assert len(counter) == 2  # no module-level global: instances do not share
    a.pack_chunks("general", "core", ON)
    b.pack_chunks("general", "core", ON)
    assert len(counter) == 2
    a.clear_cache()
    a.pack_chunks("general", "core", ON)
    assert len(counter) == 3  # a re-queried...
    b.pack_chunks("general", "core", ON)
    assert len(counter) == 3  # ...while b's cache is untouched


def test_pack_cache_mutation_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("algerian_1968", "work"), counter)
    source = _source()
    first = source.pack_chunks("algerian_1968", "work", ON)
    # Downstream mutates the returned list...
    first.append(cast(Any, "bogus"))
    # ...and chunk fields are frozen, so a score mutation is impossible outright.
    with pytest.raises(FrozenInstanceError):
        first[0].score = 99.0  # type: ignore[misc]
    second = source.pack_chunks("algerian_1968", "work", ON)
    assert second is not first  # fresh list copy on the cache hit
    assert all(isinstance(c, RetrievedChunk) for c in second) and len(second) == len(first) - 1
    assert second[0].score == 0.0
    assert counter == [1]  # still one query


def test_pack_cache_ttl_expiry_and_clear_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("algerian_1968", "work"), counter)
    clock = [1000.0]
    monkeypatch.setattr(regime_pack, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    source = _source(ttl_seconds=300.0)
    source.pack_chunks("algerian_1968", "work", ON)
    assert len(counter) == 1
    clock[0] = 1000.0 + 299.0
    source.pack_chunks("algerian_1968", "work", ON)
    assert len(counter) == 1  # within the TTL: cache hit
    clock[0] = 1000.0 + 301.0
    source.pack_chunks("algerian_1968", "work", ON)
    assert len(counter) == 2  # TTL expired: fresh fetch
    source.clear_cache()
    clock[0] += 1.0
    source.pack_chunks("algerian_1968", "work", ON)
    assert len(counter) == 3  # clear_cache forces a fresh fetch


def test_pack_cache_disabled_when_ttl_non_positive(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("algerian_1968", "work"), counter)
    source = _source(ttl_seconds=0.0)
    source.pack_chunks("algerian_1968", "work", ON)
    source.pack_chunks("algerian_1968", "work", ON)
    assert len(counter) == 2  # caching explicitly disabled


def test_pack_cache_unknown_regime_never_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    counter: list[int] = []
    _install_fake_session(monkeypatch, _pack_rows("general", "core"), counter)
    source = _source()
    assert source.pack_chunks("unknown_regime", "core", ON) == []
    assert source.pack_chunks("unknown_regime", "work", ON) == []
    assert counter == []  # no pack entries -> no SELECT, nothing cached
