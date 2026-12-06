from dataclasses import dataclass

import pytest

from rag.precedence import (
    PrecedenceDecision,
    decide,
    load_regimes,
    merge,
    order,
    regime_for_iso,
    topic_of,
    unindexed_agreement_for_iso,
)


@dataclass(frozen=True)
class C:
    name: str
    source_type: str
    nationality_scope: str = "all"

    @property
    def id(self) -> str:
        return self.name


CHUNKS = [
    C("sheet", "fact_sheet"),
    C("ceseda", "law"),
    C("alg-sheet", "fact_sheet", "algerian"),
    C("agreement", "treaty", "algerian"),
    C("ruling", "case_law", "algerian"),
]


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("Un étudiant algérien peut-il travailler pendant ses études ?", "rights"),
        ("Quel certificat de résidence demander avec une offre d'emploi ?", "rights"),
        ("Comment un Algérien obtient-il un certificat de 10 ans ?", "rights"),
        ("Where does an Algerian student apply to renew (ANEF or prefecture)?", "procedure"),
        ("ou deposer la demande de titre de sejour ?", "procedure"),
        ("Quels documents pour renouveler mon certificat de résidence ?", "procedure"),
        ("Quel est le coût du certificat de résidence étudiant ?", "procedure"),
        # French "ou" (or) must never match procedural "où" (where).
        (
            "Comment obtenir la carte recherche d'emploi ou création d'entreprise "
            "(RECE) après un master ?",
            "rights",
        ),
        (
            "Un ressortissant tunisien diplômé d'un master en France peut-il demander "
            "la carte RECE ou relève-t-il de l'accord franco-tunisien ?",
            "rights",
        ),
        (
            "Un ressortissant algérien peut-il obtenir une carte de séjour "
            "« Talent - salarié qualifié » ou « carte bleue européenne » ?",
            "rights",
        ),
        (
            "Un citoyen de l'Union européenne qui travaille en France doit-il demander "
            "une autorisation de travail ou un titre de séjour ?",
            "rights",
        ),
    ],
)
def test_topic(question: str, topic: str) -> None:
    assert topic_of(question) == topic


def test_rights_question_puts_agreement_and_case_law_first() -> None:
    decision = decide("Un Algérien peut-il obtenir le titre talent ?", algerian=True)
    assert decision.governing == "agreement"
    assert [c.name for c in order(CHUNKS, decision)] == [
        "agreement",
        "ruling",
        "alg-sheet",
        "sheet",
        "ceseda",
    ]


def test_procedure_question_puts_sheets_first_and_keeps_the_agreement() -> None:
    decision = decide("Où déposer la demande de renouvellement ?", algerian=True)
    assert decision.governing == "general"
    assert [c.name for c in order(CHUNKS, decision)] == [
        "alg-sheet",
        "sheet",
        "ceseda",
        "agreement",
        "ruling",
    ]


def test_non_algerian_question_keeps_retrieval_order() -> None:
    decision = decide("Un étudiant peut-il travailler ?", algerian=False)
    assert decision.governing == "general" and decision.topic is None
    assert order(CHUNKS, decision) == CHUNKS


def test_merge_appends_only_new_chunks() -> None:
    extra = [C("agreement", "treaty", "algerian"), C("other-article", "treaty", "algerian")]
    merged = merge(CHUNKS[:2], [*extra, CHUNKS[0]])
    assert [c.name for c in merged] == ["sheet", "ceseda", "agreement", "other-article"]


def test_diversify_caps_chunks_per_source_and_backfills_if_needed() -> None:
    from rag.retrieval import RetrievedChunk
    from rag.search import diversify

    def chunk(source_id: str, idx: int) -> RetrievedChunk:
        return RetrievedChunk(
            f"fact_sheet:{source_id}:{idx}",
            "fact_sheet",
            source_id,
            source_id,
            f"https://example.test/{source_id}",
            "text",
            "all",
            "official",
            1.0 - idx * 0.01,
            idx + 1,
            idx + 1,
        )

    flood = [chunk("F2728", i) for i in range(6)] + [chunk("F2229", 0), chunk("F16922", 0)]
    result = diversify(flood, limit=6, max_per_source=4)
    assert [c.id for c in result] == [
        "fact_sheet:F2728:0",
        "fact_sheet:F2728:1",
        "fact_sheet:F2728:2",
        "fact_sheet:F2728:3",
        "fact_sheet:F2229:0",
        "fact_sheet:F16922:0",
    ]
    # Backfills from overflow when fewer than `limit` chunks pass the cap.
    only_one_source = [chunk("F2728", i) for i in range(6)]
    assert len(diversify(only_one_source, limit=6, max_per_source=4)) == 6


def test_regimes_table_and_multi_regime_precedence() -> None:
    regimes = load_regimes()
    assert {"general", "algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss"} <= set(
        regimes
    )
    tn = regime_for_iso("TN")
    ma = regime_for_iso("ma")
    de = regime_for_iso("DE")
    assert tn is not None and tn.id == "tunisian_1988"
    assert ma is not None and ma.id == "moroccan_1987"
    assert de is not None and de.id == "eu_eea_swiss"
    assert regime_for_iso("US") is None

    tn_decision = decide(
        "Un ressortissant tunisien peut-il obtenir une carte de 10 ans ?",
        regime_id="tunisian_1988",
    )
    assert tn_decision.governing == "agreement"
    assert tn_decision.nationality_scope == "tunisian"
    tn_chunks = [
        C("sheet", "fact_sheet", "all"),
        C("tn-sheet", "fact_sheet", "tunisian"),
        C("tn-treaty", "treaty", "tunisian"),
    ]
    assert [c.name for c in order(tn_chunks, tn_decision)] == ["tn-treaty", "tn-sheet", "sheet"]

    eu_decision = decide(
        "Does an EU citizen need a work permit in France?",
        regime_id="eu_eea_swiss",
    )
    assert eu_decision.governing == "general"
    assert eu_decision.nationality_scope == "eu_eea"
    eu_chunks = [
        C("ceseda", "law", "all"),
        C("sheet", "fact_sheet", "all"),
        C("eu-dir", "eu_directive", "all"),
        C("eu-sheet", "fact_sheet", "eu_eea"),
    ]
    assert [c.name for c in order(eu_chunks, eu_decision)][:2] == ["eu-dir", "eu-sheet"]


# -------------------------------------------------------------------------------------------
# Unindexed bilateral agreements (D-033)
# -------------------------------------------------------------------------------------------


def test_unindexed_agreement_for_iso() -> None:
    sn = unindexed_agreement_for_iso("SN")
    assert sn is not None and sn == "Accord bilatéral franco-sénégalais"
    assert unindexed_agreement_for_iso("sn") == sn  # case-insensitive
    assert unindexed_agreement_for_iso("ML") is not None
    # Indexed regimes never carry an unindexed caveat.
    assert unindexed_agreement_for_iso("DZ") is None
    assert unindexed_agreement_for_iso("TN") is None
    assert unindexed_agreement_for_iso("MA") is None
    assert unindexed_agreement_for_iso("DE") is None
    # No agreement, missing or malformed input.
    assert unindexed_agreement_for_iso("US") is None
    assert unindexed_agreement_for_iso(None) is None
    assert unindexed_agreement_for_iso("") is None
    assert unindexed_agreement_for_iso("SEN") is None


def test_unindexed_agreements_table_is_loaded_from_regimes_yaml() -> None:
    from rag.precedence import _load_regimes_config

    table = _load_regimes_config().unindexed_bilateral_agreements
    assert set(table) == {"SN", "CI", "ML", "CM", "GA", "CG", "BF", "BJ", "TG", "MR", "NE", "CF"}
    assert all(label.startswith("Accord bilatéral franco-") for label in table.values())


def test_decide_attaches_unindexed_agreement_under_general_regime() -> None:
    decision = decide(
        "Un ressortissant sénégalais peut-il changer de statut ?", nationality_iso="SN"
    )
    assert decision.governing == "general" and decision.topic is None
    assert decision.regime_id == "general"
    assert decision.unindexed_agreement == "Accord bilatéral franco-sénégalais"


def test_decide_keeps_unindexed_agreement_off_indexed_regimes() -> None:
    dz = decide("Un Algérien peut-il travailler ?", regime_id="algerian_1968", nationality_iso="DZ")
    assert dz.regime_id == "algerian_1968" and dz.unindexed_agreement is None
    eu = decide("Does an EU citizen need a permit?", regime_id="eu_eea_swiss", nationality_iso="DE")
    assert eu.regime_id == "eu_eea_swiss" and eu.unindexed_agreement is None


def test_precedence_decision_unindexed_agreement_defaults_to_none() -> None:
    decision = PrecedenceDecision("general", None)
    assert decision.unindexed_agreement is None
    assert (decision.regime_id, decision.nationality_scope) == ("general", "all")


def test_non_applicable_permits_force_agreement_governing_even_with_procedure_words() -> None:
    for question in (
        "Quels documents pour obtenir la carte RECE après un master pour un algérien ?",
        "Quel est le coût du passeport talent pour un Algérien ?",
        "Où déposer une demande de carte bleue européenne en tant qu'Algérien ?",
        "Quels documents pour une carte de séjour pluriannuelle étudiant pour un Algérien ?",
    ):
        decision = decide(question, algerian=True, regime_id="algerian_1968", nationality_iso="DZ")
        assert decision.governing == "agreement"
        assert decision.topic == "rights"


def test_conjunction_ou_does_not_demote_treaty_queries_to_general_procedure() -> None:
    tn = decide(
        "Un ressortissant tunisien diplômé d'un master en France peut-il demander "
        "la carte RECE ou relève-t-il de l'accord franco-tunisien ?",
        regime_id="tunisian_1988",
        nationality_iso="TN",
    )
    assert tn.governing == "agreement" and tn.topic == "rights"

    dz = decide(
        "Un ressortissant algérien peut-il obtenir une carte de séjour "
        "« Talent - salarié qualifié » ou « carte bleue européenne » ?",
        algerian=True,
        regime_id="algerian_1968",
        nationality_iso="DZ",
    )
    assert dz.governing == "agreement" and dz.topic == "rights"

    rece_dz = decide(
        "Comment obtenir la carte recherche d'emploi ou création d'entreprise "
        "(RECE) après un master pour un algérien ?",
        algerian=True,
        regime_id="algerian_1968",
        nationality_iso="DZ",
    )
    assert rece_dz.governing == "agreement" and rece_dz.topic == "rights"
