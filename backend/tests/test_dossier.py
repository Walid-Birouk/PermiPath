"""Tests for the persistent `Dossier` (rag/dossier.py) and its graph wiring.

Chunk texts and figures are made up (AGENTS.md, rule 6).
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest

from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.dossier import Dossier, merge_dossier
from rag.graph import Deps, build_graph
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk

ON = date(2026, 11, 27)


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    from app.config import get_settings

    get_settings.cache_clear()


def _chunk(
    chunk_id: str, text: str, source_type: str = "fact_sheet", scope: str = "all"
) -> RetrievedChunk:
    source_id = chunk_id.split(":")[1]
    return RetrievedChunk(
        id=chunk_id,
        source_type=source_type,
        source_id=source_id,
        title=f"Titre {source_id}",
        url=f"https://example.test/{source_id}",
        text=text,
        nationality_scope=scope,
        authority="official",
        score=0.5,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


SHEET = _chunk("fact_sheet:F1:0", "La carte fictive est valable 7 lunes.")
SUPPORTED = DraftAnswer(
    declined=False,
    sentences=[AnswerSentence("La carte fictive dure 7 lunes.", (SHEET.id,))],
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
        found = [c for c in self.chunks if c.nationality_scope in filters.nationality_scopes]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


class _FakeAnswerer:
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
        return SUPPORTED


# --------------------------------------------------------------------- unit: merge
def test_merge_preserves_known_facts_when_update_omits_them() -> None:
    current = Dossier(nationality="algerian", regime_id="algerian_1968", permit="student")
    merged = merge_dossier(current, Dossier(journey_stage="job_offer"))
    assert merged.nationality == "algerian"
    assert merged.regime_id == "algerian_1968"
    assert merged.permit == "student"
    assert merged.journey_stage == "job_offer"


def test_merge_new_non_empty_values_win_empty_strings_do_not_clobber() -> None:
    current = Dossier(nationality="algerian", salary_eur=999_999.0)
    merged = current.merged(Dossier(nationality="", salary_eur=None))
    assert merged.nationality == "algerian"
    assert merged.salary_eur == 999_999.0
    merged2 = current.merged(Dossier(nationality="moroccan", salary_eur=888_888.0))
    assert merged2.nationality == "moroccan"
    assert merged2.salary_eur == 888_888.0


def test_from_mapping_ignores_unknown_keys_and_bad_types() -> None:
    d = Dossier.from_mapping({"nationality": "algerian", "evil": "x", "salary_eur": "lots"})
    assert d.nationality == "algerian"
    assert d.salary_eur is None
    assert "evil" not in d.to_mapping()
    assert Dossier.from_mapping(None).is_empty()


def test_state_roundtrip() -> None:
    d = Dossier(
        nationality="algerian",
        regime_id="algerian_1968",
        permit="student",
        journey_stage="job_offer",
        city="75056",
        department="75",
        occupation="data scientist",
        salary_eur=999_999.0,
    )
    updates = d.to_state_updates()
    assert updates["nationality"] == "algerian"
    assert updates["permit_type"] == "student"
    assert updates["commune_code"] == "75056"
    assert Dossier.from_state(updates) == d


# --------------------------------------------------------------------- graph wiring
def test_dossier_persists_across_turns_without_clobbering() -> None:
    """Turn 2 sends back the turn-1 dossier and omits nationality: the fact survives."""
    graph = build_graph(Deps(_FakeRetriever([SHEET]), _FakeAnswerer()))
    turn1 = graph.invoke({"question": "Je suis algérien étudiant, que puis-je faire ?", "on": ON})
    dossier1: Dossier = turn1["dossier"]
    assert dossier1.nationality == "algerian"
    assert dossier1.regime_id == "algerian_1968"

    turn2 = graph.invoke(
        {
            "question": "Et si j'ai une offre d'emploi ?",
            "on": ON,
            "history": [("Je suis algérien étudiant, que puis-je faire ?", "réponse fictive")],
            "dossier": dossier1.to_mapping(),
        }
    )
    dossier2: Dossier = turn2["dossier"]
    # The follow-up omitted the nationality: the turn-1 fact is preserved...
    assert dossier2.nationality == "algerian"
    assert dossier2.regime_id == "algerian_1968"
    # ...and back-filled into the legacy state keys for this turn.
    assert turn2["nationality"] == "algerian"
    assert turn2["regime_id"] == "algerian_1968"


def test_explicit_request_field_wins_over_dossier() -> None:
    graph = build_graph(Deps(_FakeRetriever([SHEET]), _FakeAnswerer()))
    state = graph.invoke(
        {
            "question": "Je suis marocain, quelles démarches ?",
            "on": ON,
            "nationality": "moroccan",
            "dossier": Dossier(nationality="algerian", regime_id="algerian_1968").to_mapping(),
        }
    )
    assert state["nationality"] == "moroccan"
    assert state["dossier"].nationality == "moroccan"
    assert state["dossier"].regime_id == "moroccan_1987"


def test_no_dossier_no_backfill() -> None:
    graph = build_graph(Deps(_FakeRetriever([SHEET]), _FakeAnswerer()))
    state = graph.invoke({"question": "Quels sont les titres de séjour ?", "on": ON})
    # No personal fact established: nothing but the resolved regime label is known.
    assert state["dossier"] is not None
    assert state["dossier"].nationality is None
    assert state["dossier"].regime_id == "general"
