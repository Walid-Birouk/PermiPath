"""Tests for the optional two-tier entailment gate (rag/entailment.py) and its wiring
into the graph's `check_citations` node. All System 1 / judge calls are faked — no
external API is touched.

Chunk texts and figures are made up (AGENTS.md, rule 6).
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest

from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.entailment import (
    EntailmentConfig,
    TwoTierEntailmentGate,
    default_judge,
    resolve_fast_provider,
)
from rag.faithfulness import DeepSeekJudge, JudgedAnswer, MistralJudge, SentenceVerdict, Verdict
from rag.graph import Deps, build_graph
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk

ON = date(2026, 11, 27)


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    # No live System 1 keys in unit tests, even though the repo-root .env has one:
    # patch the key resolvers themselves.
    monkeypatch.setattr("rag.entailment._gemini_key", lambda: None)
    monkeypatch.setattr("rag.entailment._typesafe_key", lambda: None)
    from app.config import get_settings

    get_settings.cache_clear()


def _chunk(chunk_id: str, text: str) -> RetrievedChunk:
    parts = chunk_id.split(":")
    return RetrievedChunk(
        id=chunk_id,
        source_type=parts[0],
        source_id=":".join(parts[1:-1]),
        title=f"Titre {chunk_id}",
        url=f"https://example.test/{chunk_id}",
        text=text,
        nationality_scope="all",
        authority="official",
        score=0.5,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


SHEET = _chunk("fact_sheet:F1:0", "La carte fictive est valable 7 lunes.")


class _FakeRetriever:
    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        return RetrievalResult([SHEET], 5, 1, 1, [0.1])


class _FakeAnswerer:
    def __init__(self, draft: DraftAnswer) -> None:
        self.draft = draft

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
        return self.draft


class _FakeJudge:
    def __init__(self, verdict: Verdict = "supported") -> None:
        self.verdict = verdict
        self.calls: list[str] = []

    def judge(self, question: str, sentences: Any, sources: Any) -> JudgedAnswer:
        self.calls.append(sentences[0].text)
        return JudgedAnswer(
            [SentenceVerdict(sentences[0], self.verdict, "fake judge") for s in sentences],
            model="fake-judge",
            prompt_version="fake",
        )


# ------------------------------------------------------------- provider resolution
def test_resolve_fast_provider_graceful_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_fast_provider(EntailmentConfig()) is None
    monkeypatch.setattr("rag.entailment._typesafe_key", lambda: "x")
    assert resolve_fast_provider(EntailmentConfig()) == "jev"
    monkeypatch.setattr("rag.entailment._gemini_key", lambda: "y")
    assert resolve_fast_provider(EntailmentConfig()) == "gemini"
    assert resolve_fast_provider(EntailmentConfig(fast_provider="jev")) == "jev"
    monkeypatch.setattr("rag.entailment._typesafe_key", lambda: None)
    assert resolve_fast_provider(EntailmentConfig(fast_provider="jev")) is None
    monkeypatch.setattr("rag.entailment._gemini_key", lambda: None)
    assert resolve_fast_provider(EntailmentConfig(fast_provider="gemini")) is None


# ------------------------------------------------------------- default judge
def test_default_judge_is_deepseek_flash_when_key_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 2: the mid-band LLM judge defaults to DeepSeekJudge (deepseek-flash) whenever
    DEEPSEEK_API_KEY is available — mistral-large-4-0 is never the default judge."""
    monkeypatch.setattr("rag.entailment._deepseek_key", lambda: "ds-key")
    judge = default_judge()
    assert isinstance(judge, DeepSeekJudge)
    assert judge.provider == "deepseek"
    assert judge.model == "deepseek-flash"
    assert judge.max_tokens == 512


def test_default_judge_falls_back_to_mistral_only_without_deepseek_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("rag.entailment._deepseek_key", lambda: None)
    monkeypatch.setattr("rag.entailment._mistral_key", lambda: "mi-key")
    judge = default_judge()
    assert isinstance(judge, MistralJudge)  # legacy fallback only, opt-in otherwise
    monkeypatch.setattr("rag.entailment._mistral_key", lambda: None)
    with pytest.raises(RuntimeError, match="both unset"):
        default_judge()


# ------------------------------------------------------------- gate behaviour
def _sentences() -> list[AnswerSentence]:
    return [
        AnswerSentence("La carte fictive dure 7 lunes.", (SHEET.id,)),
        AnswerSentence("La carte fictive dure 9 lunes.", (SHEET.id,)),
        AnswerSentence("Claim fictif sans source.", ()),
    ]


def test_gate_clear_bands_skip_judge_mid_band_escalates() -> None:
    # p per sentence: 0.9 (supported), 0.05 (unsupported), 0.5 (escalate)
    judge = _FakeJudge("unsupported")
    gate = TwoTierEntailmentGate(
        EntailmentConfig(uncertain_low=0.2, uncertain_high=0.8),
        judge=judge,
        fast=lambda q, s, src: [0.9, 0.05, 0.5],
    )
    judged = gate.check("question fictive", _sentences(), {SHEET.id: SHEET.text})
    verdicts = [v.verdict for v in judged.verdicts]
    assert verdicts == ["supported", "unsupported", "unsupported"]
    # Only the mid-band sentence reached the judge.
    assert len(judge.calls) == 1


def test_gate_without_fast_tier_uses_judge_for_everything() -> None:
    judge = _FakeJudge("supported")
    gate = TwoTierEntailmentGate(judge=judge, fast=None)
    # No fast provider (key resolvers patched to None by the autouse fixture), no fake fast.
    judged = gate.check("question fictive", _sentences()[:1], {SHEET.id: SHEET.text})
    assert judged.verdicts[0].verdict == "supported"
    assert len(judge.calls) == 1


def test_gate_without_any_backend_returns_unjudged_not_fabricated() -> None:
    gate = TwoTierEntailmentGate(fast=None)
    judged = gate.check("question fictive", _sentences()[:1], {SHEET.id: SHEET.text})
    assert judged.verdicts[0].verdict == "unjudged"


# ------------------------------------------------------------- graph wiring
def test_graph_drops_unsupported_sentences_via_gate() -> None:
    # Both sentences pass the figure-level citation check (no foreign figure); the gate
    # then drops the one the fast Noul scores at 0.05.
    draft = DraftAnswer(
        declined=False,
        sentences=[
            AnswerSentence("La carte fictive dure 7 lunes.", (SHEET.id,)),
            AnswerSentence("La carte fictive est gratuite.", (SHEET.id,)),
        ],
    )
    gate = TwoTierEntailmentGate(
        EntailmentConfig(),
        judge=_FakeJudge("unsupported"),
        fast=lambda q, s, src: [0.95, 0.05],
    )
    graph = build_graph(Deps(_FakeRetriever(), _FakeAnswerer(draft), entailment_gate=gate))
    state = graph.invoke({"question": "Durée de la carte fictive ?", "on": ON})
    assert state["response"]["kind"] == "answer"
    kept_texts = [s["text"] for s in state["response"]["sentences"]]
    assert kept_texts == ["La carte fictive dure 7 lunes."]
    reasons = [d.reason for d in state["checked"].dropped]
    assert "unsupported" in reasons


def test_graph_abstains_when_gate_drops_every_claim() -> None:
    draft = DraftAnswer(
        declined=False,
        sentences=[AnswerSentence("La carte fictive est gratuite.", (SHEET.id,))],
    )
    gate = TwoTierEntailmentGate(
        EntailmentConfig(), judge=_FakeJudge("unsupported"), fast=lambda q, s, src: [0.05]
    )
    graph = build_graph(Deps(_FakeRetriever(), _FakeAnswerer(draft), entailment_gate=gate))
    state = graph.invoke({"question": "Durée de la carte fictive ?", "on": ON})
    assert state["response"]["kind"] == "abstain"
    assert state["response"]["abstain_reason"] == "no_supported_sentence"


def test_graph_without_gate_unchanged() -> None:
    draft = DraftAnswer(
        declined=False,
        sentences=[AnswerSentence("La carte fictive dure 9 lunes.", (SHEET.id,))],
    )
    graph = build_graph(Deps(_FakeRetriever(), _FakeAnswerer(draft)))
    state = graph.invoke({"question": "Durée de la carte fictive ?", "on": ON})
    # No gate configured: the citation checker alone decides (9 lunes is not in the
    # source's figure pool, so it is dropped by figure_not_in_source -> abstain).
    assert state["checked"].dropped[0].reason == "figure_not_in_source"


def test_partial_unsupported_drop_keeps_valid_claims_and_mixed_reasons() -> None:
    """(b) SOME claims unsupported: only those are dropped; valid grounded claims survive
    alongside a citation-level drop, with both drop reasons recorded."""
    draft = DraftAnswer(
        declined=False,
        sentences=[
            AnswerSentence("La carte fictive dure 7 lunes.", (SHEET.id,)),  # kept
            AnswerSentence("La carte fictive dure 9 lunes.", (SHEET.id,)),  # citation drop
            AnswerSentence("La carte fictive est gratuite.", (SHEET.id,)),  # gate drop
        ],
    )
    gate = TwoTierEntailmentGate(
        EntailmentConfig(),
        judge=_FakeJudge("supported"),
        fast=lambda q, s, src: [0.95, 0.05],  # per kept claim: first kept, second unsupported
    )
    graph = build_graph(Deps(_FakeRetriever(), _FakeAnswerer(draft), entailment_gate=gate))
    state = graph.invoke({"question": "Carte fictive ?", "on": ON})
    assert state["response"]["kind"] == "answer"
    assert [s["text"] for s in state["response"]["sentences"]] == ["La carte fictive dure 7 lunes."]
    reasons = sorted(d.reason for d in state["checked"].dropped)
    assert reasons == ["figure_not_in_source", "unsupported"]


def test_full_unsupported_drop_abstains_even_with_gap_sentence() -> None:
    """(a) ALL claims unsupported -> abstain; a gap sentence never rescues the answer."""
    draft = DraftAnswer(
        declined=False,
        sentences=[
            AnswerSentence("La carte fictive est gratuite.", (SHEET.id,)),
            AnswerSentence("Les sources ne couvrent pas tout.", (), role="gap"),
        ],
    )
    gate = TwoTierEntailmentGate(
        EntailmentConfig(), judge=_FakeJudge("unsupported"), fast=lambda q, s, src: [0.05]
    )
    graph = build_graph(Deps(_FakeRetriever(), _FakeAnswerer(draft), entailment_gate=gate))
    state = graph.invoke({"question": "Carte fictive ?", "on": ON})
    assert state["response"]["kind"] == "abstain"
    assert state["response"]["abstain_reason"] == "no_supported_sentence"
    assert [d.reason for d in state["checked"].dropped] == ["unsupported"]


def test_auto_fast_provider_falls_back_from_gemini_to_jev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When fast_provider is auto and Gemini returns None (e.g. missing google-genai),
    TwoTierEntailmentGate falls back to Jev instead of escalating every sentence."""
    monkeypatch.setattr("rag.entailment._gemini_key", lambda: "gem-key")
    monkeypatch.setattr("rag.entailment._typesafe_key", lambda: "ts-key")
    judge = _FakeJudge("unsupported")
    gate = TwoTierEntailmentGate(EntailmentConfig(fast_provider="auto"), judge=judge)
    monkeypatch.setattr(gate, "_gemini_fast", lambda q, s, src: None)
    jev_calls: list[int] = []

    def fake_jev(q: Any, s: Any, src: Any) -> list[float]:
        jev_calls.append(len(s))
        return [0.95 for _ in s]

    monkeypatch.setattr(gate, "_jev_fast", fake_jev)
    verdict = gate.check(
        "Durée ?", [AnswerSentence("La carte dure 7 lunes.", (SHEET.id,))], {SHEET.id: SHEET.text}
    )
    assert jev_calls == [1]
    assert judge.calls == []
    assert verdict.verdicts[0].verdict == "supported"
