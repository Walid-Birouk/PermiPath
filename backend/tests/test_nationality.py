import pytest

from guardrails.nationality import detect_nationality, detect_regime


@pytest.mark.parametrize(
    "question",
    [
        "Je suis étudiant algérien : quel titre de séjour ?",
        "Un Algérien peut-il obtenir le titre « talent » ?",
        "Étudiante algérienne, je cherche un emploi",
        "I am an Algerian student finishing my degree",
        "Where does a student renew a residence certificate?",
        "Comment renouveler mon certificat de résidence étudiant ?",
        "Je viens d'Algérie pour étudier",
    ],
)
def test_explicit_algerian_mentions_are_detected(question: str) -> None:
    assert detect_nationality(question) == "algerian"


@pytest.mark.parametrize(
    "question",
    [
        "Combien d'heures un étudiant étranger peut-il travailler ?",
        "Je suis marocain, quel titre après mon master ?",
        "What is the talent permit?",
        "Quelle carte de résident après 5 ans ?",
    ],
)
def test_other_questions_stay_unknown(question: str) -> None:
    assert detect_nationality(question) == "unknown"


@pytest.mark.parametrize(
    ("question", "iso_code", "expected"),
    [
        ("Un ressortissant tunisien peut-il demander RECE ?", None, "tunisian_1988"),
        ("Je suis marocain, quel titre après mon master ?", None, "moroccan_1987"),
        ("I am an EU/EEA citizen studying in France", None, "eu_eea_swiss"),
        ("Comment renouveler mon titre ?", "DZ", "algerian_1968"),
        ("How do I renew my permit?", "TN", "tunisian_1988"),
        ("How do I renew my permit?", "DE", "eu_eea_swiss"),
        ("How do I renew my permit?", "US", "general"),
        ("How do I renew my permit?", None, "general"),
    ],
)
def test_detect_regime_resolves_iso_and_explicit_mentions(
    question: str, iso_code: str | None, expected: str
) -> None:
    assert detect_regime(question, iso_code) == expected
