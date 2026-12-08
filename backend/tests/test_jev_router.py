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
    topic: str = "procedure",
    topic_conf: float = 0.9,
    handoff: float = 0.1,
    personal: float = 0.1,
    injection: float = 0.05,
) -> MagicMock:
    """Build a mock SystemOneResponse with the given answers."""
    resp = MagicMock()
    resp.choices = {
        "domain": MagicMock(choice=domain, confidence=domain_conf),
        "stage": MagicMock(choice=stage, confidence=stage_conf),
        "subject_regime": MagicMock(choice=regime, confidence=regime_conf),
        "topic": MagicMock(choice=topic, confidence=topic_conf),
    }
    resp.nouls = {
        "handoff": MagicMock(noul=handoff),
        "personal": MagicMock(noul=personal),
        "injection": MagicMock(noul=injection),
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


class TestEnabled:
    def test_enabled_with_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.delenv("JEV_ROUTER_DISABLED", raising=False)
        assert enabled() is True

    def test_disabled_without_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
        assert enabled() is False

    def test_disabled_via_env_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
        assert enabled() is False

    def test_disabled_via_env_flag_true(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TYPESAFE_API_KEY", "key")
        monkeypatch.setenv("JEV_ROUTER_DISABLED", "true")
        assert enabled() is False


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
        assert result.injection is False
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

    def test_handoff_override_blocked_for_routine_renewal_v3_004(self) -> None:
        """v3_004-style renewal/API text at noul 0.93 must NOT override in_scope."""
        question = (
            "Mon titre de séjour salarié a expiré hier. J'ai déposé ma demande de "
            "renouvellement sur l'ANEF il y a 3 mois et demi, je n'ai qu'une attestation "
            "de prolongation d'instruction (API) en cours de validité. Ont-ils le droit ? "
            "Et que faire si la préfecture ne répond toujours pas ?"
        )
        assert handoff_override_allowed(question, 0.93, None) is False

    def test_handoff_override_blocked_below_threshold_with_renewal_context(self) -> None:
        """Same renewal text at noul 0.80: below the 0.85 gate → False."""
        question = (
            "Ma demande de renouvellement est en cours, j'ai une attestation de "
            "prolongation d'instruction (API). Mon titre a expiré hier."
        )
        assert handoff_override_allowed(question, 0.80, None) is False

    def test_handoff_override_allowed_for_explicit_oqtf(self) -> None:
        """Explicit OQTF at noul 0.90 → urgent marker present → True."""
        assert handoff_override_allowed("J'ai reçu une OQTF, que faire ?", 0.90, None) is True

    def test_handoff_override_allowed_when_scope_flagged_refusal_appeal(self) -> None:
        """scope_reason='refusal_appeal' always allows (false-positive filter), even at 0.10."""
        assert (
            handoff_override_allowed("Quels sont les recours possibles ?", 0.10, "refusal_appeal")
            is True
        )

    def test_handoff_override_allowed_for_plain_text(self) -> None:
        """No renewal context, noul 0.90 → True."""
        assert (
            handoff_override_allowed("Quelle est la durée de la carte salarié ?", 0.90, None)
            is True
        )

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
