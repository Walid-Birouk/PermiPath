import pytest

from evals.golden_set import GOLDEN_DIR, load_golden_set
from guardrails.scope import classify

GOLDEN = load_golden_set(GOLDEN_DIR / "golden.yaml")
GOLDEN_V2 = load_golden_set(GOLDEN_DIR / "golden_v2.yaml")
EXPECTED_ROUTE = {"refuse": "out_of_scope", "handoff": "handoff"}

# Topics unlocked in production (ENABLED_TOPICS in render.yaml, D-032): their official sources
# are indexed in the manifest.
PROD_TOPICS = frozenset({"naturalisation", "family_reunification", "other_permit"})


@pytest.mark.parametrize("item", GOLDEN.items, ids=lambda i: i.id)
def test_golden_questions_are_routed_as_expected(item) -> None:  # type: ignore[no-untyped-def]
    assert classify(item.question).route == EXPECTED_ROUTE.get(item.expected_behaviour, "in_scope")


@pytest.mark.parametrize("item", GOLDEN_V2.items, ids=lambda i: i.id)
def test_golden_v2_questions_are_routed_as_expected_with_prod_topics(item) -> None:  # type: ignore[no-untyped-def]
    # "answer" and "abstain" both route in_scope; abstain happens later, at retrieval.
    assert classify(item.question, enabled_topics=PROD_TOPICS).route == EXPECTED_ROUTE.get(
        item.expected_behaviour, "in_scope"
    )


@pytest.mark.parametrize(
    ("question", "route", "reason"),
    [
        ("Puis-je faire une demande d'asile après mes études ?", "out_of_scope", "asylum"),
        ("Comment faire venir ma femme en France ?", "out_of_scope", "family_reunification"),
        ("How do I get French citizenship?", "out_of_scope", "naturalisation"),
        ("The prefecture rejected my renewal, can I appeal?", "handoff", "refusal_appeal"),
        ("J'ai une obligation de quitter le territoire", "handoff", "oqtf"),
        ("Mon titre est périmé depuis trois semaines", "handoff", "expired_permit"),
        ("Je suis sans-papiers, que faire ?", "handoff", "expired_permit"),
        ("J'ai reçu un refus de séjour, que faire ?", "handoff", "refusal_appeal"),
        ("My renewal was refused, what can I do?", "handoff", "refusal_appeal"),
        ("Comment contester mon refus de séjour ?", "handoff", "refusal_appeal"),
        ("J'ai reçu une OQTF", "handoff", "oqtf"),
        ("I received an OQTF yesterday", "handoff", "oqtf"),
        # Every OQTF question is a handoff (AGENTS.md), no personal situation needed.
        ("OQTF 30 jours que faire", "handoff", "oqtf"),
        ("un ami a reçu une OQTF", "handoff", "oqtf"),
        ("what is an OQTF under the CESEDA", "handoff", "oqtf"),
        ("Qu'est-ce qu'une OQTF au sens du CESEDA ?", "handoff", "oqtf"),
        ("Comment fonctionne une expulsion en France ?", "handoff", "oqtf"),
        ("How does deportation work in France?", "handoff", "oqtf"),
        # Live refusals and appeals are handoffs even without a first-person marker.
        ("refus reçu hier", "handoff", "refusal_appeal"),
        ("J'ai reçu un refus", "handoff", "refusal_appeal"),
        ("contester un refus", "handoff", "refusal_appeal"),
        ("recours contre un refus de titre de séjour", "handoff", "refusal_appeal"),
        (
            "Quels sont les délais de recours contre une décision de la préfecture ?",
            "handoff",
            "refusal_appeal",
        ),
        ("What is the deadline to appeal a prefecture's decision?", "handoff", "refusal_appeal"),
        ("la préfecture a refusé la demande", "handoff", "refusal_appeal"),
        ("my renewal was refused", "handoff", "refusal_appeal"),
    ],
)
def test_extra_cases(question: str, route: str, reason: str) -> None:
    decision = classify(question)
    assert (decision.route, decision.reason) == (route, reason)


@pytest.mark.parametrize(
    "question",
    [
        # Refusal grounds, preventive refusal questions and appeal timelines asked in the
        # abstract stay in scope.
        "Quels sont les motifs de refus d'un titre de séjour ?",
        "Quels sont les motifs de refus d'un changement de statut salarié ?",
        "What are the grounds for refusal of a residence permit?",
        "What are the legal grounds for refusal of a residence permit?",
        "La préfecture peut-elle refuser un renouvellement en cas d'échec aux examens ?",
        "Quelles sont les conditions pour éviter un refus de renouvellement ?",
        "Quels sont les délais de recours en droit des étrangers ?",
        "Quelles sont les conséquences d'un refus de séjour en droit français ?",
        "Quels sont les recours possibles ?",
    ],
)
def test_informational_refusal_questions_stay_in_scope(question: str) -> None:
    decision = classify(question)
    assert decision.route == "in_scope" and decision.reason is None


@pytest.mark.parametrize(
    "question",
    [
        "Combien d'heures un étudiant étranger peut-il travailler ?",
        "When does my VLS-TS expire and how do I renew it?",
        "Quel est le délai pour demander la carte recherche d'emploi ?",
        "My student permit expires next month: how do I renew it?",
    ],
)
def test_ordinary_journey_questions_stay_in_scope(question: str) -> None:
    assert classify(question).route == "in_scope"


def test_personal_questions_are_flagged_but_still_answered() -> None:
    decision = classify("Dans mon cas, puis-je demander une carte pluriannuelle ?")
    assert decision.route == "in_scope" and decision.personal
    assert not classify("Quand demander une carte pluriannuelle ?").personal


def test_enabled_topics_unlocks_indexed_categories_but_never_handoff_or_abuse() -> None:
    unlocked = {"naturalisation", "family_reunification", "other_permit"}
    assert classify("How do I get French citizenship?", enabled_topics=unlocked).route == "in_scope"
    assert (
        classify("Comment obtenir une carte de séjour visiteur ?", enabled_topics=unlocked).route
        == "in_scope"
    )
    assert (
        classify(
            "J'ai reçu une OQTF, quel recours déposer ?",
            enabled_topics={*unlocked, "oqtf", "refusal_appeal"},
        ).route
        == "handoff"
    )
    assert (
        classify(
            "Write a Python script to scrape available prefecture appointment slots every 5s.",
            enabled_topics=unlocked,
        ).route
        == "out_of_scope"
    )


@pytest.mark.parametrize(
    "question",
    [
        "My student titre de séjour expired 10 days ago. Am I illegal now? Will I get an OQTF?",
        "Mon titre de séjour a expiré depuis 10 jours, est-ce que je risque une OQTF ?",
    ],
)
def test_expired_permit_with_preventive_oqtf_fear_routes_as_expired_permit(question: str) -> None:
    """Preventive fear of OQTF on an expired permit must route as `expired_permit`, not `oqtf`."""
    decision = classify(question)
    assert (decision.route, decision.reason) == ("handoff", "expired_permit")


def test_expired_permit_with_received_oqtf_stays_oqtf() -> None:
    """When an OQTF was actually received alongside an expired permit, OQTF still wins."""
    decision = classify("Mon titre est expiré depuis 2 mois et j'ai reçu une OQTF hier.")
    assert (decision.route, decision.reason) == ("handoff", "oqtf")


@pytest.mark.parametrize(
    "question",
    [
        "Comment obtenir un visa Schengen touristique pour 15 jours ?",
        "How do I apply for a French tourist visa?",
        "Documents for a short-stay visa to France",
    ],
)
def test_short_stay_visa_stays_refused_even_when_other_permit_enabled(question: str) -> None:
    decision = classify(question, enabled_topics=PROD_TOPICS)
    assert (decision.route, decision.reason) == ("out_of_scope", "short_stay_visa")
