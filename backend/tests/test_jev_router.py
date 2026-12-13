"""Unit tests for the Jev System One router (`rag.jev_router`).

All TypeSafe API calls are mocked — no network access, no API key needed.
"""

from __future__ import annotations

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rag.jev_router import (
    _QUESTIONS,
    HANDOFF_THRESHOLD,
    classify_routing,
    enabled,
    handoff_override_allowed,
)


def _make_response(
    *,
    domain: str = "immigration",
    domain_conf: float = 0.95,
    stage: str = "renewing",
    stage_conf: float = 0.9,
    regime: str = "general",
    regime_conf: float = 0.9,
    regime_probs: dict[str, float] | None = None,
    topic: str = "procedure",
    topic_conf: float = 0.9,
    handoff: float = 0.1,
    personal: float = 0.1,
    needs_slot_extraction: float = 0.1,
    missing_critical_context: float = 0.1,
    missing_field: str = "none",
    missing_field_conf: float = 0.9,
    turn_relation: str = "continue",
    turn_relation_conf: float = 0.9,
    updates_profile: float = 0.1,
) -> MagicMock:
    """Build a mock SystemOneResponse with the given answers."""
    if regime_probs is None:
        regime_probs = {
            r: 0.0
            for r in ("algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss", "general")
        }
        regime_probs[regime] = regime_conf
    resp = MagicMock()
    resp.choices = {
        "domain": MagicMock(choice=domain, confidence=domain_conf),
        "stage": MagicMock(choice=stage, confidence=stage_conf),
        "subject_regime": MagicMock(
            choice=regime, confidence=regime_conf, probabilities=regime_probs
        ),
        "topic": MagicMock(choice=topic, confidence=topic_conf),
        "missing_field": MagicMock(choice=missing_field, confidence=missing_field_conf),
        "turn_relation": MagicMock(choice=turn_relation, confidence=turn_relation_conf),
    }
    resp.nouls = {
        "handoff": MagicMock(noul=handoff),
        "personal": MagicMock(noul=personal),
        "needs_slot_extraction": MagicMock(noul=needs_slot_extraction),
        "missing_critical_context": MagicMock(noul=missing_critical_context),
        "updates_profile": MagicMock(noul=updates_profile),
    }
    return resp


def _patch_client(mock_resp: MagicMock) -> Any:
    """Return a patch context manager that makes AsyncTypeSafeClient return mock_resp."""
    mock_client = AsyncMock()
    mock_client.system_one = AsyncMock(return_value=mock_resp)
    cls = MagicMock()
    cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
    cls.return_value.__aexit__ = AsyncMock(return_value=None)
    return patch("rag.jev_router.AsyncTypeSafeClient", cls), mock_client


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
    monkeypatch.delenv("JEV_ROUTER_DISABLED", raising=False)
    monkeypatch.delenv("JEV_RERANK_ENABLED", raising=False)
    # Clear the Settings lru_cache so .env values don't leak into unit tests.
    from app.config import get_settings

    get_settings.cache_clear()


class TestEnabled:
    def test_enabled_with_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.delenv("JEV_ROUTER_DISABLED", raising=False)
        from app.config import get_settings

        get_settings.cache_clear()
        assert enabled() is True

    def test_disabled_without_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Both OS env and Settings must be clear for Jev to be disabled.
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        from app.config import get_settings

        get_settings.cache_clear()
        assert enabled() is False

    def test_disabled_via_env_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        assert enabled() is False

    def test_disabled_via_env_flag_true(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "true")
        assert enabled() is False


class TestRerankEnabled:
    """D-040 addendum: the Score reranker is opt-in (`JEV_RERANK_ENABLED`), default OFF."""

    def test_rerank_off_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Router enabled (key set) but flag unset -> reranker stays off."""
        from rag.jev_router import rerank_enabled

        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.delenv("JEV_RERANK_ENABLED", raising=False)
        from app.config import get_settings

        get_settings.cache_clear()
        assert enabled() is True
        assert rerank_enabled() is False

    def test_rerank_on_with_opt_in_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_enabled

        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
        assert rerank_enabled() is True

    def test_rerank_off_when_router_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The opt-in flag cannot re-enable the reranker while the router is disabled."""
        from rag.jev_router import rerank_enabled

        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
        assert rerank_enabled() is False

    def test_rerank_flag_zero_is_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_enabled, rerank_opted_in

        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "0")
        assert rerank_opted_in() is False
        assert rerank_enabled() is False


class TestClassifyRouting:
    def test_returns_routing_signals(self) -> None:
        mock_resp = _make_response(
            domain="immigration", regime="algerian_1968", topic="rights", handoff=0.05
        )
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(classify_routing("Un étudiant algérien peut-il travailler ?"))

        assert result.domain == "immigration"
        assert result.regime == "algerian_1968"
        assert result.topic == "rights"
        assert result.handoff is False
        assert result.personal is False
        assert result.confidences["domain"] == pytest.approx(0.95)

    def test_handoff_above_threshold(self) -> None:
        mock_resp = _make_response(handoff=HANDOFF_THRESHOLD + 0.28)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(
                classify_routing("J'ai reçu un refus de ma demande d'asile, que faire ?")
            )
        assert result.handoff is True

    def test_handoff_below_threshold_abstract_question(self) -> None:
        """S7-7: abstract 'motifs de refus' at 0.24 stays in_scope (handoff False)."""
        mock_resp = _make_response(handoff=0.24)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(
                classify_routing("Quels sont les motifs de refus pour ma carte de séjour ?")
            )
        assert result.handoff is False

    def test_handoff_override_allowed_for_confident_noul_on_renewal_text(self) -> None:
        """Strict-Noul contract (H1): the regex guards are gone — a confident Noul
        (0.93 >= 0.85) allows the override on v3_004-style renewal/API text too."""
        assert handoff_override_allowed(0.93) is True

    def test_handoff_override_blocked_below_threshold(self) -> None:
        """Below the 0.85 gate the override is refused, regardless of the text."""
        assert handoff_override_allowed(0.80) is False

    def test_handoff_override_strict_noul_gate(self) -> None:
        """H1: the gate is strictly the Noul value — no question-text regexes."""
        assert handoff_override_allowed(0.85) is True  # boundary is inclusive
        assert handoff_override_allowed(0.84) is False
        assert handoff_override_allowed(0.0) is False

    def test_handoff_override_allowed_for_plain_text(self) -> None:
        """No text conditions anymore: noul 0.90 → True on any question."""
        assert handoff_override_allowed(0.90) is True

    def test_third_party_regime_eu_spouse(self) -> None:
        """S2-1: Italian citizen + Algerian wife → eu_eea_swiss."""
        mock_resp = _make_response(regime="eu_eea_swiss", regime_conf=0.96)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(
                classify_routing(
                    "Je suis citoyen italien et ma femme est algérienne, "
                    "quel titre doit-elle demander ?"
                )
            )
        assert result.regime == "eu_eea_swiss"

    def test_third_party_regime_french_spouse(self) -> None:
        """S2-2: French citizen + Algerian wife → algerian_1968."""
        mock_resp = _make_response(regime="algerian_1968", regime_conf=0.96)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(
                classify_routing(
                    "Ma femme est algérienne, je suis français, quel titre pour elle ?"
                )
            )
        assert result.regime == "algerian_1968"

    def test_raises_when_not_enabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        from app.config import get_settings

        get_settings.cache_clear()
        with pytest.raises(RuntimeError, match="not enabled"):
            asyncio.run(classify_routing("test"))

    def test_timeout_raises(self) -> None:
        """When the API call exceeds the timeout, wait_for raises TimeoutError."""

        async def _slow(**kwargs: Any) -> Any:
            await asyncio.sleep(10)
            return _make_response()

        mock_client = AsyncMock()
        mock_client.system_one = _slow
        cls = MagicMock()
        cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        cls.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("rag.jev_router.AsyncTypeSafeClient", cls), pytest.raises(TimeoutError):
            asyncio.run(classify_routing("test", timeout_s=0.1))

    def test_previous_question_in_state(self) -> None:
        """previous_question is included in the state sent to Jev."""
        mock_resp = _make_response()
        patcher, mock_client = _patch_client(mock_resp)
        with patcher:
            asyncio.run(
                classify_routing(
                    "Quels sont les délais ?", previous_question="Je renouvelle ma carte"
                )
            )
        call_kwargs = mock_client.system_one.call_args
        assert call_kwargs is not None
        state = call_kwargs.kwargs.get("state") or call_kwargs.args[0]
        assert state.get("previous_question") == "Je renouvelle ma carte"

    def test_topic_is_strict_binary(self) -> None:
        """Topic Choice has only 'rights' and 'procedure' — no 'none'."""
        topic_q = _QUESTIONS["topic"]
        criteria = topic_q.criteria
        assert isinstance(criteria, dict)
        assert set(criteria.keys()) == {"rights", "procedure"}

    def test_no_out_of_scope_question(self) -> None:
        """out_of_scope is NOT asked — scope.py owns that."""
        assert "out_of_scope" not in _QUESTIONS

    def test_domain_criteria_are_not_student_only(self) -> None:
        """domain['immigration'] covers the full residence/visa perimeter (family, VPF,
        visitor, talent, EU free movement); domain['other'] is strictly non-residence."""
        domain_q = _QUESTIONS["domain"]
        criteria = cast("dict[str, str]", domain_q.criteria)
        immigration = criteria["immigration"].lower()
        for term in (
            "regroupement familial",
            "vie privée et familiale",
            "visitor",
            "talent",
            "eu/eea",
        ):
            assert term in immigration
        other = criteria["other"].lower()
        for term in ("asylum", "banking", "housing", "healthcare", "taxes"):
            assert term in other
        # residence/visa queries must never be described as 'other'
        for term in ("residence permit", "visa", "family reunification", "tourist"):
            assert term not in other

    def test_stage_criteria_cover_any_residence_or_work_journey(self) -> None:
        """stage instructions frame a general residence/work journey, not students only."""
        stage_q = _QUESTIONS["stage"]
        assert "residence or work journey" in str(stage_q.instructions)
        criteria = cast("dict[str, str]", stage_q.criteria)
        arriving = criteria["arriving"].lower()
        for term in ("student", "employee", "family", "visitor", "talent"):
            assert term in arriving
        working = criteria["working"].lower()
        for term in ("salarié", "freelance", "work rights"):
            assert term in working


class TestNewQuestions:
    """D-040: regime_probabilities + new triage questions."""

    def test_regime_probabilities_exposed(self) -> None:
        """Full regime probability distribution is exposed, not just the argmax."""
        probs = {
            "algerian_1968": 0.55,
            "eu_eea_swiss": 0.40,
            "general": 0.05,
            "tunisian_1988": 0.0,
            "moroccan_1987": 0.0,
        }
        mock_resp = _make_response(regime="algerian_1968", regime_probs=probs)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(classify_routing("Ma femme italienne et moi algerien ?"))
        assert result.regime == "algerian_1968"
        assert result.regime_probabilities["algerian_1968"] == pytest.approx(0.55)
        assert result.regime_probabilities["eu_eea_swiss"] == pytest.approx(0.40)

    def test_needs_slot_extraction_noul(self) -> None:
        mock_resp = _make_response(needs_slot_extraction=0.85)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(classify_routing("Je gagne 3500 euros chez Acme a Lyon"))
        assert result.needs_slot_extraction == pytest.approx(0.85)

    def test_missing_critical_context_noul(self) -> None:
        mock_resp = _make_response(missing_critical_context=0.90, missing_field="nationality")
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(classify_routing("Comment faire ?"))
        assert result.missing_critical_context == pytest.approx(0.90)
        assert result.missing_field == "nationality"

    def test_missing_field_none(self) -> None:
        mock_resp = _make_response(missing_field="none")
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(classify_routing("Quelle est la duree de la carte etudiant ?"))
        assert result.missing_field == "none"

    def test_new_questions_in_questions_dict(self) -> None:
        assert "needs_slot_extraction" in _QUESTIONS
        assert "missing_critical_context" in _QUESTIONS
        assert "missing_field" in _QUESTIONS
        assert "turn_relation" in _QUESTIONS
        assert "updates_profile" in _QUESTIONS
        # M1: the unconsumed, uncalibrated `injection` Noul is no longer billed —
        # `guardrails.scope.detect_injection` is the sole injection gate.
        assert "injection" not in _QUESTIONS

    def test_turn_relation_choice_criteria(self) -> None:
        """turn_relation is a Choice over exactly continue|pivot|correction (no
        'hypothetical' or other extra values)."""
        from typesafe_sdk import Choice

        question = _QUESTIONS["turn_relation"]
        assert isinstance(question, Choice)
        criteria = cast("dict[str, str]", question.criteria)
        assert set(criteria.keys()) == {"continue", "pivot", "correction"}
        assert "hypothetical" not in criteria

    def test_updates_profile_is_noul_with_criteria(self) -> None:
        from typesafe_sdk import Noul

        question = _QUESTIONS["updates_profile"]
        assert isinstance(question, Noul)
        criteria = question.criteria
        assert isinstance(criteria, dict)
        assert set(criteria.keys()) == {"true", "false"}

    def test_turn_relation_and_updates_profile_exposed(self) -> None:
        mock_resp = _make_response(turn_relation="correction", updates_profile=0.92)
        patcher, _ = _patch_client(mock_resp)
        with patcher:
            result = asyncio.run(
                classify_routing(
                    "En fait je suis marocain, pas algérien",
                    known_profile="nationality_iso=DZ",
                    active_topic="renouvellement carte de séjour",
                )
            )
        assert result.turn_relation == "correction"
        assert result.updates_profile == pytest.approx(0.92)
        assert result.confidences["turn_relation"] == pytest.approx(0.9)
        assert result.confidences["updates_profile"] == pytest.approx(0.92)

    def test_turn_relation_defaults_to_continue(self) -> None:
        """A routing built without the new answers still reports continue / 0.0."""
        from rag.jev_router import JevRouting

        routing = JevRouting(
            domain="immigration",
            stage="none",
            regime="general",
            topic="rights",
            handoff=False,
            personal=False,
        )
        assert routing.turn_relation == "continue"
        assert routing.updates_profile == 0.0

    def test_known_profile_and_active_topic_in_state(self) -> None:
        """known_profile / active_topic are included in the state sent to Jev."""
        mock_resp = _make_response()
        patcher, mock_client = _patch_client(mock_resp)
        with patcher:
            asyncio.run(
                classify_routing(
                    "Et les délais ?",
                    previous_question="Je renouvelle ma carte",
                    known_profile="nationality_iso: MA, current_permit: student",
                    active_topic="renouvellement titre étudiant",
                )
            )
        call_kwargs = mock_client.system_one.call_args
        assert call_kwargs is not None
        state = call_kwargs.kwargs.get("state") or call_kwargs.args[0]
        assert state.get("known_profile") == "nationality_iso: MA, current_permit: student"
        assert state.get("active_topic") == "renouvellement titre étudiant"
        assert state.get("previous_question") == "Je renouvelle ma carte"
        assert state.get("question") == "Et les délais ?"

    def test_state_omits_empty_state_keys(self) -> None:
        """known_profile / active_topic are only sent when non-empty (backward compat)."""
        mock_resp = _make_response()
        patcher, mock_client = _patch_client(mock_resp)
        with patcher:
            asyncio.run(classify_routing("Quels sont les délais ?"))
        call_kwargs = mock_client.system_one.call_args
        assert call_kwargs is not None
        state = call_kwargs.kwargs.get("state") or call_kwargs.args[0]
        assert "known_profile" not in state
        assert "active_topic" not in state
        assert "previous_question" not in state

    def test_classify_routing_sync_passes_state_params(self) -> None:
        from rag.jev_router import classify_routing_sync

        mock_resp = _make_response(turn_relation="pivot", updates_profile=0.0)
        patcher, mock_client = _patch_client(mock_resp)
        with patcher:
            result = classify_routing_sync(
                "Quelle recette de couscous ?",
                known_profile="nationality_iso: MA",
                active_topic="renouvellement titre étudiant",
            )
        assert result.turn_relation == "pivot"
        call_kwargs = mock_client.system_one.call_args
        assert call_kwargs is not None
        state = call_kwargs.kwargs.get("state") or call_kwargs.args[0]
        assert state.get("known_profile") == "nationality_iso: MA"
        assert state.get("active_topic") == "renouvellement titre étudiant"


class TestDualRegimes:
    """D-040: dual_regimes helper."""

    def test_single_regime_when_clear(self) -> None:
        from rag.jev_router import JevRouting, dual_regimes

        routing = JevRouting(
            domain="immigration",
            stage="none",
            regime="general",
            topic="rights",
            handoff=False,
            personal=False,
            regime_probabilities={"general": 0.95, "algerian_1968": 0.05},
        )
        assert dual_regimes(routing) == ["general"]

    def test_dual_regime_when_ambiguous(self) -> None:
        from rag.jev_router import JevRouting, dual_regimes

        routing = JevRouting(
            domain="immigration",
            stage="none",
            regime="algerian_1968",
            topic="rights",
            handoff=False,
            personal=False,
            regime_probabilities={"algerian_1968": 0.55, "eu_eea_swiss": 0.40, "general": 0.05},
        )
        result = dual_regimes(routing)
        assert result == ["algerian_1968", "eu_eea_swiss"]

    def test_max_two_regimes(self) -> None:
        from rag.jev_router import JevRouting, dual_regimes

        routing = JevRouting(
            domain="immigration",
            stage="none",
            regime="algerian_1968",
            topic="rights",
            handoff=False,
            personal=False,
            regime_probabilities={"algerian_1968": 0.40, "eu_eea_swiss": 0.30, "general": 0.30},
        )
        result = dual_regimes(routing)
        assert len(result) <= 2

    def test_fallback_to_argmax_when_no_probs(self) -> None:
        from rag.jev_router import JevRouting, dual_regimes

        routing = JevRouting(
            domain="immigration",
            stage="none",
            regime="tunisian_1988",
            topic="rights",
            handoff=False,
            personal=False,
            regime_probabilities={},
        )
        assert dual_regimes(routing) == ["tunisian_1988"]


class TestRerankChunks:
    """D-040: post-retrieval 4-level Score reranker."""

    def test_rerank_question_is_four_level_score(self) -> None:
        from typesafe_sdk import Score

        from rag.jev_router import _RERANK_QUESTION, RERANK_THRESHOLD

        question = _RERANK_QUESTION["relevance"]
        assert isinstance(question, Score)
        assert list(question.criteria) == [
            "Irrelevant to the user's question",
            "Tangential background or wrong legal regime",
            "Supports procedural or secondary details of the question",
            "Directly governs or answers the core legal rule asked about",
        ]
        assert pytest.approx(1.2) == RERANK_THRESHOLD

    def test_noul_criteria_on_handoff_and_missing_context(self) -> None:
        """handoff and missing_critical_context carry explicit true/false criteria."""
        for name in ("handoff", "missing_critical_context"):
            criteria = _QUESTIONS[name].criteria
            assert isinstance(criteria, dict)
            assert set(criteria.keys()) == {"true", "false"}
            assert all(isinstance(v, str) and v for v in criteria.values())

    def test_rerank_bypassed_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """D-040 addendum: with JEV_RERANK_ENABLED unset the reranker is bypassed — chunks
        come back unchanged in the original order and Jev is never called."""
        from rag.jev_router import rerank_chunks

        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        monkeypatch.delenv("JEV_RERANK_ENABLED", raising=False)

        class FakeChunk:
            def __init__(self, cid: str) -> None:
                self.id = cid
                self.text = "text"

        chunks = [FakeChunk("b"), FakeChunk("a")]

        def _boom(*args: object, **kw: object) -> object:
            raise AssertionError("Jev must not be called when the reranker is off")

        cls = MagicMock()
        cls.return_value.__aenter__ = AsyncMock(side_effect=_boom)
        cls.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("rag.jev_router.AsyncTypeSafeClient", cls):
            result = asyncio.run(rerank_chunks("q", chunks, threshold=1.2))
        assert [c.id for c in result] == ["b", "a"]  # untouched, original order

    def test_rerank_keeps_relevant_chunks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_chunks

        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "1")

        class FakeChunk:
            def __init__(self, cid: str, text: str) -> None:
                self.id = cid
                self.text = text

        chunks = [FakeChunk("a", "carte de sejour duree"), FakeChunk("b", "recette de cuisine")]

        async def _mock_score(
            state: dict[str, Any], questions: dict[str, Any], **kw: object
        ) -> object:
            text = state.get("chunk_text", "")
            resp = MagicMock()
            resp.scores = {"relevance": MagicMock(score=2.8 if "sejour" in text else 0.4)}
            return resp

        mock_client = AsyncMock()
        mock_client.system_one = _mock_score
        cls = MagicMock()
        cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        cls.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("rag.jev_router.AsyncTypeSafeClient", cls):
            result = asyncio.run(rerank_chunks("question", chunks, threshold=1.2))
        assert len(result) == 1
        assert result[0].id == "a"

    def test_rerank_fallback_on_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_chunks

        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "1")

        class FakeChunk:
            def __init__(self, cid: str) -> None:
                self.id = cid
                self.text = "text"

        chunks = [FakeChunk("a"), FakeChunk("b")]

        async def _slow(**kwargs: object) -> object:
            await asyncio.sleep(10)
            return MagicMock()

        mock_client = AsyncMock()
        mock_client.system_one = _slow
        cls = MagicMock()
        cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        cls.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("rag.jev_router.AsyncTypeSafeClient", cls):
            result = asyncio.run(rerank_chunks("q", chunks, timeout_s=0.1))
        assert [c.id for c in result] == ["a", "b"]

    def test_rerank_empty_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_chunks

        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        from app.config import get_settings

        get_settings.cache_clear()

        class FakeChunk:
            id = "a"
            text = "text"

        result = asyncio.run(rerank_chunks("q", [FakeChunk()]))
        assert len(result) == 1

    def test_rerank_empty_chunks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from rag.jev_router import rerank_chunks

        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        result = asyncio.run(rerank_chunks("q", []))
        assert result == []


class TestEventLoopSafety:
    """D-040: sync wrappers must not crash inside a running event loop."""

    def test_classify_routing_sync_inside_running_loop(self) -> None:
        """classify_routing_sync must work when called from within a running event loop
        (falls back to a worker thread instead of raising RuntimeError)."""
        from rag.jev_router import classify_routing_sync

        mock_resp = _make_response(regime="general")
        patcher, _ = _patch_client(mock_resp)

        async def _call_from_loop() -> Any:
            # We ARE inside a running event loop here.
            asyncio.get_running_loop()  # proves a loop is running
            return classify_routing_sync("Quelle est la duree de la carte ?")

        with patcher:
            result = asyncio.run(_call_from_loop())
        assert result.regime == "general"

    def test_rerank_chunks_sync_inside_running_loop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """rerank_chunks_sync must work when called from within a running event loop."""
        from rag.jev_router import rerank_chunks_sync

        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        monkeypatch.setenv("JEV_RERANK_ENABLED", "1")

        class FakeChunk:
            id = "a"
            text = "text"

        async def _mock_score(
            state: dict[str, Any], questions: dict[str, Any], **kw: object
        ) -> object:
            resp = MagicMock()
            resp.scores = {"relevance": MagicMock(score=2.5)}
            return resp

        mock_client = AsyncMock()
        mock_client.system_one = _mock_score
        cls = MagicMock()
        cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
        cls.return_value.__aexit__ = AsyncMock(return_value=None)

        async def _call_from_loop() -> Any:
            asyncio.get_running_loop()
            with patch("rag.jev_router.AsyncTypeSafeClient", cls):
                return rerank_chunks_sync("q", [FakeChunk()])

        result = asyncio.run(_call_from_loop())
        assert len(result) == 1
