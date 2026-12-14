import pytest

from guardrails.nationality import (
    detect_nationality,
    detect_regime,
    detect_unindexed_iso,
)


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
    ("question", "expected"),
    [
        ("I'm a non-EU student, which permit do I need to work?", "general"),
        ("étudiant non européen, quel titre de séjour ?", "general"),
        ("étudiant hors UE, quel titre de séjour ?", "general"),
        ("I'm an EU citizen, do I need a residence permit to work?", "eu_eea_swiss"),
        ("I'm a European student starting a job in France", "eu_eea_swiss"),
        ("citoyen UE en CDI à Paris", "eu_eea_swiss"),
        ("ressortissant EEE, quel titre de séjour ?", "eu_eea_swiss"),
        ("ressortissant suisse, quel titre ?", "eu_eea_swiss"),
        ("non-European union citizen, which rules apply?", "general"),
    ],
)
def test_detect_regime_handles_eu_phrasings_and_negations(question: str, expected: str) -> None:
    assert detect_regime(question) == expected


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


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Je suis étudiant sénégalais en France", "SN"),
        ("I am a Senegalese student", "SN"),
        ("Ressortissant ivoirien, puis-je travailler ?", "CI"),
        ("I am from Ivory Coast / Côte d'Ivoire", "CI"),
        ("Travailleur malien en France", "ML"),
        ("Cameroonian engineer with job offer", "CM"),
        ("Citoyen de la République du Congo", "CG"),
        ("Ressortissant de RD Congo (Congo-Kinshasa)", None),
        ("I am Nigerian, seeking a talent permit", None),
        ("Je suis nigérien (du Niger)", "NE"),
        ("Ressortissant burkinabè à Lyon", "BF"),
        ("République centrafricaine", "CF"),
        ("I am a British citizen living in Paris after Brexit", "GB"),
        ("Ressortissant britannique avec carte article 50", "GB"),
        ("Je suis monégasque", "MC"),
        ("Citoyen andorran travaillant en France", "AD"),
        ("Je suis algérien", None),
        ("Je suis japonais", None),
    ],
)
def test_detect_unindexed_iso_matches_country_and_avoids_false_positives(
    question: str, expected: str | None
) -> None:
    assert detect_unindexed_iso(question) == expected
