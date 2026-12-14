"""Unit tests for `rag.turn_state` (Phase 1: pure state & execution compiler).

Covers the IRL 4-turn flow, chat-vs-ui_edits precedence, cross-domain pivot regime
fallback, tool memory/trigger decoupling, geo derivation, partial-regime retrieval
union, and the student+arriving "core" pack rule.
"""

from __future__ import annotations

from typing import Any

import pytest

from rag.dossier import Dossier
from rag.turn_state import (
    CLEAR,
    DEPARTMENT_TO_REGION,
    CaseProfile,
    ConversationState,
    TopicFrame,
    TurnDelta,
    TurnPlan,
    TurnRelation,
    compile_turn_plan,
    derive_profile,
    ingest_request,
    reduce_turn_state,
    to_legacy_dossier,
)


def _plan(
    state: ConversationState,
    delta: TurnDelta,
    question: str,
    lang: str = "fr",
    turn_relation: TurnRelation = "continue",
    ui_edits: dict[str, Any] | None = None,
) -> TurnPlan:
    derived = derive_profile(state)
    return compile_turn_plan(state, derived, question, lang, turn_relation, delta, ui_edits or {})


# ---------------------------------------------------------------------------
# (a) 4-turn IRL flow
# ---------------------------------------------------------------------------


class TestFourTurnFlow:
    def test_t1_dz_student_paris_pivot(self) -> None:
        prior, ui_edits = ingest_request(
            {"question": "Je suis étudiant algérien à Paris", "lang": "fr"}
        )
        assert prior == ConversationState()  # legacy request without dossier starts empty
        delta = TurnDelta(
            profile_patch={
                "nationality_iso": "DZ",
                "commune_code": "75056",
                "current_permit": "student",
            },
            subject_permit="student",
            stage="arriving",
            search_query_fr="titre de séjour étudiant algérien à Paris",
        )
        state = reduce_turn_state(
            prior,
            ui_edits,
            delta,
            {"topic": {"domain": "immigration", "confidence": 0.95}},
            "pivot",
        )
        assert state.profile.nationality_iso == "DZ"
        assert state.profile.commune_code == "75056"
        assert state.profile.current_permit == "student"
        assert state.frame is not None
        assert state.frame.subject_permit == "student"
        assert state.frame.stage == "arriving"
        assert state.frame.domain == "immigration"  # confident Jev topic applied on pivot

        derived = derive_profile(state)
        assert derived.nationality_label == "algerian"
        assert derived.profile_regime_id == "algerian_1968"
        assert derived.effective_regime_id == "algerian_1968"
        assert derived.department_code == "75"
        assert derived.region_code == "11"

        plan = _plan(
            state,
            delta,
            "Je suis étudiant algérien à Paris",
            turn_relation="pivot",
            ui_edits=ui_edits,
        )
        # Complete exclusivity + rights -> treaty only; lexical query = search_query_fr.
        assert plan.retrieval_regimes == ["algerian_1968"]
        assert plan.lexical_query == "titre de séjour étudiant algérien à Paris"
        # lang == "fr" on first turn -> raw question, not the search query.
        assert plan.retrieval_query == "Je suis étudiant algérien à Paris"
        # Student + arriving -> NEVER the work pack.
        assert plan.regime_pack_key == ("algerian_1968", "core")
        assert "local_office" in plan.active_tools  # commune set + immigration domain

    def test_t2_documents_continue_keeps_frame(self) -> None:
        state1 = ConversationState(
            profile=CaseProfile(
                nationality_iso="DZ", commune_code="75056", current_permit="student"
            ),
            frame=TopicFrame(domain="immigration", subject_permit="student", stage="arriving"),
        )
        delta = TurnDelta(
            intent_topic="procedure",
            search_query_fr="liste des documents renouvellement titre étudiant",
        )
        state2 = reduce_turn_state(state1, {}, delta, None, "continue")
        assert state2.frame is not None
        # Continue: non-null updates applied, everything else carried over.
        assert state2.frame.intent_topic == "procedure"
        assert state2.frame.subject_permit == "student"
        assert state2.frame.stage == "arriving"
        assert state2.profile == state1.profile

        plan = _plan(state2, delta, "et quels documents ?")
        # Complete exclusivity + procedure -> treaty + general.
        assert plan.retrieval_regimes == ["algerian_1968", "general"]
        assert plan.retrieval_query == "liste des documents renouvellement titre étudiant"

    def test_t3_ma_lyon_correction_chat_beats_ui_edits(self) -> None:
        state2 = ConversationState(
            profile=CaseProfile(
                nationality_iso="DZ", commune_code="75056", current_permit="student"
            ),
            frame=TopicFrame(domain="immigration", subject_permit="student", stage="arriving"),
        )
        ui_edits = {
            "nationality_iso": "DZ",
            "commune_code": "75056",
        }  # stale UI still shows DZ/Paris
        delta = TurnDelta(
            profile_patch={"nationality_iso": "MA", "commune_code": "69123"},
            subject_permit="employee",
            stage="job_offer",
            search_query_fr="passeport talent seuil de salaire marocain à Lyon",
        )
        state3 = reduce_turn_state(state2, ui_edits, delta, None, "correction")
        # Chat (delta) wins over ui_edits in the same turn.
        assert state3.profile.nationality_iso == "MA"
        assert state3.profile.commune_code == "69123"
        assert state3.frame is not None and state3.frame.subject_permit == "employee"
        assert state3.frame.stage == "job_offer"

        derived = derive_profile(state3)
        assert derived.nationality_label == "moroccan"
        assert derived.profile_regime_id == "moroccan_1987"
        assert derived.department_code == "69"
        assert derived.region_code == "84"

    def test_t4_first_student_card_pivot_zero_carryover(self) -> None:
        state3 = ConversationState(
            profile=CaseProfile(
                nationality_iso="MA", commune_code="69123", current_permit="employee"
            ),
            frame=TopicFrame(domain="labor", subject_permit="employee", stage="job_offer"),
        )
        delta = TurnDelta(
            profile_patch={"current_permit": "student"},
            domain="immigration",
            subject_permit="student",
            stage="arriving",
            intent_topic="rights",
        )
        state4 = reduce_turn_state(state3, {}, delta, None, "pivot")
        frame = state4.frame
        assert frame is not None
        # Pivot: brand-new frame — nothing carried over from the labor/job_offer frame.
        assert frame.domain == "immigration"
        assert frame.subject_permit == "student"
        assert frame.stage == "arriving"
        assert frame.intent_topic == "rights"
        # Durable profile facts survive the pivot; only the stated permit changes.
        assert state4.profile.nationality_iso == "MA"
        assert state4.profile.current_permit == "student"


# ---------------------------------------------------------------------------
# (b) same-turn chat vs ui_edits conflict
# ---------------------------------------------------------------------------


class TestChatVsUiEdits:
    def test_delta_overwrites_ui_edit(self) -> None:
        prior = ConversationState(profile=CaseProfile(nationality_iso="DZ"))
        delta = TurnDelta(profile_patch={"nationality_iso": "MA"})
        state = reduce_turn_state(prior, {"nationality_iso": "TN"}, delta, None, "correction")
        assert state.profile.nationality_iso == "MA"

    def test_ui_edit_applies_when_delta_silent(self) -> None:
        prior = ConversationState(profile=CaseProfile(nationality_iso="DZ"))
        state = reduce_turn_state(prior, {"commune_code": "69123"}, TurnDelta(), None, "continue")
        assert state.profile.nationality_iso == "DZ"  # untouched
        assert state.profile.commune_code == "69123"

    def test_explicit_none_clears_field(self) -> None:
        prior = ConversationState(profile=CaseProfile(nationality_iso="DZ", salary_gross=30000.0))
        state = reduce_turn_state(prior, {"salary_gross": None}, TurnDelta(), None, "continue")
        assert state.profile.salary_gross is None
        assert state.profile.nationality_iso == "DZ"

    def test_clear_sentinel_clears_field(self) -> None:
        prior = ConversationState(profile=CaseProfile(nationality_iso="DZ", salary_gross=30000.0))
        delta = TurnDelta(profile_patch={"salary_gross": CLEAR, "nationality_iso": CLEAR})
        state = reduce_turn_state(prior, {}, delta, None, "correction")
        assert state.profile.salary_gross is None
        assert state.profile.nationality_iso is None

    def test_null_patch_value_is_not_a_clear(self) -> None:
        prior = ConversationState(profile=CaseProfile(nationality_iso="DZ"))
        delta = TurnDelta(profile_patch={"nationality_iso": None})
        state = reduce_turn_state(prior, {}, delta, None, "continue")
        assert state.profile.nationality_iso == "DZ"


# ---------------------------------------------------------------------------
# (c) cross-domain pivot: Moroccan immigration -> naturalisation (civil_status)
# ---------------------------------------------------------------------------


class TestCrossDomainPivot:
    def test_naturalisation_falls_back_to_general(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="MA", commune_code="75056"),
            frame=TopicFrame(domain="civil_status", intent_topic="rights"),
        )
        derived = derive_profile(state)
        # moroccan_1987 governs only immigration/labor -> effective regime is general.
        assert derived.profile_regime_id == "moroccan_1987"
        assert derived.effective_regime_id == "general"

        plan = _plan(
            state, TurnDelta(), "Comment demander la nationalité française ?", turn_relation="pivot"
        )
        assert plan.retrieval_regimes == ["general"]
        # No Moroccan treaty pack for a civil_status question.
        assert plan.regime_pack_key is None

    def test_immigration_question_keeps_moroccan_pack(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="MA"),
            frame=TopicFrame(domain="immigration", intent_topic="rights"),
        )
        derived = derive_profile(state)
        assert derived.effective_regime_id == "moroccan_1987"
        plan = _plan(
            state, TurnDelta(), "Quelles règles pour mon titre de séjour ?", turn_relation="pivot"
        )
        assert plan.regime_pack_key == ("moroccan_1987", "core")


# ---------------------------------------------------------------------------
# (d) tool memory vs trigger decoupling
# ---------------------------------------------------------------------------


class TestToolDecoupling:
    def _state_with_salary(self) -> ConversationState:
        return ConversationState(
            profile=CaseProfile(nationality_iso="DZ", commune_code="75056", salary_gross=30000.0),
            frame=TopicFrame(domain="immigration", subject_permit="student", stage="arriving"),
        )

    def test_remembered_salary_does_not_refire_tool(self) -> None:
        state = self._state_with_salary()
        # Unrelated T2 documents question: salary is remembered but NOT re-triggered.
        plan = _plan(
            state, TurnDelta(intent_topic="procedure"), "et quels documents pour renouveler ?"
        )
        assert "salary" not in plan.active_tools

    def test_threshold_question_activates_salary_with_remembered_salary(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="MA", salary_gross=30000.0),
            frame=TopicFrame(
                domain="labor", subject_permit="other", stage="job_offer"
            ),  # passeport talent -> other
        )
        delta = TurnDelta(search_query_fr="seuil de salaire passeport talent")
        plan = _plan(state, delta, "Quel est le seuil de salaire pour le passeport talent ?")
        assert "salary" in plan.active_tools

    def test_salary_change_this_turn_fires_tool(self) -> None:
        state = self._state_with_salary()
        delta = TurnDelta(profile_patch={"salary_gross": 45000.0})
        plan = _plan(state, delta, "J'ai signé à 45000 brut", ui_edits={})
        assert "salary" in plan.active_tools

    def test_requested_tools_fire(self) -> None:
        state = self._state_with_salary()
        delta = TurnDelta(requested_tools=["employer", "tension"], tension_mode="list_region")
        plan = _plan(state, delta, "Parlez-moi des métiers en tension dans ma région")
        assert "employer" in plan.active_tools
        assert "tension" in plan.active_tools

    def test_tension_fires_on_rome_change(self) -> None:
        state = self._state_with_salary()
        delta = TurnDelta(profile_patch={"rome_code": "M1803", "occupation": "développeur"})
        plan = _plan(state, delta, "Et pour ce métier ?")
        assert "tension" in plan.active_tools

    def test_local_office_requires_commune(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ"),
            frame=TopicFrame(domain="immigration"),
        )
        plan = _plan(state, TurnDelta(), "Où déposer ma demande ?")
        assert "local_office" not in plan.active_tools


# ---------------------------------------------------------------------------
# (e) geo derivation
# ---------------------------------------------------------------------------


class TestGeoDerivation:
    @pytest.mark.parametrize(
        ("commune", "department", "region"),
        [
            ("69123", "69", "84"),  # Lyon
            ("75056", "75", "11"),  # Paris
            ("20100", "2A", "94"),  # Ajaccio (numeric Corsican postal code)
            ("2A004", "2A", "94"),  # Ajaccio (INSEE code)
            ("20620", "2B", "94"),  # Haute-Corse (numeric)
            ("2B001", "2B", "94"),  # Haute-Corse (INSEE code)
            ("97100", "971", "01"),  # Guadeloupe
            ("97300", "973", "03"),  # Guyane
            ("13055", "13", "93"),  # Marseille
        ],
    )
    def test_commune_to_department_region(self, commune: str, department: str, region: str) -> None:
        state = ConversationState(profile=CaseProfile(commune_code=commune))
        derived = derive_profile(state)
        assert derived.department_code == department
        assert derived.region_code == region
        assert derived.commune_name is None  # resolved elsewhere, not here

    def test_local_copy_matches_app_locations(self) -> None:
        from app.locations import DEPARTMENT_TO_REGION as APP_MAP

        assert DEPARTMENT_TO_REGION == APP_MAP

    def test_no_commune_no_geo(self) -> None:
        derived = derive_profile(ConversationState())
        assert derived.department_code is None
        assert derived.region_code is None


# ---------------------------------------------------------------------------
# (f) partial regime always unions general
# ---------------------------------------------------------------------------


class TestPartialRegimeUnion:
    @pytest.mark.parametrize("iso,regime", [("MA", "moroccan_1987"), ("TN", "tunisian_1988")])
    @pytest.mark.parametrize("intent", ["rights", "procedure"])
    def test_partial_always_unions_general(self, iso: str, regime: str, intent: str) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso=iso),
            frame=TopicFrame(domain="immigration", intent_topic=intent),
        )
        plan = _plan(state, TurnDelta(), "question", turn_relation="pivot")
        assert plan.retrieval_regimes == [regime, "general"]

    def test_complete_rights_vs_procedure(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ"),
            frame=TopicFrame(domain="immigration", intent_topic="rights"),
        )
        assert _plan(state, TurnDelta(), "q", turn_relation="pivot").retrieval_regimes == [
            "algerian_1968"
        ]
        state_proc = state.model_copy(
            update={"frame": TopicFrame(domain="immigration", intent_topic="procedure")}
        )
        assert _plan(state_proc, TurnDelta(), "q", turn_relation="pivot").retrieval_regimes == [
            "algerian_1968",
            "general",
        ]

    def test_eu_free_movement_and_general(self) -> None:
        eu = ConversationState(
            profile=CaseProfile(nationality_iso="DE"),
            frame=TopicFrame(domain="immigration", intent_topic="rights"),
        )
        assert derive_profile(eu).effective_regime_id == "eu_eea_swiss"
        assert _plan(eu, TurnDelta(), "q", turn_relation="pivot").retrieval_regimes == [
            "eu_eea_swiss"
        ]
        other = ConversationState(profile=CaseProfile(nationality_iso="BR"))
        assert derive_profile(other).effective_regime_id == "general"
        assert _plan(other, TurnDelta(), "q", turn_relation="pivot").retrieval_regimes == [
            "general"
        ]


# ---------------------------------------------------------------------------
# (g) student + arriving never selects the work pack
# ---------------------------------------------------------------------------


class TestStudentArrivingCorePack:
    def test_student_arriving_is_core(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ"),
            frame=TopicFrame(domain="immigration", subject_permit="student", stage="arriving"),
        )
        plan = _plan(state, TurnDelta(), "Quelles sont les règles ?", turn_relation="pivot")
        assert plan.regime_pack_key == ("algerian_1968", "core")

    def test_student_working_is_work_pack(self) -> None:
        state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ"),
            frame=TopicFrame(domain="labor", subject_permit="student", stage="working"),
        )
        plan = _plan(
            state, TurnDelta(), "Combien d'heures puis-je travailler ?", turn_relation="pivot"
        )
        assert plan.regime_pack_key == ("algerian_1968", "work")


# ---------------------------------------------------------------------------
# ingest_request, derive_profile regime fallbacks, retrieval query rules, dossier
# ---------------------------------------------------------------------------


class TestIngestRequest:
    def test_state_passthrough(self) -> None:
        state = ConversationState(profile=CaseProfile(nationality_iso="DZ"))
        prior, ui = ingest_request(
            {"state": state.model_dump(), "ui_edits": {"commune_code": "75056"}}
        )
        assert prior == state
        assert ui == {"commune_code": "75056"}

    def test_legacy_dossier_mapping(self) -> None:
        prior, ui = ingest_request(
            {
                "question": "...",
                "dossier": {
                    "nationality": "algerian",
                    "permit": "student",
                    "journey_stage": "arriving",
                    "city": "75056",
                    "department": "11",  # derived, NOT stored
                    "occupation": "étudiant",
                    "salary_eur": 12000.0,
                },
            }
        )
        assert prior.profile.nationality_iso == "DZ"
        assert prior.profile.current_permit == "student"
        assert prior.profile.commune_code == "75056"
        assert prior.profile.occupation == "étudiant"
        assert prior.profile.salary_gross == 12000.0
        assert prior.frame is not None and prior.frame.stage == "arriving"
        assert ui == {}

    def test_legacy_flat_fields_become_ui_edits(self) -> None:
        prior, ui = ingest_request(
            {
                "question": "...",
                "nationality": "moroccan",
                "nationality_code": "MA",
                "commune_code": "69123",
                "permit_type": "employee",
                "stage": "job_offer",
                "salary_gross": 40000.0,
                "employer_query": "Acme SA",
                "rome_code": "M1803",
                "region_code": "84",
            }
        )
        assert prior == ConversationState()
        assert ui["nationality_iso"] == "MA"  # nationality_code wins via mapping, label also maps
        assert ui["commune_code"] == "69123"
        assert ui["current_permit"] == "employee"
        assert ui["stage"] == "job_offer"
        assert ui["salary_gross"] == 40000.0
        assert ui["employer_query"] == "Acme SA"
        assert ui["rome_code"] == "M1803"
        assert ui["region_code"] == "84"

    def test_default_flat_fields_are_not_ui_edits(self) -> None:
        _, ui = ingest_request({"question": "...", "nationality": "unknown"})
        assert ui == {}


class TestDeriveProfile:
    def test_jev_and_regex_fallbacks(self) -> None:
        assert (
            derive_profile(ConversationState(), "algerian_1968", None).profile_regime_id
            == "algerian_1968"
        )
        assert (
            derive_profile(ConversationState(), None, "moroccan_1987").profile_regime_id
            == "moroccan_1987"
        )
        assert derive_profile(ConversationState()).profile_regime_id == "general"
        assert derive_profile(ConversationState()).nationality_label == "unknown"

    def test_unmapped_iso_is_other(self) -> None:
        derived = derive_profile(ConversationState(profile=CaseProfile(nationality_iso="BR")))
        assert derived.nationality_label == "other"
        assert derived.profile_regime_id == "general"

    def test_eu_label(self) -> None:
        derived = derive_profile(ConversationState(profile=CaseProfile(nationality_iso="CH")))
        assert derived.nationality_label == "eu_eea"
        assert derived.profile_regime_id == "eu_eea_swiss"


class TestRetrievalQuery:
    def test_pivot_non_fr_uses_search_query(self) -> None:
        state = ConversationState(frame=None)
        delta = TurnDelta(search_query_fr="règles titre étudiant algérien")
        plan = _plan(
            state, delta, "What are the rules for a student visa?", lang="en", turn_relation="pivot"
        )
        assert plan.retrieval_query == "règles titre étudiant algérien"

    def test_continue_short_anaphoric_uses_summary(self) -> None:
        state = ConversationState(
            frame=TopicFrame(
                domain="immigration", topic_summary_fr="renouvellement titre étudiant algérien"
            )
        )
        plan = _plan(state, TurnDelta(), "et les documents ?")
        assert plan.retrieval_query == "renouvellement titre étudiant algérien et les documents ?"

    def test_continue_long_question_uses_question_alone(self) -> None:
        long_q = "Je voudrais savoir exactement quels justificatifs je dois préparer " + "x" * 120
        state = ConversationState(
            frame=TopicFrame(
                domain="immigration", topic_summary_fr="renouvellement titre étudiant algérien"
            )
        )
        plan = _plan(state, TurnDelta(), long_q)
        assert plan.retrieval_query == long_q
        assert plan.lexical_query is None


class TestToLegacyDossier:
    def test_round_trip_mapping(self) -> None:
        state = ConversationState(
            profile=CaseProfile(
                nationality_iso="DZ",
                commune_code="69123",
                current_permit="student",
                salary_gross=30000.0,
            ),
            frame=TopicFrame(stage="arriving"),
        )
        derived = derive_profile(state)
        dossier = to_legacy_dossier(state, derived)
        assert isinstance(dossier, Dossier)
        assert dossier.nationality == "algerian"
        assert dossier.regime_id == "algerian_1968"
        assert dossier.permit == "student"
        assert dossier.journey_stage == "arriving"
        assert dossier.city == "69123"
        assert dossier.department == "84"
        assert dossier.salary_eur == 30000.0


def test_continue_frame_precedence_jev_does_not_override_delta_or_ui() -> None:
    prior = ConversationState(
        frame=TopicFrame(domain="immigration", stage="renewing", intent_topic="rights")
    )
    jev = {
        "topic": {
            "confidence": 0.95,
            "stage": "arriving",
            "intent_topic": "rights",
            "domain": "labor",
        }
    }
    delta = TurnDelta(stage="working", intent_topic="procedure")
    out = reduce_turn_state(
        prior,
        ui_edits={"stage": "job_offer"},
        delta=delta,
        jev=jev,
        turn_relation="continue",
    )
    assert out.frame is not None
    assert out.frame.stage == "job_offer"
    assert out.frame.intent_topic == "procedure"
    assert out.frame.domain == "labor"


class TestComparativeSubjectAndRegimeOverrides:
    def test_comparative_subject_iso_preserves_sticky_user_profile_and_snaps_back(self) -> None:
        from rag.turn_state import active_nationality_iso, has_comparative_focus

        prior = ConversationState(
            profile=CaseProfile(nationality_iso="DZ", current_permit="student"),
            frame=TopicFrame(domain="immigration", subject_permit="student", stage="renewing"),
        )
        # Comparative turn: ask about Moroccans -> profile stays DZ, frame focus is MA.
        s_ma = reduce_turn_state(
            prior,
            {},
            TurnDelta(subject_nationality_iso="MA"),
            None,
            "continue",
        )
        assert s_ma.profile.nationality_iso == "DZ"
        assert s_ma.frame is not None and s_ma.frame.subject_nationality_iso == "MA"
        assert active_nationality_iso(s_ma) == "MA"
        assert has_comparative_focus(s_ma)
        d_ma = derive_profile(s_ma)
        assert d_ma.nationality_label == "algerian"
        assert d_ma.effective_regime_id == "moroccan_1987"
        assert to_legacy_dossier(s_ma, d_ma).nationality == "moroccan"

        # Follow-up on the comparative turn stays on MA.
        s_cost = reduce_turn_state(s_ma, {}, TurnDelta(), None, "continue")
        assert active_nationality_iso(s_cost) == "MA"
        assert derive_profile(s_cost).effective_regime_id == "moroccan_1987"

        # Snap-back ("Et pour moi ?") clears frame focus -> returns to sticky DZ profile.
        s_back = reduce_turn_state(
            s_cost,
            {},
            TurnDelta(subject_nationality_iso="CLEAR"),
            None,
            "continue",
        )
        assert s_back.profile.nationality_iso == "DZ"
        assert s_back.frame is not None and s_back.frame.subject_nationality_iso is None
        assert not has_comparative_focus(s_back)
        assert active_nationality_iso(s_back) == "DZ"
        assert derive_profile(s_back).effective_regime_id == "algerian_1968"

    def test_eu_spouse_keeps_applicant_iso_and_sets_regime_override(self) -> None:
        state = reduce_turn_state(
            ConversationState(),
            {},
            TurnDelta(
                profile_patch={"nationality_iso": "DZ"},
                subject_regime_override="eu_eea_swiss",
                domain="immigration",
            ),
            None,
            "pivot",
        )
        assert state.profile.nationality_iso == "DZ"
        assert state.frame is not None
        assert state.frame.subject_nationality_iso is None
        assert state.frame.subject_regime_override == "eu_eea_swiss"
        derived = derive_profile(state)
        assert derived.nationality_label == "algerian"
        assert derived.effective_regime_id == "eu_eea_swiss"

    def test_treaty_to_general_override_and_strict_iso_hygiene(self) -> None:
        # Non-ISO sentinels like "OTHER" are rejected on ISO fields; use regime_override.
        assert CaseProfile(nationality_iso="OTHER").nationality_iso is None
        assert TopicFrame(subject_nationality_iso="OTHER").subject_nationality_iso is None
        assert TurnDelta(subject_nationality_iso="INVALID").subject_nationality_iso is None

        # Explicit general profile override via UI select/chip
        gen_prof = CaseProfile(regime_override="general")
        d_gen = derive_profile(ConversationState(profile=gen_prof))
        assert d_gen.nationality_label == "other"
        assert d_gen.effective_regime_id == "general"

        eu_prof = CaseProfile(regime_override="eu_eea_swiss")
        d_eu = derive_profile(ConversationState(profile=eu_prof))
        assert d_eu.nationality_label == "eu_eea"
        assert d_eu.effective_regime_id == "eu_eea_swiss"

        # Active general override on TopicFrame clears inherited DZ treaty
        prior_dz = ConversationState(
            profile=CaseProfile(nationality_iso="DZ"),
            frame=TopicFrame(domain="immigration"),
        )
        s_br = reduce_turn_state(
            prior_dz, {}, TurnDelta(subject_nationality_iso="BR"), None, "continue"
        )
        assert s_br.profile.nationality_iso == "DZ"
        assert derive_profile(s_br).effective_regime_id == "general"

        s_override = reduce_turn_state(
            prior_dz, {}, TurnDelta(subject_regime_override="general"), None, "continue"
        )
        assert s_override.profile.nationality_iso == "DZ"
        assert derive_profile(s_override).effective_regime_id == "general"

    def test_turn_plan_compiles_single_effective_context(self) -> None:
        # Change of status: profile=student, frame=employee -> effective_permit=employee.
        cos_state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ", current_permit="student"),
            frame=TopicFrame(domain="labor", subject_permit="employee", stage="job_offer"),
        )
        cos_plan = _plan(cos_state, TurnDelta(), "Quel salaire minimum ?")
        assert cos_plan.effective_permit == "employee"
        assert cos_plan.effective_nationality_iso == "DZ"
        assert "salary" in cos_plan.active_tools

        # Renewal after setting profile permit without frame.subject_permit -> profile wins.
        ren_state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ", current_permit="student"),
            frame=TopicFrame(domain="immigration", subject_permit=None, stage="renewing"),
        )
        ren_plan = _plan(ren_state, TurnDelta(), "Précision : Étudiant")
        assert ren_plan.effective_permit == "student"
        assert ren_plan.effective_nationality_iso == "DZ"

        # Comparative turn: frame subject ISO wins in compiled plan while profile stays DZ.
        comp_state = ConversationState(
            profile=CaseProfile(nationality_iso="DZ", current_permit="student"),
            frame=TopicFrame(
                domain="immigration",
                subject_permit=None,
                subject_nationality_iso="SN",
                stage="renewing",
            ),
        )
        comp_plan = _plan(comp_state, TurnDelta(), "Et les sénégalais ?")
        assert comp_plan.effective_permit == "student"
        assert comp_plan.effective_nationality_iso == "SN"
        assert comp_plan.derived.effective_regime_id == "general"
