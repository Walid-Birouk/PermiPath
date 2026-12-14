"""Rules table: file schema, grounding checks, matcher, load into Postgres. Fictive values."""

from datetime import UTC, date, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from db.models import Chunk, Rule
from ingestion.rules import (
    IndexedSource,
    RulesFile,
    check_rules,
    load_rules_file,
    normalise,
    sync_rules,
)
from rag.rules import (
    RuleRow,
    RulesTool,
    _allowed_scopes,
    match,
    resolve_scope,
    scoped_lookup,
    select_rows,
    terms,
)

SOURCE_TEXT = "Le plafond fictif est de 321 heures par an, soit douze lunes. Il faut payer 42 € ."
NOW = datetime(2026, 11, 27, tzinfo=UTC)


def _rule(**overrides: Any) -> dict[str, Any]:
    rule = {
        "id": "fictive-hours",
        "permit": "cst_etudiant",
        "nationality_scope": "all",
        "topic": "work_limit",
        "stage": "working",
        "label": {"fr": "Plafond fictif", "en": "Fictive cap"},
        "value": "321 heures par an",
        "quote": "Le plafond fictif est de 321 heures par an",
        "source": "fact_sheet:F1",
        "verified_by": None,
        "verified_at": None,
    }
    rule.update(overrides)
    return rule


def _file(*rules: dict[str, Any]) -> RulesFile:
    return RulesFile.model_validate({"version": 1, "rules": list(rules)})


SOURCES = {
    "fact_sheet:F1": IndexedSource(
        normalise(SOURCE_TEXT), "Titre F1", "https://example.test/F1", NOW
    )
}


def test_repository_rules_file_is_valid() -> None:
    rules = load_rules_file()
    assert len(rules.rules) >= 20


def test_a_grounded_rule_passes() -> None:
    assert check_rules(_file(_rule()), SOURCES) == []


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"source": "fact_sheet:F9"}, "not in the index"),
        ({"quote": "Le plafond fictif est de 322 heures par an"}, "quote not found"),
        ({"value": "421 heures par an"}, "value states 421"),
        ({"value": "12 lunes", "quote": "soit douze lunes"}, None),
        ({"value": "42 €", "quote": "Il faut payer 42 € ."}, None),
    ],
)
def test_grounding_checks(overrides: dict[str, Any], error: str | None) -> None:
    errors = check_rules(_file(_rule(**overrides)), SOURCES)
    if error is None:
        assert errors == []
    else:
        assert len(errors) == 1 and error in errors[0]


def test_quote_comparison_ignores_spacing_and_apostrophes() -> None:
    sources = {
        "fact_sheet:F1": IndexedSource(
            normalise("l" + chr(0x2019) + "étudiant" + chr(0x00A0) + "peut   travailler"),
            "T",
            "u",
            NOW,
        )
    }
    rule = _rule(value="travailler", quote="l'étudiant peut travailler")
    assert check_rules(_file(rule), sources) == []


@pytest.mark.parametrize(
    "rules",
    [
        [_rule(), _rule()],  # duplicate id
        [_rule(verified_by="maintainer")],  # verified_at missing
        [_rule(topic="weather")],
        [_rule(id="Not Kebab")],
    ],
)
def test_invalid_files_are_rejected(rules: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        _file(*rules)


def _row(**overrides: Any) -> RuleRow:
    values: dict[str, Any] = {
        "id": "r",
        "permit": "cst_etudiant",
        "nationality_scope": "all",
        "topic": "work_limit",
        "label_fr": "L",
        "label_en": "L",
        "value": "v",
        "quote": "q",
        "source_type": "fact_sheet",
        "source_id": "F1",
        "source_title": "T",
        "url": "u",
        "source_checked_at": NOW,
        "verified_at": date(2026, 11, 27),
    }
    values.update(overrides)
    return RuleRow(**values)


@pytest.mark.parametrize(
    ("question", "topics", "permits"),
    [
        (
            "Combien d'heures un étudiant peut-il travailler ?",
            {"work_limit"},
            {"cst_etudiant", "cr_etudiant"},
        ),
        ("What is the fee for the multi-year card?", {"fee"}, {"csp_etudiant", "csp_salarie"}),
        ("Quand demander la carte recherche d'emploi ?", {"deadline"}, {"rece"}),
        ("Quel est le salaire minimum pour une RECE ?", {"salary_threshold"}, {"rece"}),
        ("Quelle gratification pour un stage ?", {"internship"}, {"stage_etudiant"}),
        (
            "Quelle est la rémunération minimale pour la carte bleue européenne ?",
            {"salary_threshold"},
            {"carte_bleue_europeenne"},
        ),
        ("Quel est le seuil de salaire du chercheur ?", {"salary_threshold"}, {"talent_chercheur"}),
        (
            "Quelles ressources pour le regroupement familial ?",
            {"resources", "family_resources"},
            {"regroupement_familial"},
        ),
        (
            "Quel niveau de langue pour la naturalisation ?",
            {"language_requirement"},
            {"naturalisation"},
        ),
        ("Quel est le coût de la carte visiteur ?", {"fee"}, {"visiteur"}),
        (
            "Quelle est la durée du CDD du travailleur temporaire ?",
            {"duration", "contract_duration"},
            {"cst_travailleur_temporaire"},
        ),
        (
            "Un Tunisien peut-il obtenir un titre de séjour de dix ans ?",
            {"residence_requirement"},
            {"cr_tunisien_10_ans", "cr_10_ans"},
        ),
        (
            "Un Marocain salarié peut-il obtenir un titre de dix ans ?",
            {"residence_requirement"},
            {"cr_marocain_10_ans", "cr_10_ans"},
        ),
        (
            "Quel est le coût de la carte de résident de longue durée - UE ?",
            {"fee", "duration"},
            {"cr_ld_ue"},
        ),
        (
            "Quand demander la carte membre de la famille d'un Européen ?",
            {"deadline"},
            {"eu_family"},
        ),
        ("Quelle est la durée de la carte vie privée et familiale ?", {"duration"}, {"vpf"}),
        ("Quelle est la durée de la carte entrepreneur ?", {"duration"}, {"entrepreneur"}),
    ],
)
def test_match(question: str, topics: set[str], permits: set[str]) -> None:
    found = match(question)
    assert topics <= found.topics
    assert permits <= found.permits


def test_selection_needs_the_topic_the_permit_and_the_scope() -> None:
    rows = [
        _row(id="hours"),
        _row(id="fee", topic="fee"),
        _row(id="rece-hours", permit="rece"),
        _row(id="alg-hours", permit="cr_etudiant", nationality_scope="algerian"),
    ]
    found = match("Combien d'heures un étudiant peut-il travailler ?")
    assert [r.id for r in select_rows(rows, found, algerian=False)] == ["hours"]
    assert [r.id for r in select_rows(rows, found, algerian=True)] == ["alg-hours"]
    assert select_rows(rows, match("Bonjour"), algerian=False) == []


def test_a_named_permit_without_a_topic_gets_that_permits_rows() -> None:
    rows = [
        _row(id="talent-pay", permit="talent_salarie_qualifie", topic="salary_threshold"),
        _row(id="talent-length", permit="talent_salarie_qualifie", topic="duration"),
        _row(id="student-hours"),
    ]
    question = "What is the talent card and who can apply after studies?"
    selected = select_rows(rows, match(question), algerian=False, question=question)
    assert [r.id for r in selected] == ["talent-length", "talent-pay"]


def test_a_precise_permit_wins_over_the_generic_student_rows() -> None:
    rows = [
        _row(id="visa-deadline", permit="vls_ts_etudiant", topic="deadline"),
        _row(id="visa-tax", permit="vls_ts_etudiant", topic="fee"),
        _row(id="student-hours"),
    ]
    question = "Je viens d'arriver avec un visa long séjour étudiant : que faire ?"
    selected = select_rows(rows, match(question), algerian=False, question=question)
    assert [r.id for r in selected] == ["visa-deadline", "visa-tax"]


def test_only_student_named_gives_the_student_rows_ranked_by_shared_words() -> None:
    rows = [
        _row(id="a-hours", label_fr="Durée de travail fictive", label_en="Fictive working time"),
        _row(id="b-declare", label_fr="Déclaration fictive de l'emploi", label_en="Declaration"),
    ]
    question = "Un étudiant doit-il déclarer son emploi ?"
    selected = select_rows(rows, match(question), algerian=False, question=question)
    assert [r.id for r in selected] == ["b-declare", "a-hours"]


def test_a_cross_permit_topic_falls_back_to_every_permits_rows() -> None:
    rows = [
        _row(id="rece-pay", permit="rece", topic="salary_threshold"),
        _row(id="talent-pay", permit="talent_salarie_qualifie", topic="salary_threshold"),
        _row(id="student-hours"),
    ]
    question = "Is there a minimum salary to change from student to employee status?"
    selected = select_rows(rows, match(question), algerian=False, question=question)
    assert {r.id for r in selected} == {"rece-pay", "talent-pay"}


def test_a_non_cross_permit_topic_does_not_fall_back() -> None:
    rows = [_row(id="rece-deadline", permit="rece", topic="deadline")]
    question = "Quand demander la carte talent ?"
    assert select_rows(rows, match(question), algerian=False, question=question) == []


def test_terms_are_accent_free_prefixes_of_long_words() -> None:
    assert terms("Renouvellement d'un titre étudiant") == {"renou", "titre", "etudi"}


def test_resolve_scope_prefers_the_regime_and_falls_back_to_legacy() -> None:
    assert resolve_scope(False, "tunisian") == "tunisian"
    assert resolve_scope(True, "eu_eea") == "eu_eea"
    assert resolve_scope(True, None) == "algerian"
    assert resolve_scope(False, None) == "all"
    # An unknown scope value never breaks the lookup: legacy resolution wins.
    assert resolve_scope(False, "martian") == "all"
    assert resolve_scope(True, "martian") == "algerian"


@pytest.mark.parametrize("scope", ["tunisian", "moroccan"])
def test_partial_regimes_union_rows_with_regime_rows_ranked_first(scope: str) -> None:
    """Tunisia 1988 and Morocco 1987 govern partially: the agreement's rows and the general
    rows both apply, with the regime-specific ones presented first."""
    rows = [
        _row(
            id="general-10y",
            permit="cr_tunisien_10_ans",
            topic="residence_requirement",
        ),
        _row(
            id="regime-10y",
            permit="cr_tunisien_10_ans",
            topic="residence_requirement",
            nationality_scope=scope,
        ),
    ]
    question = "Un ressortissant peut-il obtenir un titre de séjour de dix ans ?"
    selected = select_rows(rows, match(question), algerian=False, nationality_scope=scope)
    assert [r.id for r in selected] == ["regime-10y", "general-10y"]
    # The general regime still sees only the general row.
    general = select_rows(rows, match(question), algerian=False, nationality_scope="all")
    assert [r.id for r in general] == ["general-10y"]


def test_algerian_scope_stays_exclusive_with_the_regime_argument() -> None:
    rows = [
        _row(id="general-hours"),
        _row(id="alg-hours", nationality_scope="algerian"),
    ]
    found = match("Combien d'heures un étudiant peut-il travailler ?")
    by_flag = select_rows(rows, found, algerian=True)
    by_scope = select_rows(rows, found, algerian=False, nationality_scope="algerian")
    assert [r.id for r in by_flag] == [r.id for r in by_scope] == ["alg-hours"]


def test_eu_eea_scope_never_shows_general_ceseda_rows() -> None:
    """Free movement governs EU/EEA/Swiss nationals: only eu_eea rows are selected, and a
    match with no eu_eea row returns nothing rather than a non-EU CESEDA rule."""
    rows = [
        _row(id="general-deadline", topic="deadline"),
        _row(
            id="eu-deadline",
            permit="eu_family",
            topic="deadline",
            nationality_scope="eu_eea",
        ),
    ]
    question = "Quel est le délai pour demander une carte de séjour ?"
    selected = select_rows(rows, match(question), algerian=False, nationality_scope="eu_eea")
    assert [r.id for r in selected] == ["eu-deadline"]
    no_match = select_rows(
        [_row(id="general-hours")], match(question), algerian=False, nationality_scope="eu_eea"
    )
    assert no_match == []
    # Without the scope argument the same question gets the general row (legacy behaviour).
    legacy = select_rows(rows, match(question), algerian=False)
    assert [r.id for r in legacy] == ["general-deadline"]


def test_scoped_lookup_passes_the_scope_and_falls_back_for_legacy_tools() -> None:
    class ScopedRules:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool, str | None]] = []

        def lookup(
            self, question: str, algerian: bool, *, nationality_scope: str | None = None
        ) -> list[RuleRow]:
            self.calls.append((question, algerian, nationality_scope))
            return [_row()]

    class LegacyRules:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool]] = []

        def lookup(self, question: str, algerian: bool) -> list[RuleRow]:
            self.calls.append((question, algerian))
            return [_row(id="legacy")]

    scoped = ScopedRules()
    assert [r.id for r in scoped_lookup(scoped, "q", False, "tunisian")] == ["r"]  # type: ignore[arg-type]
    assert scoped.calls == [("q", False, "tunisian")]
    legacy = LegacyRules()
    assert [r.id for r in scoped_lookup(legacy, "q", True, "algerian")] == ["legacy"]  # type: ignore[arg-type]
    assert legacy.calls == [("q", True)]


@pytest.mark.db
def test_sync_loads_checked_rows_and_the_tool_reads_only_verified_ones(
    migrated_engine: Engine,
) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add(
            Chunk(
                id="fact_sheet:F1:0",
                source_type="fact_sheet",
                source_id="F1",
                chunk_index=0,
                title="Titre F1",
                url="https://example.test/F1",
                text=SOURCE_TEXT,
                lang="fr",
                fetched_at=NOW,
                content_hash="h",
            )
        )
    rules = _file(
        _rule(),
        _rule(id="fictive-hours-2", verified_by="maintainer", verified_at="2026-11-27"),
    )
    with Session(migrated_engine) as session, session.begin():
        assert sync_rules(session, rules, NOW) == (2, [])
    with Session(migrated_engine) as session:
        stored = session.execute(select(Rule).order_by(Rule.id)).scalars().all()
        assert [(r.id, r.url, r.source_title) for r in stored] == [
            ("fictive-hours", "https://example.test/F1", "Titre F1"),
            ("fictive-hours-2", "https://example.test/F1", "Titre F1"),
        ]
    question = "Combien d'heures un étudiant peut-il travailler ?"
    assert [r.id for r in RulesTool(migrated_engine).lookup(question, False)] == ["fictive-hours-2"]
    drafts = RulesTool(migrated_engine, include_unverified=True).lookup(question, False)
    assert [r.id for r in drafts] == ["fictive-hours", "fictive-hours-2"]
    # A failing row: nothing is written, the previous table stays.
    with Session(migrated_engine) as session, session.begin():
        loaded, errors = sync_rules(session, _file(_rule(value="999 heures")), NOW)
        assert loaded == 0 and errors
    with Session(migrated_engine) as session:
        assert len(session.execute(select(Rule)).scalars().all()) == 2


@pytest.mark.parametrize(
    ("question", "topics"),
    [
        ("Combien de temps la carte visiteur est-elle valable ?", {"duration"}),
        ("How long is the multi-year residence card valid?", {"duration"}),
        ("Le titre de séjour est valable 12 mois ?", {"duration"}),
        ("For how many years is the student card issued?", {"duration"}),
        ("Faut-il résider en France pour demander la nationalité ?", {"residence_requirement"}),
        (
            "Do I need to live in France before applying for citizenship?",
            {"residence_requirement"},
        ),
        ("Quel salaire minimum pour la carte talent ?", {"salary_threshold"}),
        (
            "What is the SMIC-based salary threshold for the blue card?",
            {"salary_threshold"},
        ),
        ("Combien coûte le timbre fiscal ?", {"fee"}),
        ("How much does the residence permit cost?", {"fee"}),
        ("Quand dois-je faire la demande avant la fin ?", {"deadline"}),
        ("By when should I apply before my permit expires?", {"deadline"}),
        ("Un étudiant peut-il travailler à mi-temps ?", {"work_limit"}),
        ("Can a student work part-time for 20 hours a week?", {"work_limit"}),
    ],
)
def test_bilingual_topic_matching(question: str, topics: set[str]) -> None:
    assert topics <= match(question).topics


@pytest.mark.parametrize(
    ("scope", "allowed"),
    [
        ("all", ("all",)),
        ("algerian", ("algerian",)),
        ("tunisian", ("tunisian", "all")),
        ("moroccan", ("moroccan", "all")),
        ("eu_eea", ("eu_eea",)),
        ("general_legacy", ("all",)),
    ],
)
def test_allowed_scopes_mirror_the_scoped_rows_doctrine(
    scope: str, allowed: tuple[str, ...]
) -> None:
    """The SQL prefilter doctrine equals `_scoped_rows` for every regime, including the
    legacy fallback (unknown/unindexed scope resolved to `all` or `algerian`)."""
    resolved = resolve_scope(False, None if scope == "general_legacy" else scope)
    assert _allowed_scopes(resolved) == allowed


def test_scope_selectivity_across_the_six_regimes() -> None:
    """General, Algerian, Tunisian, Moroccan, EU/EEA and an unindexed bilateral national
    each see exactly the rows their regime doctrine allows, nothing more."""
    rows = [
        _row(id="gen", topic="duration"),
        _row(id="alg", topic="duration", nationality_scope="algerian"),
        _row(id="tn", topic="duration", nationality_scope="tunisian"),
        _row(id="ma", topic="duration", nationality_scope="moroccan"),
        _row(id="eu", topic="duration", nationality_scope="eu_eea"),
    ]
    question = "Quelle est la durée du titre de séjour ?"
    found = match(question)
    cases = {
        "general": (False, None, ["gen"]),
        "algerian_1968": (True, None, ["alg"]),
        "tunisian_1988": (False, "tunisian", ["tn", "gen"]),
        "moroccan_1987": (False, "moroccan", ["ma", "gen"]),
        "eu_eea_swiss": (False, "eu_eea", ["eu"]),
        "unindexed_bilateral": (False, "senegal", ["gen"]),
    }
    for regime, (algerian, scope, expected) in cases.items():
        selected = select_rows(rows, found, algerian, question, nationality_scope=scope)
        assert [r.id for r in selected] == expected, regime


@pytest.mark.db
def test_lookup_sql_prefilter_has_parity_with_the_python_doctrine(migrated_engine: Engine) -> None:
    """The SQL `WHERE` prefilter in `RulesTool.lookup` selects exactly the rows the
    in-Python `_scoped_rows` doctrine keeps, for every regime scope."""
    with Session(migrated_engine) as session, session.begin():
        for scope in ("all", "algerian", "tunisian", "moroccan", "eu_eea"):
            session.add(
                Rule(
                    id=f"dur-{scope}",
                    permit="cst_etudiant",
                    nationality_scope=scope,
                    topic="duration",
                    stage="renewing",
                    label_fr="Durée fictive",
                    label_en="Fictive duration",
                    value="1 an fictif",
                    quote="valable un an fictif",
                    source_type="fact_sheet",
                    source_id="F1",
                    source_title="Titre F1",
                    url="https://example.test/F1",
                    source_checked_at=NOW,
                    verified_by="maintainer",
                    verified_at=date(2026, 11, 27),
                    loaded_at=NOW,
                )
            )
    with Session(migrated_engine) as session:
        every = session.execute(select(Rule).order_by(Rule.id)).scalars().all()
        rows = [
            RuleRow(
                id=r.id,
                permit=r.permit,
                nationality_scope=r.nationality_scope,
                topic=r.topic,
                label_fr=r.label_fr,
                label_en=r.label_en,
                value=r.value,
                quote=r.quote,
                source_type=r.source_type,
                source_id=r.source_id,
                source_title=r.source_title,
                url=r.url,
                source_checked_at=r.source_checked_at,
                verified_at=r.verified_at,
            )
            for r in every
        ]
    question = "Quelle est la durée du titre de séjour étudiant ?"
    found = match(question)
    cases = [
        (False, None),
        (True, None),
        (False, "algerian"),
        (False, "tunisian"),
        (False, "moroccan"),
        (False, "eu_eea"),
    ]
    tool = RulesTool(migrated_engine)
    for algerian, nat_scope in cases:
        sql = tool.lookup(question, algerian, nationality_scope=nat_scope)
        python = select_rows(rows, found, algerian, question, nationality_scope=nat_scope)
        assert [r.id for r in sql] == [r.id for r in python], (algerian, nat_scope)
    assert [r.id for r in tool.lookup(question, False, nationality_scope="tunisian")] == [
        "dur-tunisian",
        "dur-all",
    ]
    assert [r.id for r in tool.lookup(question, False, nationality_scope="eu_eea")] == [
        "dur-eu_eea"
    ]


def test_stage_locked_topics_fire_only_on_their_own_stage() -> None:
    rows = [
        _row(id="decl-working", topic="deadline", stage="working"),
        _row(id="decl-joboffer", topic="deadline", stage="job_offer"),
    ]
    question = "un étudiant veut être embauché, quel délai avant l'embauche ?"
    found = match(question)
    assert [r.id for r in select_rows(rows, found, False, question, stage="job_offer")] == [
        "decl-joboffer"
    ]
    assert [r.id for r in select_rows(rows, found, False, question, stage="working")] == [
        "decl-working"
    ]
    assert select_rows(rows, found, False, question, stage="renewing") == []
    # No stage known: legacy behaviour, both rows stay.
    both = select_rows(rows, found, False, question)
    assert {r.id for r in both} == {"decl-working", "decl-joboffer"}


def test_cross_stage_topics_survive_any_stage_and_rank_the_matching_stage_first() -> None:
    rows = [
        _row(id="fee-renewing", topic="fee", stage="renewing"),
        _row(id="fee-joboffer", topic="fee", stage="job_offer"),
    ]
    question = "combien coûte le titre ?"
    found = match(question)
    selected = select_rows(rows, found, False, question, stage="job_offer")
    assert [r.id for r in selected] == ["fee-joboffer", "fee-renewing"]
    assert len(select_rows(rows, found, False, question, stage="renewing")) == 2


def test_scoped_lookup_forwards_the_stage_and_falls_back_for_older_tools() -> None:
    class StageRules:
        def __init__(self) -> None:
            self.calls: list[tuple[str | None, str | None]] = []

        def lookup(
            self,
            question: str,
            algerian: bool,
            *,
            nationality_scope: str | None = None,
            stage: str | None = None,
        ) -> list[RuleRow]:
            self.calls.append((nationality_scope, stage))
            return [_row()]

    class ScopeOnlyRules:
        def lookup(
            self, question: str, algerian: bool, *, nationality_scope: str | None = None
        ) -> list[RuleRow]:
            return [_row(id="scope-only")]

    class LegacyRules:
        def lookup(self, question: str, algerian: bool) -> list[RuleRow]:
            return [_row(id="legacy")]

    stage_rules = StageRules()
    assert [r.id for r in scoped_lookup(stage_rules, "q", False, "all", stage="job_offer")] == ["r"]
    assert stage_rules.calls == [("all", "job_offer")]
    scope_only = scoped_lookup(ScopeOnlyRules(), "q", False, "all", stage="job_offer")  # type: ignore[arg-type]
    assert [r.id for r in scope_only] == ["scope-only"]
    legacy = scoped_lookup(LegacyRules(), "q", False, "all", stage="job_offer")  # type: ignore[arg-type]
    assert [r.id for r in legacy] == ["legacy"]


def test_localize_rule_value_translates_french_phrases_and_keeps_figures() -> None:
    from rag.rules import localize_rule_value

    assert (
        localize_rule_value("100 € (droit de timbre de 50 € + taxe de 50 €)", "en")
        == "100 € (50 € stamp duty + 50 € tax)"
    )
    assert localize_rule_value("au minimum 891,8 € par mois", "en") == "at least 891,8 € per month"
    assert (
        localize_rule_value("250 € (taxe de 200 € + droit de timbre de 50 €)", "en")
        == "250 € (200 € tax + 50 € stamp duty)"
    )
    # French stays verbatim.
    assert localize_rule_value("au minimum 891,8 € par mois", "fr") == "au minimum 891,8 € par mois"


def test_value_en_grounding_checks() -> None:
    """`value_en` is checked with the same figure-in-quote gate as `value` (AGENTS.md rule 6)."""
    ok = _rule(value_en="up to 321 hours per year")
    assert check_rules(_file(ok), SOURCES) == []

    word_ok = _rule(value="12 lunes", value_en="twelve moons", quote="soit douze lunes")
    assert check_rules(_file(word_ok), SOURCES) == []

    bad_digit = _rule(value_en="up to 999 hours per year")
    errs = check_rules(_file(bad_digit), SOURCES)
    assert len(errs) == 1 and "value_en states 999" in errs[0]

    bad_word = _rule(value_en="up to seven hours per year")
    errs_word = check_rules(_file(bad_word), SOURCES)
    assert len(errs_word) == 1 and "value_en states 7" in errs_word[0]


def test_rule_row_display_value_prefers_value_en_in_english() -> None:
    row = _row(value="100 € par an", value_en="€100 per year")
    assert row.display_value("fr") == "100 € par an"
    assert row.display_value("en") == "€100 per year"
    # Legacy row without value_en still falls back to regex localisation.
    legacy = _row(value="au minimum 891,8 € par mois", value_en=None)
    assert legacy.display_value("en") == "at least 891,8 € per month"


def test_repository_rules_all_have_clean_english_values() -> None:
    import re

    fr_leak = re.compile(
        r"\b(par mois|par an|droit de timbre|timbres fiscaux|valable|au moins|"
        r"au minimum|au maximum|rémunération|durée|marié|ressortissant|préfecture|séjour)\b",
        re.IGNORECASE,
    )
    rules = load_rules_file().rules
    assert len(rules) >= 85
    for r in rules:
        assert r.value_en is not None and r.value_en.strip(), f"{r.id} missing value_en"
        assert not fr_leak.search(r.value_en), f"{r.id} leaked French in value_en: {r.value_en}"


def test_match_covers_eu_citizen_and_b2_and_marriage_rules() -> None:
    eu = match("Does an EU citizen need a residence card after 5 years of permanent residence?")
    assert "eu_citizen" in eu.permits
    assert "residence_requirement" in eu.topics

    b2 = match("Do I need B2 French level for naturalisation?")
    assert "naturalisation" in b2.permits
    assert "language_requirement" in b2.topics

    married = match("How long must I be married to a French spouse for citizenship?")
    assert "naturalisation" in married.permits
    assert "residence_requirement" in married.topics
