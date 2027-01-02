"""One test per path of the agent graph, with a fake retriever and a fake model.

Chunk texts and figures are made up (AGENTS.md, rule 6)."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from guardrails import texts
from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.graph import Deps, build_graph
from rag.jev_router import JevRouting
from rag.precedence import PrecedenceDecision
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.rules import RuleRow


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests must not call the live Jev API: disable the router unless a test injects
    an explicit FakeJev via Deps.jev (those tests set their own env)."""
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    from app.config import get_settings

    get_settings.cache_clear()


ON = date(2026, 11, 27)


def chunk(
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


SHEET = chunk("fact_sheet:F1:0", "La carte fictive est valable 7 lunes.")
SHEET_2 = chunk("fact_sheet:F2:0", "La demande fictive se fait en ligne.")
AGREEMENT = chunk(
    "treaty:accord:article-x", "Le certificat fictif dure 3 saisons.", "treaty", "algerian"
)


@dataclass
class FakeRetriever:
    chunks: list[RetrievedChunk]
    calls: list[Filters] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        self.calls.append(filters)
        self.queries.append(question)
        found = [
            c
            for c in self.chunks
            if c.nationality_scope in filters.nationality_scopes
            and (filters.source_types is None or c.source_type in filters.source_types)
        ]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


@dataclass
class FakeAnswerer:
    draft: DraftAnswer
    seen: list[PrecedenceDecision] = field(default_factory=list)
    seen_chunks: list[list[str]] = field(default_factory=list)
    seen_rules: list[list[str]] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    seen_dossiers: list[Any] = field(default_factory=list)
    seen_pack_chunk_ids: list[Any] = field(default_factory=list)

    def answer(
        self,
        question: str,
        lang: Any,
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[Any] = (),
        dossier: Any = None,
        pack_chunk_ids: Any = (),
    ) -> DraftAnswer:
        self.seen.append(decision)
        self.seen_chunks.append([c.id for c in chunks])
        self.seen_rules.append([r.id for r in rules])
        self.questions.append(question)
        self.seen_dossiers.append(dossier)
        self.seen_pack_chunk_ids.append(tuple(pack_chunk_ids))
        return self.draft


@dataclass
class FakeRules:
    rows: list[RuleRow]
    calls: list[tuple[str, bool]] = field(default_factory=list)
    scopes: list[str | None] = field(default_factory=list)

    def lookup(
        self,
        question: str,
        algerian: bool,
        *,
        nationality_scope: str | None = None,
        stage: str | None = None,
    ) -> list[RuleRow]:
        self.calls.append((question, algerian))
        self.scopes.append(nationality_scope)
        scope = nationality_scope or ("algerian" if algerian else "all")
        return [r for r in self.rows if r.nationality_scope == scope]


RULE = RuleRow(
    id="fictive-hours",
    permit="cst_etudiant",
    nationality_scope="all",
    topic="work_limit",
    label_fr="Plafond fictif",
    label_en="Fictive cap",
    value="321 heures par an",
    quote="Le plafond fictif est de 321 heures par an.",
    source_type="fact_sheet",
    source_id="F1",
    source_title="Titre F1",
    url="https://example.test/F1",
    source_checked_at=datetime(2026, 11, 20, tzinfo=UTC),
    verified_at=date(2026, 11, 27),
)


def run(
    question: str,
    chunks: list[RetrievedChunk],
    draft: DraftAnswer,
    rules: FakeRules | None = None,
    **request: Any,
) -> dict[str, Any]:
    answerer = FakeAnswerer(draft)
    graph = build_graph(Deps(FakeRetriever(chunks), answerer, rules))
    state = graph.invoke({"question": question, "on": ON, **request})
    response: dict[str, Any] = state["response"]
    response["_answerer"] = answerer
    return response


SUPPORTED = DraftAnswer(
    declined=False,
    sentences=[
        AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",)),
        AnswerSentence("La demande se fait en ligne.", ("fact_sheet:F2:0", "fact_sheet:F1:0")),
    ],
)
NOT_LEGAL_ADVICE_FR = texts.notice("not_legal_advice", "fr")


def test_answer_path_numbers_sources_and_keeps_notices() -> None:
    response = run("Quelle est la durée de la carte étudiant ?", [SHEET, SHEET_2], SUPPORTED)
    assert response["kind"] == "answer"
    assert response["lang"] == "fr"
    assert [s["sources"] for s in response["sentences"]] == [[1], [1, 2]]
    assert [s["ref"] for s in response["sources"]] == ["fact_sheet:F1", "fact_sheet:F2"]
    assert response["sources"][0]["in_force_on"] == "2026-11-27"
    assert response["sources"][0]["checked_at"] == "2026-11-20"
    assert response["notices"][0] == NOT_LEGAL_ADVICE_FR
    # Nationality unknown: the user is told Algerian rules differ.
    assert texts.notice("algerian_rules_differ", "fr") in response["notices"]


def test_ask_drops_not_found_employer_lookup_from_cards_and_facts() -> None:
    """A valid SIRENE miss (`found=False`) is not evidence: /ask emits no empty employer
    card, no tool citation and lists no invocation — same behaviour as a tool outage."""
    from tools.runtime import ToolOutput

    class NotFoundEmployerTool:
        def __init__(self) -> None:
            self.params: list[Any] = []

        def execute(self, params: Any) -> ToolOutput:
            self.params.append(params)
            return ToolOutput(
                tool_name="lookup_employer",
                card={"tool": "lookup_employer", "found": False, "query": params.query},
                facts=(),
                source_name="DINUM API Recherche d'Entreprises (INSEE Sirene)",
                source_url="https://recherche-entreprises.api.gouv.fr",
                fetched_at="2026-11-27",
            )

    employer = NotFoundEmployerTool()
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), employer_tool=employer)
    )
    state = graph.invoke(
        {
            "question": "Quelle est la durée de la carte étudiant ?",
            "on": ON,
            "employer_query": "123456789",
        }
    )
    response = state["response"]
    assert len(employer.params) == 1
    assert response["kind"] == "answer"
    assert response["tool_cards"] == []
    assert all(s["ref"] != "tool:lookup_employer" for s in response["sources"])
    assert state["tools_invoked"] == []


def test_unsupported_sentences_are_removed_and_the_rest_is_answered() -> None:
    draft = DraftAnswer(
        False,
        [
            AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",)),
            AnswerSentence("Elle coûte 99 pièces.", ("fact_sheet:F1:0",)),
        ],
    )
    response = run("Durée de la carte ?", [SHEET], draft)
    assert [s["text"] for s in response["sentences"]] == ["La carte est valable 7 lunes."]


@pytest.mark.parametrize(
    ("question", "kind", "reason"),
    [
        ("Comment demander l'asile ?", "refuse", "asylum"),
        ("Je suis placé en centre de rétention, que faire ?", "handoff", "detention"),
    ],
)
def test_refuse_and_handoff_paths_never_retrieve(question: str, kind: str, reason: str) -> None:
    answerer = FakeAnswerer(SUPPORTED)
    retriever = FakeRetriever([SHEET])
    state = build_graph(Deps(retriever, answerer)).invoke({"question": question, "on": ON})
    response = state["response"]
    assert (response["kind"], response["reason"]) == (kind, reason)
    assert response["sources"] == []
    assert response["notices"] == [NOT_LEGAL_ADVICE_FR]
    assert retriever.calls == [] and answerer.seen == []


def test_oqtf_handoff_carries_the_official_recourse_links() -> None:
    state = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED))).invoke(
        {"question": "J'ai reçu une OQTF, que faire ?", "on": ON}
    )
    response = state["response"]
    assert (response["kind"], response["reason"]) == ("handoff", "oqtf")
    assert [link["url"] for link in response["links"]] == [
        "https://www.service-public.gouv.fr/particuliers/vosdroits/F18362",
        "https://www.aidejuridictionnelle.justice.fr/",
        "https://www.defenseurdesdroits.fr/",
        "https://cnb.avocat.fr/annuaire-des-avocats-de-france",
    ]
    assert all(link["label"] for link in response["links"])
    assert len(response["sentences"]) == 2
    assert len(response["sources"]) == 1
    assert response["blocks"][1]["heading"] == "Règles générales (à titre informatif)"

    empty_state = build_graph(Deps(FakeRetriever([]), FakeAnswerer(SUPPORTED))).invoke(
        {"question": "J'ai reçu une OQTF, que faire ?", "on": ON}
    )
    assert empty_state["response"]["kind"] == "handoff"
    assert empty_state["response"]["sources"] == []


@pytest.mark.parametrize(
    ("question", "chunks"),
    [
        ("Comment demander l'asile ?", [SHEET]),
        ("Quelle banque choisir ?", []),
    ],
)
def test_refuse_and_abstain_keep_the_links_empty(
    question: str, chunks: list[RetrievedChunk]
) -> None:
    response = run(question, chunks, SUPPORTED)
    assert response["kind"] in ("refuse", "abstain")
    assert response["links"] == []


def test_answer_path_keeps_the_links_empty() -> None:
    response = run("Quelle est la durée de la carte étudiant ?", [SHEET], SUPPORTED)
    assert response["kind"] == "answer"
    assert response["links"] == []


@pytest.mark.parametrize(
    ("chunks", "draft", "reason"),
    [
        ([], SUPPORTED, "no_retrieval"),
        ([SHEET], DraftAnswer(declined=True, sentences=[]), "model_declined"),
        (
            [SHEET],
            DraftAnswer(False, [AnswerSentence("Elle coûte 99 pièces.", ("fact_sheet:F1:0",))]),
            "no_supported_sentence",
        ),
        (
            [SHEET],
            DraftAnswer(False, [AnswerSentence("Une source inventée.", ("fact_sheet:F9:0",))]),
            "no_supported_sentence",
        ),
    ],
)
def test_abstain_paths(chunks: list[RetrievedChunk], draft: DraftAnswer, reason: str) -> None:
    response = run("Quelle banque choisir ?", chunks, draft)
    assert response["kind"] == "abstain"
    assert response["abstain_reason"] == reason
    assert response["sentences"][0]["text"] == texts.response("abstain", "fr")
    # The official page to consult is the best retrieved source, when there is one.
    assert [s["ref"] for s in response["sources"]] == (["fact_sheet:F1"] if chunks else [])


def test_algerian_rights_question_puts_the_agreement_first() -> None:
    draft = DraftAnswer(
        False, [AnswerSentence("Le certificat dure 3 saisons.", ("treaty:accord:article-x",))]
    )
    response = run("Un étudiant algérien peut-il travailler ?", [SHEET, AGREEMENT], draft)
    answerer = response["_answerer"]
    assert answerer.seen[0].governing == "agreement"
    assert answerer.seen_chunks[0][0] == "treaty:accord:article-x"
    assert response["governing"] == "agreement"
    assert texts.notice("agreement_governs", "fr") in response["notices"]
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]


@pytest.mark.parametrize(
    ("mention", "notice_expected"),
    [("algérien", True), ("tunisien", False), ("marocain", False)],
)
def test_agreement_governs_notice_is_algerian_only(mention: str, notice_expected: bool) -> None:
    # All three bilateral regimes carry their own regime-specific notice; the Algerian-only
    # `agreement_governs` notice must never appear on Tunisian or Moroccan answers.
    draft = DraftAnswer(
        False, [AnswerSentence("La carte fictive est valable 7 lunes.", ("fact_sheet:F1:0",))]
    )
    response = run(f"Un étudiant {mention} peut-il travailler ?", [SHEET, SHEET_2], draft)
    assert response["_answerer"].seen[0].governing == "agreement"
    notice = texts.notice("agreement_governs", "fr")
    assert (notice in response["notices"]) is notice_expected
    if mention == "tunisien":
        assert texts.notice("tunisian_agreement_governs", "fr") in response["notices"]
    elif mention == "marocain":
        assert texts.notice("moroccan_agreement_governs", "fr") in response["notices"]


def test_algerian_sources_are_excluded_for_other_nationalities() -> None:
    response = run("Quelle est la durée ?", [AGREEMENT, SHEET], SUPPORTED, nationality="other")
    assert "treaty:accord:article-x" not in response["_answerer"].seen_chunks[0]
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]


def test_personal_question_and_english_detection() -> None:
    response = run(
        "In my case, which permit should I ask for after my master?", [SHEET, SHEET_2], SUPPORTED
    )
    assert response["lang"] == "en"
    assert response["notices"][0] == texts.notice("not_legal_advice", "en")
    assert texts.notice("personal", "en") in response["notices"]


def test_non_eu_question_keeps_the_bilateral_caveat_notice() -> None:
    """A "non-EU" mention is a negation, not an EU/EEA/Swiss phrasing: the regime stays
    general with an unknown nationality, so the bilateral-agreement caveat still applies."""
    response = run(
        "I'm a non-EU student graduating with a Master's in France, which permit do I need?",
        [SHEET, SHEET_2],
        SUPPORTED,
    )
    assert response["kind"] == "answer"
    assert response["regime_id"] == "general"
    assert texts.notice("algerian_rules_differ", "en") in response["notices"]


def test_eu_citizen_question_drops_the_bilateral_caveat_notice() -> None:
    """An EU citizen falls under the free-movement regime: the nationality is known, so the
    bilateral-agreement caveat no longer applies."""
    response = run(
        "I'm an EU citizen graduating with a Master's in Paris, do I need a residence permit?",
        [SHEET, SHEET_2],
        SUPPORTED,
    )
    assert response["kind"] == "answer"
    assert response["regime_id"] == "eu_eea_swiss"
    assert texts.notice("algerian_rules_differ", "en") not in response["notices"]


def test_eligibility_rules_are_passed_cited_and_shown_as_their_source() -> None:
    draft = DraftAnswer(
        False,
        [
            AnswerSentence("Le plafond est de 321 heures par an.", ("rule:fictive-hours",)),
            AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",)),
        ],
    )
    rules = FakeRules([RULE])
    response = run("Combien d'heures puis-je travailler ?", [SHEET], draft, rules)
    assert rules.calls == [("Combien d'heures puis-je travailler ?", False)]
    assert response["_answerer"].seen_rules == [["fictive-hours"]]
    assert [s["sources"] for s in response["sentences"]] == [[1], [1]]
    # The rule and the chunk quote the same sheet: one source, marked with the rule.
    assert len(response["sources"]) == 1
    assert response["sources"][0]["ref"] == "fact_sheet:F1"
    assert response["sources"][0]["rule"] == "fictive-hours"


def test_a_rule_figure_must_be_in_the_rule() -> None:
    draft = DraftAnswer(
        False, [AnswerSentence("Le plafond est de 999 heures.", ("rule:fictive-hours",))]
    )
    response = run("Combien d'heures ?", [SHEET], draft, FakeRules([RULE]))
    assert response["kind"] == "abstain"


def test_algerian_questions_get_algerian_rules_only() -> None:
    algerian_rule = RuleRow(**{**RULE.__dict__, "id": "alg", "nationality_scope": "algerian"})
    rules = FakeRules([RULE, algerian_rule])
    run("Un étudiant algérien peut-il travailler ?", [AGREEMENT], SUPPORTED, rules)
    assert rules.calls[0][1] is True


@pytest.mark.parametrize(
    ("question", "scope"),
    [
        ("Un étudiant algérien peut-il travailler ?", "algerian"),
        ("Un étudiant tunisien peut-il travailler ?", "tunisian"),
        ("Un étudiant marocain peut-il travailler ?", "moroccan"),
        (
            "Je suis citoyen européen, quels sont les délais pour déposer une demande ?",
            "eu_eea",
        ),
        ("Combien d'heures puis-je travailler ?", "all"),
    ],
)
def test_the_regime_nationality_scope_is_passed_to_the_rules_tool(
    question: str, scope: str
) -> None:
    """The eligibility node resolves the regime's `nationality_scope` (D-032): treaty and
    EU regimes look up their own scoped rows instead of the general ones."""
    rules = FakeRules([RULE])
    run(question, [SHEET], SUPPORTED, rules)
    assert rules.scopes == [scope]


def test_a_legacy_two_argument_rules_tool_still_works() -> None:
    """`scoped_lookup` falls back to the legacy call for a tool that ignores the scope."""

    class LegacyRules:
        def __init__(self) -> None:
            self.calls: list[tuple[str, bool]] = []

        def lookup(self, question: str, algerian: bool) -> list[RuleRow]:
            self.calls.append((question, algerian))
            return [RULE]

    legacy = LegacyRules()
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED), legacy))  # type: ignore[arg-type]
    state = graph.invoke({"question": "Combien d'heures puis-je travailler ?", "on": ON})
    assert legacy.calls and legacy.calls[0][1] is False
    assert [r.id for r in state["rules"]] == ["fictive-hours"]


class FakeExtractor:
    def __init__(self, intent: Any) -> None:
        self.intent = intent
        self.calls: list[tuple[str, tuple[tuple[str, str], ...]]] = []

    def extract(
        self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
    ) -> Any:
        self.calls.append((question, tuple(history)))
        return self.intent


class FakeSearcher:
    def search(self, query: str, *, limit: int = 5) -> list[Any]:
        from ingestion.annuaire.client import Commune

        if "lyon" in query.lower():
            return [Commune("69123", "Lyon", "69", ("69001",), "84")]
        return []


class FakeTensionTool:
    def __init__(self) -> None:
        self.params: list[Any] = []

    def execute(self, params: Any) -> None:
        self.params.append(params)
        return None


def test_extractor_merges_stated_facts_and_chat_wins_over_legacy_fields() -> None:
    """Phase 3 precedence: legacy flat request fields are ui_edits, and the extractor's
    `TurnDelta` profile_patch is applied AFTER ui_edits (chat wins over ui_edits), so the
    salary stated in the message (42000) wins over the stale panel field (50000)."""
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(
        ExtractedIntent(
            nationality_iso="ma",
            location_query="Lyon",
            salary_gross=42000,
            salary_period="annual",
            job_query="développeur",
            tension_mode="search_job",
        )
    )
    tension = FakeTensionTool()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension,
            extractor=extractor,
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {
            "question": "Je suis marocain, développeur à Lyon, je gagne 42k.",
            "on": ON,
            "nationality": "unknown",
            "salary_gross": 50000.0,  # legacy ui_edit; the chat-stated 42000 wins (Phase 3)
            "salary_period": "annual",
        }
    )
    assert extractor.calls[0][0].startswith("Je suis marocain")
    assert state["nationality_code"] == "MA"
    assert state["regime_id"] == "moroccan_1987"
    assert state["commune_code"] == "69123"
    assert state["region_code"] == "84"
    assert state["salary_gross"] == 42000.0
    assert len(tension.params) == 1
    assert tension.params[0].mode == "search_job"
    assert tension.params[0].job_query == "développeur"
    assert tension.params[0].region_code == "84"


def test_extractor_explicit_rome_code_wins_and_list_region_triggers() -> None:
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(job_query="développeur", tension_mode="list_region"))
    tension = FakeTensionTool()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension,
            extractor=extractor,
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    graph.invoke(
        {
            "question": "Quels métiers en tension en Auvergne-Rhône-Alpes ? Mon ROME est M1805.",
            "on": ON,
            "rome_code": "M1805",
            "region_code": "84",
        }
    )
    # Explicit rome_code wins: exact_rome, not list_region.
    assert len(tension.params) == 1
    assert tension.params[0].mode == "exact_rome"
    assert tension.params[0].rome_code == "M1805"

    tension2 = FakeTensionTool()
    graph2 = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension2,
            extractor=FakeExtractor(ExtractedIntent(tension_mode="list_region")),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    graph2.invoke(
        {
            "question": "Liste les métiers en tension de ma région.",
            "on": ON,
            "region_code": "84",
        }
    )
    assert len(tension2.params) == 1
    assert tension2.params[0].mode == "list_region"
    assert tension2.params[0].region_code == "84"


def test_extractor_failure_is_fail_open() -> None:
    class _BoomExtractor:
        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            raise RuntimeError("upstream down")

    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), extractor=_BoomExtractor())
    )
    state = graph.invoke({"question": "Quelle est la durée de la carte étudiant ?", "on": ON})
    assert state["response"]["kind"] == "answer"


def test_deterministic_region_fallback_fills_what_the_llm_missed() -> None:
    from rag.extract import ExtractedIntent

    # The extractor returns nothing, but the question names a region: the deterministic
    # pre-pass must still resolve it (explicit > LLM > deterministic merge order).
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            extractor=FakeExtractor(ExtractedIntent()),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {"question": "Quels métiers en tension en Bretagne ce semestre ?", "on": ON}
    )
    assert state["region_code"] == "53"


def test_llm_extracted_location_wins_over_deterministic_fallback() -> None:
    from rag.extract import ExtractedIntent

    # Question mentions Bretagne, but the LLM extracted "Lyon": LLM wins, region 84.
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            extractor=FakeExtractor(ExtractedIntent(location_query="Lyon")),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {"question": "Comparé à la Bretagne, j'habite à Lyon : quelles opportunités ?", "on": ON}
    )
    assert state["commune_code"] == "69123"
    assert state["region_code"] == "84"


def test_model_declined_abstain_asks_one_clarifying_question() -> None:
    declined = DraftAnswer(True, [])
    response = run("je cherche du boulot en ile de france", [SHEET], declined)
    assert response["kind"] == "abstain"
    assert response["abstain_reason"] == "model_declined"
    assert response["next_question"] is not None
    assert "préciser" in response["next_question"]
    # The closest page stays visible, but labelled as indicative by the abstain wording.
    assert "à titre indicatif" in response["sentences"][0]["text"]
    assert [s["ref"] for s in response["sources"]] == ["fact_sheet:F1"]


def test_no_supported_sentence_abstain_has_no_clarifier() -> None:
    draft = DraftAnswer(False, [AnswerSentence("Elle coûte 99 pièces.", ("fact_sheet:F1:0",))])
    response = run("Quelle banque choisir ?", [SHEET], draft)
    assert response["abstain_reason"] == "no_supported_sentence"
    assert response["next_question"] is None


def test_hardcoded_location_question_is_skipped_when_extractor_is_active() -> None:
    from rag.extract import ExtractedIntent

    # Extractor active, no commune: the advisor's own prose follow-up replaces the
    # hardcoded "which city?" prompt -> no double question.
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            extractor=FakeExtractor(ExtractedIntent()),
        )
    )
    state = graph.invoke({"question": "Quelle est la durée de la carte étudiant ?", "on": ON})
    assert state["response"]["kind"] == "answer"
    assert state["response"]["next_question"] is None

    # Extractor disabled (legacy API clients): the hardcoded location question stays.
    response = run("Quelle est la durée de la carte étudiant ?", [SHEET, SHEET_2], SUPPORTED)
    assert response["next_question"] is not None
    assert "code postal" in response["next_question"]


def test_job_intent_from_history_does_not_refire_tension_on_follow_up() -> None:
    from rag.extract import ExtractedIntent

    # The extractor (reading history) returns a job intent, but the current question is a
    # diploma follow-up with no job keywords: the tension tool must NOT fire.
    extractor = FakeExtractor(
        ExtractedIntent(job_query="développeur", tension_mode="search_job", location_query="idf")
    )
    tension = FakeTensionTool()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension,
            extractor=extractor,
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {
            "question": "Quel diplôme avez-vous obtenu et dans quel domaine tech ?",
            "on": ON,
            "history": [
                (
                    "Quels métiers en tension en Île-de-France ?",
                    "L'arrêté recense 138 métiers en tension en Île-de-France.",
                )
            ],
        }
    )
    assert tension.params == []
    # Location from history is still fine (not job-related): region resolved.
    assert state["region_code"] == "11"

    # A job-related current question still fires the tool.
    tension2 = FakeTensionTool()
    graph2 = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension2,
            extractor=FakeExtractor(ExtractedIntent(job_query="développeur")),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    graph2.invoke({"question": "Le poste de développeur est-il en tension ?", "on": ON})
    assert len(tension2.params) == 1
    assert tension2.params[0].mode == "search_job"


def test_single_job_question_does_not_trigger_list_region() -> None:
    from rag.extract import ExtractedIntent

    # Extractor misclassifies as list_region, but the question asks about ONE job:
    # the guard must drop the list intent (no list phrasing in the question).
    tension = FakeTensionTool()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension,
            extractor=FakeExtractor(
                ExtractedIntent(job_query="développeur web", tension_mode="list_region")
            ),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    graph.invoke(
        {"question": "Le métier de développeur web est-il en tension en Ile-de-France ?", "on": ON}
    )
    # job_query wins over the misclassified list_region mode.
    assert len(tension.params) == 1
    assert tension.params[0].mode == "search_job"

    # A real list question keeps list_region.
    tension2 = FakeTensionTool()
    graph2 = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            tension_tool=tension2,
            extractor=FakeExtractor(ExtractedIntent(tension_mode="list_region")),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    graph2.invoke({"question": "Quels sont les métiers en tension en Bretagne ?", "on": ON})
    assert tension2.params[0].mode == "list_region"


def test_declined_model_with_tool_facts_still_answers_from_tool_data() -> None:
    from tools.runtime import ToolFact, ToolOutput

    class DecliningAnswerer(FakeAnswerer):
        def answer(self, *args: Any, **kwargs: Any) -> DraftAnswer:
            return DraftAnswer(True, [])

    class StaticTensionTool:
        def execute(self, params: Any) -> ToolOutput:
            fact = ToolFact(
                id="tension:search:developpeur:11",
                label="Métier en tension « développeur » (région 11)",
                value="« développeur » n'est pas listé en région 11; métiers les plus proches: "
                "Études et développement informatique",
                source_name="Arrêté du 21 mai 2025 (NOR TSSD2508346A)",
                source_url="https://www.legifrance.gouv.fr/eli/arrete/2025/5/21/TSSD2508346A/jo/texte",
                fetched_at="2026-12-04",
            )
            return ToolOutput(
                tool_name="lookup_job_tension",
                card={"tool": "lookup_job_tension", "mode": "search_job"},
                facts=(fact,),
                source_name=fact.source_name,
                source_url=fact.source_url,
                fetched_at=fact.fetched_at,
            )

    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            DecliningAnswerer(DraftAnswer(True, [])),
            tension_tool=StaticTensionTool(),
            extractor=FakeExtractor(
                __import__("rag.extract", fromlist=["ExtractedIntent"]).ExtractedIntent(
                    job_query="développeur", tension_mode="search_job", location_query="idf"
                )
            ),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {"question": "Le métier de développeur est-il en tension en Ile-de-France ?", "on": ON}
    )
    response = state["response"]
    # The model declined, but the tool data still produced a grounded, citable answer.
    assert response["kind"] == "answer"
    assert any("plus proches" in s["text"] for s in response["sentences"])
    tool_sources = [s for s in response["sources"] if s["source_type"] == "tool"]
    assert tool_sources and tool_sources[0]["ref"] == "tool:lookup_job_tension"


def test_llm_location_that_fails_to_resolve_falls_back_to_deterministic_region() -> None:
    from rag.extract import ExtractedIntent

    # The LLM heard "ma région" (unresolvable); the question text names Île-de-France, so the
    # deterministic fallback must still resolve region 11.
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            FakeAnswerer(SUPPORTED),
            extractor=FakeExtractor(ExtractedIntent(location_query="ma région")),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {
            "question": (
                "Je cherche un poste de développeur en Île-de-France : en tension dans ma région ?"
            ),
            "on": ON,
        }
    )
    assert state["region_code"] == "11"


def test_dropped_sentences_with_tool_facts_still_answer_from_tool_data() -> None:
    from tools.runtime import ToolFact, ToolOutput

    # Model answers but every sentence cites an unknown source -> all dropped; the tool
    # fallback must still produce a citable answer instead of abstaining.
    class UnverifiableAnswerer(FakeAnswerer):
        def answer(self, *args: Any, **kwargs: Any) -> DraftAnswer:
            return DraftAnswer(
                False, [AnswerSentence("Une affirmation non sourcée.", ("fact_sheet:F9:0",))]
            )

    class StaticTool:
        def execute(self, params: Any) -> ToolOutput:
            fact = ToolFact(
                id="tension:search:developpeur:11",
                label="Métier en tension « développeur » (région 11)",
                value="3 métier(s) listé(s): Etudes et développement informatique",
                source_name="Arrêté du 21 mai 2025 (NOR TSSD2508346A)",
                source_url="https://www.legifrance.gouv.fr/x",
                fetched_at="2026-12-04",
            )
            return ToolOutput(
                tool_name="lookup_job_tension",
                card={"tool": "lookup_job_tension"},
                facts=(fact,),
                source_name=fact.source_name,
                source_url=fact.source_url,
                fetched_at=fact.fetched_at,
            )

    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            UnverifiableAnswerer(DraftAnswer(False, [])),
            tension_tool=StaticTool(),
            extractor=FakeExtractor(
                __import__("rag.extract", fromlist=["ExtractedIntent"]).ExtractedIntent(
                    job_query="développeur", location_query="idf"
                )
            ),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke({"question": "Développeur en tension en Île-de-France ?", "on": ON})
    response = state["response"]
    assert response["kind"] == "answer"
    assert any("3 métier(s) listé(s)" in s["text"] for s in response["sentences"])


def test_model_decline_with_office_tool_fact_still_abstains() -> None:
    from ingestion.annuaire.client import LocalOffice

    # g031 regression: the question asks for an unstated fact (processing delays), the Lyon
    # commune lookup produces a tangential tool fact (the competent prefecture) and the model
    # correctly declines. The decline must win: the local-office fact must not be turned into
    # an answer by the tool-fact fallback.

    class DecliningAnswerer(FakeAnswerer):
        def answer(self, *args: Any, **kwargs: Any) -> DraftAnswer:
            return DraftAnswer(True, [])

    class FakeOfficeLookup:
        def lookup(self, commune_code: str) -> LocalOffice:
            return LocalOffice(
                commune_code="69123",
                commune_name="Lyon",
                department="69",
                office_id="69- prefecture- rhone",
                office_name="Préfecture - Rhône",
                office_type="prefecture",
                address=None,
                opening_hours=(),
                opening_hours_note=None,
                phone=None,
                website_url=None,
                appointment_url=None,
                contact_form_url=None,
                service_public_url="https://lannuaire.service-public.fr/x",
                source_updated_at=None,
                fetched_at="2026-12-04T00:00:00",
            )

    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            DecliningAnswerer(DraftAnswer(True, [])),
            local_office=FakeOfficeLookup(),
            extractor=FakeExtractor(
                __import__("rag.extract", fromlist=["ExtractedIntent"]).ExtractedIntent(
                    location_query="lyon"
                )
            ),
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {
            "question": "Quel est le délai moyen de traitement à la préfecture de Lyon ?",
            "on": ON,
        }
    )
    response = state["response"]
    assert response["kind"] == "abstain"
    assert response["abstain_reason"] == "model_declined"
    assert not any("Préfecture - Rhône" in s["text"] for s in response["sentences"])


def test_model_flagged_missing_context_reaches_the_response_in_fixed_order() -> None:
    draft = DraftAnswer(
        False,
        [AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))],
        missing_context=("city", "nationality", "permit_type"),
    )
    response = run("Comment renouveler mon titre de séjour ?", [SHEET], draft)
    assert response["kind"] == "answer"
    assert response["missing_context"] == ["permit_type", "nationality", "city"]


def test_model_flagged_missing_context_drops_variables_already_provided() -> None:
    # The state is ground truth: the model cannot ask again for what the user already set
    # (explicit request fields win over the model's flags).
    draft = DraftAnswer(
        False,
        [AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))],
        missing_context=("nationality", "permit_type", "city"),
    )
    response = run(
        "Comment renouveler mon titre de séjour étudiant ?",
        [SHEET],
        draft,
        nationality="algerian",
        permit_type="student",
        commune_code="69123",
    )
    assert response["missing_context"] == []
    # Unflagged by the model: the panel stays hidden even if the state lacks context.
    quiet = DraftAnswer(
        False, [AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))]
    )
    assert (
        run("Quelle est la durée de la carte étudiant ?", [SHEET], quiet)["missing_context"] == []
    )


def test_follow_ups_are_filtered_to_in_scope_questions() -> None:
    draft = DraftAnswer(
        False,
        [AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))],
        follow_ups=(
            "Quels documents faut-il pour renouveler ma carte de séjour étudiant ?",
            "Comment demander l'asile en France ?",
            "Que faire en cas de refus de mon titre de séjour ?",
        ),
    )
    response = run("Quelle est la durée de la carte étudiant ?", [SHEET], draft)
    assert response["kind"] == "answer"
    # Only the in-scope renewal question survives; asylum and refusal-appeal are dropped.
    assert response["follow_ups"] == [
        "Quels documents faut-il pour renouveler ma carte de séjour étudiant ?"
    ]


def test_vague_renewal_question_routes_to_orient_with_one_follow_up() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), answerer))
    state = graph.invoke({"question": "Comment puis-je renouveler mon titre de séjour ?", "on": ON})
    response = state["response"]
    assert response["kind"] == "answer"
    assert response["reason"] == "vague_renewal"
    assert response["next_question"] is not None
    assert "étudiant" in response["next_question"]
    # No generation on the orient path: the model is not called, sentences are the fixed template.
    assert not answerer.seen
    assert len(response["sentences"]) == 2
    assert response["sources"], "orientation answer must attach a citable official source"
    assert response["notices"][0] == NOT_LEGAL_ADVICE_FR
    # Nothing was provided: the UI offers inline chips for all three context variables.
    assert response["missing_context"] == ["permit_type", "nationality", "city"]


def test_orient_missing_context_drops_variables_the_user_already_provided() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), answerer))
    state = graph.invoke(
        {
            "question": "Comment puis-je renouveler mon titre de séjour ?",
            "on": ON,
            "nationality": "algerian",
            "commune_code": "69123",
        }
    )
    response = state["response"]
    assert response["reason"] == "vague_renewal"
    # Nationality and city are known: only the permit type is still worth collecting.
    assert response["missing_context"] == ["permit_type"]


def test_vague_renewal_in_english_orients_in_english() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET]), answerer))
    state = graph.invoke(
        {"question": "How do I renew my residence permit?", "on": ON, "lang": "en"}
    )
    response = state["response"]
    assert response["reason"] == "vague_renewal"
    assert response["lang"] == "en"
    assert response["next_question"] == (
        "What type of residence permit do you hold: student, employee or multi-year?"
    )
    assert not answerer.seen


def test_vague_renewal_with_no_retrieved_chunk_abstains_instead_of_answering_uncited() -> None:
    """Orientation must not emit the fixed template sentences without a citable source
    (rule 2): an empty retrieval abstains, with the orient follow-up kept."""
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([]), answerer))
    state = graph.invoke({"question": "Comment puis-je renouveler mon titre de séjour ?", "on": ON})
    response = state["response"]
    assert response["kind"] == "abstain"
    assert response["abstain_reason"] == "no_retrieval"
    assert response["sources"] == []
    # The fixed abstain sentence cites nothing and the orient follow-up is kept.
    assert response["sentences"] == [{"text": response["sentences"][0]["text"], "sources": []}]
    assert response["next_question"] == (
        "Quel type de titre de séjour détenez-vous : étudiant, salarié ou pluriannuel ?"
    )
    assert not answerer.seen


def test_renewal_question_with_permit_type_takes_the_normal_answer_path() -> None:
    response = run("Comment renouveler mon titre de séjour étudiant ?", [SHEET, SHEET_2], SUPPORTED)
    assert response["kind"] == "answer"
    assert "reason" not in response
    assert response["_answerer"].seen_chunks, "answerer must be called on the normal path"


def test_underspecified_renewal_without_permit_type_routes_to_orient() -> None:
    """ "je renouvle, comment?" with permit_type=None and Jev flagging it as a short personal
    fragment missing the permit type routes to `orient` (picker follow-up), never a generic
    multi-permit answer."""
    jev = FakeJev(
        _jev(missing_critical_context=0.9, missing_field="permit_type", personal_noul=0.9)
    )
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), answerer, jev=jev))
    state = graph.invoke({"question": "je renouvle, comment ?", "on": ON})
    response = state["response"]
    assert response["kind"] == "answer"
    assert response["reason"] == "vague_renewal"
    assert response["next_question"] is not None
    assert "titre" in response["next_question"]
    # No generation on the orient path: the model is not called.
    assert not answerer.seen
    assert response["missing_context"] == ["permit_type", "nationality", "city"]


def test_renewal_with_explicit_student_permit_enriches_retrieval_and_prompt() -> None:
    """ "je renouvle, comment?" relaunched with permit_type="student" selected in the panel:
    the retrieval query (BM25 + vector) and the answer prompt both carry the student permit
    label, and the answer is specific instead of the orient branch."""
    retriever = FakeRetriever([SHEET, SHEET_2])
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(retriever, answerer))
    state = graph.invoke({"question": "je renouvle, comment ?", "on": ON, "permit_type": "student"})
    response = state["response"]
    assert response["kind"] == "answer"
    assert response.get("reason") != "vague_renewal"
    assert retriever.queries, "retrieval must run on the normal answer path"
    assert all("étudiant" in q for q in retriever.queries), (
        f"retrieval queries must carry the student permit label: {retriever.queries}"
    )
    assert answerer.questions, "the answerer must be called"
    assert all("étudiant" in q for q in answerer.questions), (
        f"the answer prompt question must carry the student permit label: {answerer.questions}"
    )


def test_permit_enrichment_skipped_when_question_already_mentions_permit() -> None:
    """The label is appended only when the question text does not already mention it."""
    retriever = FakeRetriever([SHEET, SHEET_2])
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(retriever, answerer))
    graph.invoke(
        {
            "question": "Comment renouveler ma carte de séjour étudiant ?",
            "on": ON,
            "permit_type": "student",
        }
    )
    assert all(q.count("étudiant") == 1 for q in retriever.queries)
    assert all(q.count("étudiant") == 1 for q in answerer.questions)


def test_permit_enrichment_skipped_for_other_permit_type() -> None:
    """permit_type="other" has no label: the retrieval query stays untouched."""
    retriever = FakeRetriever([SHEET, SHEET_2])
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(retriever, answerer))
    graph.invoke({"question": "je renouvle, comment ?", "on": ON, "permit_type": "other"})
    assert all(q == "je renouvle, comment ?" for q in retriever.queries)
    assert all(q == "je renouvle, comment ?" for q in answerer.questions)


def test_jev_underspecified_flag_does_not_orient_when_context_present() -> None:
    """No regression on v3_004-style items: even when Jev flags a missing permit type, a
    question that states its permit (salarié) takes the normal answer path."""
    jev = FakeJev(
        _jev(missing_critical_context=0.9, missing_field="permit_type", personal_noul=0.9)
    )
    response = run_with_jev(
        "je renouvelle ma carte salarié, comment ?",
        [SHEET, SHEET_2],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "answer"
    assert response.get("reason") != "vague_renewal"
    assert response["_answerer"].seen, "enough context present: the answerer must run"


def test_jev_underspecified_flag_does_not_orient_long_generic_question() -> None:
    """A long generic question is answer-first even when Jev flags a missing permit type:
    only short personal fragments (<= 10 words) route to orient."""
    jev = FakeJev(
        _jev(missing_critical_context=0.9, missing_field="permit_type", personal_noul=0.9)
    )
    response = run_with_jev(
        "Quels sont les différents types de titres de séjour existants en France et leurs "
        "conditions d'obtention respectives pour un ressortissant étranger ?",
        [SHEET, SHEET_2],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "answer"
    assert response.get("reason") != "vague_renewal"
    assert response["_answerer"].seen


def test_renewal_follow_up_uses_permit_type_from_extractor_history() -> None:
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(permit_type="student"))
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET]), answerer, extractor=extractor))
    state = graph.invoke(
        {
            "question": "Et quels sont les délais ?",
            "on": ON,
            "history": [("Comment renouveler mon titre de séjour ?", "Quel type de titre ?")],
        }
    )
    assert state["permit_type"] == "student"
    assert answerer.seen, "once the permit type is known, the normal answer path runs"
    assert state["response"].get("reason") != "vague_renewal"


def test_unrelated_follow_up_after_vague_renewal_takes_the_normal_path() -> None:
    # Turn 1 was a vague renewal (orient), turn 2 asks something unrelated: it must go to
    # eligibility/answer, not be hijacked back into orient by the previous question.
    # Live repro: the tension flow must run, extractor and tension tool active.
    from rag.extract import ExtractedIntent

    tension = FakeTensionTool()
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            answerer,
            tension_tool=tension,
            extractor=FakeExtractor(
                ExtractedIntent(job_query="développeur", tension_mode="search_job")
            ),
        )
    )
    state = graph.invoke(
        {
            "question": "Est-ce que le métier de développeur est en tension en Île-de-France ?",
            "on": ON,
            "history": [
                ("Comment renouveler mon titre de séjour ?", "Quel type de titre détenez-vous ?")
            ],
        }
    )
    assert answerer.seen, "unrelated follow-up must reach the answerer (eligibility path)"
    assert state["response"].get("reason") != "vague_renewal"
    assert tension.params, "the tension follow-up must actually run the tension flow"


def test_vague_non_renewal_question_takes_the_normal_path() -> None:
    response = run("Quels sont les différents titres de séjour ?", [SHEET], SUPPORTED)
    assert response["_answerer"].seen


def test_treaty_nationalities_map_to_their_regime() -> None:
    for nat, regime in (
        ("tunisian", "tunisian_1988"),
        ("moroccan", "moroccan_1987"),
        ("algerian", "algerian_1968"),
    ):
        graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))
        state = graph.invoke(
            {
                "question": "Quelles sont les règles de durée de mon titre ?",
                "on": ON,
                "nationality": nat,
            }
        )
        assert state["regime_id"] == regime
        assert state["nationality"] == nat


def test_non_treaty_nationality_iso_sets_other_and_skips_algerian_disclaimer() -> None:
    # "Je suis brésilien" with the UI selector on "unknown": the extractor returns ISO "BR",
    # which matches no bilateral regime. The nationality is known (not treaty, but known),
    # so it must not stay "unknown" and must not trigger the Algerian disclaimer.
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(nationality_iso="br"))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": (
                "Je suis brésilien, quels sont les délais pour déposer une demande de "
                "carte de séjour salarié en préfecture ?"
            ),
            "on": ON,
        }
    )
    assert state["nationality"] == "other"
    assert state["nationality_code"] == "BR"
    assert texts.notice("algerian_rules_differ", "fr") not in state["response"]["notices"]


def test_extracted_eu_iso_resolves_free_movement_regime_without_algerian_disclaimer() -> None:
    # "Je suis allemand" with the UI selector on "unknown": ISO "DE" resolves to the
    # eu_eea_swiss regime. The nationality is known, so the Algerian disclaimer must not
    # fire and "nationality" must never be flagged as missing context.
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(nationality_iso="de"))
    draft = DraftAnswer(
        False,
        [AnswerSentence("La demande fictive se fait en ligne.", ("fact_sheet:F2:0",))],
        missing_context=("nationality",),
    )
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(draft), extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": (
                "Je suis allemand, quels sont les délais pour déposer une demande de "
                "carte de séjour salarié en préfecture ?"
            ),
            "on": ON,
        }
    )
    assert state["nationality"] == "other"
    assert state["regime_id"] == "eu_eea_swiss"
    assert state["nationality_code"] == "DE"
    response = state["response"]
    assert response["kind"] == "answer"
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]
    assert "nationality" not in response["missing_context"]


def test_text_detected_eu_citizen_resolves_free_movement_regime() -> None:
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    state = graph.invoke(
        {
            "question": (
                "Je suis citoyen européen, quels sont les délais pour déposer une demande "
                "de carte de séjour salarié en préfecture ?"
            ),
            "on": ON,
        }
    )
    assert state["nationality"] == "other"
    assert state["regime_id"] == "eu_eea_swiss"
    response = state["response"]
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]
    assert "nationality" not in response["missing_context"]


def test_group_blocks_renders_a_reused_heading_only_once() -> None:
    from rag.graph import _group_blocks

    def item(text: str) -> dict[str, Any]:
        return {"text": text, "sources": [1]}

    blocks = _group_blocks(
        [
            (None, "prose", item("Délai de dépôt.")),
            ("Conditions à remplir", "prose", item("Preuve des conditions.")),
            ("Conditions à remplir", "bullet", item("Inscription.")),
            ("Conditions à remplir", "bullet", item("Ressources.")),
            ("Documents à fournir", "bullet", item("Justificatif de domicile.")),
            ("Documents à fournir", "prose", item("Liste de l'arrêté.")),
            ("Dépôt hors délai", "prose", item("Droit de visa de régularisation.")),
        ]
    )
    headings = [b["heading"] for b in blocks]
    # Each heading appears at most once; duplicate-heading items stay in place, unheaded.
    assert headings == [
        None,
        "Conditions à remplir",
        None,
        "Documents à fournir",
        None,
        "Dépôt hors délai",
    ]
    assert len(blocks[1]["items"]) == 1
    assert blocks[2]["heading"] is None and blocks[2]["style"] == "list"
    assert len(blocks[2]["items"]) == 2
    assert blocks[3]["style"] == "list" and len(blocks[3]["items"]) == 1
    assert blocks[4]["heading"] is None and blocks[4]["style"] == "prose"
    assert len(blocks[4]["items"]) == 1
    # Case/whitespace variants of the same heading also count as duplicates.
    blocks = _group_blocks(
        [
            ("Documents à fournir", "bullet", item("A.")),
            ("documents  à fournir", "bullet", item("B.")),
        ]
    )
    assert [b["heading"] for b in blocks] == ["Documents à fournir", None]
    assert blocks[1]["items"] == [item("B.")]


def test_group_blocks_keeps_an_unsectioned_run_out_of_a_demoted_heading_block() -> None:
    from rag.graph import _group_blocks

    def item(text: str) -> dict[str, Any]:
        return {"text": text, "sources": [1]}

    # Permit A reuses "Pièces justificatives" (second occurrence demoted to None); permit B
    # arrives with section=None (its own heading was dropped, e.g. by the figure rule).
    blocks = _group_blocks(
        [
            ("Pièces justificatives", "bullet", item("Passeport (permis A).")),
            ("Pièces justificatives", "bullet", item("Justificatif de domicile (permis A).")),
            (None, "bullet", item("Passeport (permis B).")),
            (None, "bullet", item("Acte de naissance (permis B).")),
        ]
    )
    # The second permit's unsectioned bullets start their own block instead of being
    # absorbed into permit A's demoted block.
    assert [b["heading"] for b in blocks] == ["Pièces justificatives", None, None]
    assert [i["text"] for i in blocks[1]["items"]] == ["Justificatif de domicile (permis A)."]
    assert [i["text"] for i in blocks[2]["items"]] == [
        "Passeport (permis B).",
        "Acte de naissance (permis B).",
    ]
    # Consecutive genuinely unsectioned items still merge into one block.
    blocks = _group_blocks(
        [
            (None, "bullet", item("Un.")),
            (None, "bullet", item("Deux.")),
            ("Titre", "prose", item("Intro.")),
            (None, "bullet", item("Trois.")),
        ]
    )
    assert [b["heading"] for b in blocks] == [None, "Titre", None]
    assert [i["text"] for i in blocks[0]["items"]] == ["Un.", "Deux."]
    assert [i["text"] for i in blocks[2]["items"]] == ["Trois."]


def test_answer_falls_back_when_primary_answerer_raises() -> None:
    class RaisingAnswerer:
        def answer(self, *args: Any, **kwargs: Any) -> DraftAnswer:
            raise RuntimeError("provider 402")

    graph = build_graph(
        Deps(
            FakeRetriever([SHEET]),
            RaisingAnswerer(),
            fallback_answerer=FakeAnswerer(SUPPORTED),
        )
    )
    state = graph.invoke({"question": "Quelle est la durée de la carte étudiant ?", "on": ON})
    assert state["response"]["kind"] == "answer"
    assert state["response"]["sentences"]


def test_answer_without_fallback_propagates_answerer_error() -> None:
    class RaisingAnswerer:
        def answer(self, *args: Any, **kwargs: Any) -> DraftAnswer:
            raise RuntimeError("provider 402")

    graph = build_graph(Deps(FakeRetriever([SHEET]), RaisingAnswerer()))
    with pytest.raises(RuntimeError, match="provider 402"):
        graph.invoke({"question": "Quelle est la durée de la carte étudiant ?", "on": ON})


def test_unindexed_agreement_reaches_the_answerer_through_the_decision() -> None:
    """A nationality with a non-indexed Franco-bilateral agreement (D-033) flows from the
    request's `nationality_code` through retrieval into the precedence decision the
    answerer receives, so the prompt carries the caveat."""
    answerer = FakeAnswerer(SUPPORTED)
    state = build_graph(Deps(FakeRetriever([SHEET]), answerer)).invoke(
        {
            "question": "Comment changer de statut étudiant vers salarié ?",
            "on": ON,
            "nationality_code": "SN",
        }
    )
    assert state["response"]["kind"] == "answer"
    assert len(answerer.seen) == 1
    decision = answerer.seen[0]
    assert decision.regime_id == "general"
    assert decision.unindexed_agreement == "Accord bilatéral franco-sénégalais"


def test_decision_without_agreement_or_with_indexed_regime_has_no_unindexed_caveat() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET]), answerer))
    plain = graph.invoke({"question": "Comment changer de statut ?", "on": ON})
    assert answerer.seen[0].unindexed_agreement is None
    assert plain["response"]["regime_id"] == "general"
    algerian = graph.invoke(
        {"question": "Comment changer de statut ?", "on": ON, "nationality_code": "DZ"}
    )
    assert answerer.seen[1].regime_id == "algerian_1968"
    assert answerer.seen[1].unindexed_agreement is None
    assert algerian["response"]["regime_id"] == "algerian_1968"
    assert plain["response"]["kind"] == "answer" and algerian["response"]["kind"] == "answer"


def test_unindexed_agreement_detected_from_free_text_and_respects_explicit_iso() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET]), answerer))
    free_text = graph.invoke(
        {"question": "Un étudiant sénégalais peut-il changer de statut ?", "on": ON}
    )
    assert free_text["nationality_code"] == "SN"
    assert free_text["nationality"] == "other"
    assert answerer.seen[0].unindexed_agreement == "Accord bilatéral franco-sénégalais"
    assert texts.notice("algerian_rules_differ", "fr") not in free_text["response"]["notices"]
    # Explicit nationality_code wins over free text.
    explicit = graph.invoke(
        {
            "question": "Un étudiant sénégalais peut-il changer de statut ?",
            "on": ON,
            "nationality_code": "US",
        }
    )
    assert explicit["nationality_code"] == "US"
    assert answerer.seen[1].unindexed_agreement is None


@pytest.mark.parametrize(
    ("code", "agreement"),
    [("SN", "Accord bilatéral franco-sénégalais"), ("CI", "Accord bilatéral franco-ivoirien")],
)
def test_unindexed_bilateral_agreement_emits_the_deterministic_notice(
    code: str, agreement: str
) -> None:
    """D-033: an SN/CI (any unindexed-bilateral) national gets the caveat as a notice on the
    answer, so it renders without going through the citation gate (`no_citation`)."""
    answerer = FakeAnswerer(SUPPORTED)
    state = build_graph(Deps(FakeRetriever([SHEET]), answerer)).invoke(
        {
            "question": "Comment changer de statut étudiant vers salarié ?",
            "on": ON,
            "nationality_code": code,
        }
    )
    assert state["response"]["kind"] == "answer"
    assert state["response"]["regime_id"] == "general"
    assert texts.unindexed_agreement_notice("fr", agreement) in state["response"]["notices"]


def test_no_unindexed_bilateral_notice_without_agreement() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    state = build_graph(Deps(FakeRetriever([SHEET]), answerer)).invoke(
        {"question": "Comment changer de statut ?", "on": ON}
    )
    assert state["response"]["kind"] == "answer"
    head = texts.notice("unindexed_bilateral_agreement", "fr").split("{agreement}")[0]
    assert all(not n.startswith(head) for n in state["response"]["notices"])


def test_stage_flows_from_the_request_into_the_search_filters() -> None:
    retriever = FakeRetriever([SHEET, SHEET_2])
    graph = build_graph(Deps(retriever, FakeAnswerer(SUPPORTED)))
    state = graph.invoke(
        {
            "question": "Quelle est la durée de la carte étudiant ?",
            "on": ON,
            "stage": "job_offer",
        }
    )
    assert state["response"]["kind"] == "answer"
    assert retriever.calls, "retrieve must run on the answer path"
    assert all(f.journey_stages == ("job_offer",) for f in retriever.calls)


def test_standalone_french_query_does_not_forward_search_query_fr() -> None:
    from rag.extract import ExtractedIntent

    @dataclass
    class QuestionRetriever(FakeRetriever):
        questions: list[str] = field(default_factory=list)
        lexical_queries: list[str | None] = field(default_factory=list)

        def retrieve(
            self,
            question: str,
            filters: Filters,
            depth: int = 10,
            query_vector: Sequence[float] | None = None,
            lexical_query: str | None = None,
        ) -> RetrievalResult:
            self.questions.append(question)
            self.lexical_queries.append(lexical_query)
            return super().retrieve(question, filters, depth, query_vector, lexical_query)

    fr_query = "changement de statut étudiant vers salarié"

    def _graph(recorder: "QuestionRetriever") -> Any:
        return build_graph(
            Deps(
                recorder,
                FakeAnswerer(SUPPORTED),
                extractor=FakeExtractor(ExtractedIntent(search_query_fr=fr_query)),
            )
        )

    retriever = QuestionRetriever([SHEET, SHEET_2])
    question = "Quels documents pour le changement de statut ?"
    state = _graph(retriever).invoke({"question": question, "on": ON})
    # The extractor's standalone French query reaches the state but is NOT forwarded: a
    # standalone French question already lexically matches the French sources, so the
    # retriever sees the question itself and no lexical override.
    assert state["search_query_fr"] == fr_query
    assert state["response"]["kind"] == "answer"
    assert retriever.questions
    assert all(q == question for q in retriever.questions)
    assert all(q is None for q in retriever.lexical_queries)

    # An English question, or a French follow-up with history, DOES forward the French
    # query — only to the lexical side (the vector side keeps the question).
    english = QuestionRetriever([SHEET, SHEET_2])
    _graph(english).invoke(
        {"question": "How do I switch from a student permit to a salaried one?", "on": ON}
    )
    followup = QuestionRetriever([SHEET, SHEET_2])
    _graph(followup).invoke(
        {
            "question": "Et le certificat salarié ?",
            "on": ON,
            "history": [("Première question ?", "Première réponse.")],
        }
    )
    assert english.lexical_queries and all(q == fr_query for q in english.lexical_queries)
    assert all(q != fr_query for q in english.questions)
    assert followup.lexical_queries and all(q == fr_query for q in followup.lexical_queries)
    assert all(q != fr_query for q in followup.questions)


def test_intent_topic_reaches_search_as_topic_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from rag import graph as graph_module
    from rag.extract import ExtractedIntent
    from rag.search import search as real_search

    captured: dict[str, Any] = {}

    def _capture(retriever: Any, question: str, algerian: bool, on: Any, **kwargs: Any) -> Any:
        captured.clear()
        captured.update(kwargs)
        return real_search(retriever, question, algerian, on, **kwargs)

    monkeypatch.setattr(graph_module, "search", _capture)
    question = "Quelle est la durée de la carte étudiant ?"
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            extractor=FakeExtractor(ExtractedIntent(intent_topic="procedure")),
        )
    )
    state = graph.invoke({"question": question, "on": ON})
    # The extractor's topic lands in the state and overrides the regex topic fallback
    # (the question has no procedural marker yet the decision must be "procedure").
    assert state["intent_topic"] == "procedure"
    assert captured["topic_override"] == "procedure"
    assert state["response"]["kind"] == "answer"

    # Without an extractor (or an unclear topic) nothing overrides the regex fallback.
    plain = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    plain.invoke({"question": question, "on": ON})
    assert captured["topic_override"] is None


def test_extractor_inferred_stage_is_merged_and_explicit_request_stage_wins() -> None:
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(journey_stage="job_offer"))
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED), extractor=extractor))
    state = graph.invoke({"question": "Une startup veut m'embaucher en CDI.", "on": ON})
    assert state["stage"] == "job_offer"
    state = graph.invoke(
        {"question": "Une startup veut m'embaucher en CDI.", "on": ON, "stage": "working"}
    )
    assert state["stage"] == "working"


def test_deterministic_stage_fallback_runs_without_an_extractor() -> None:
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))
    state = graph.invoke({"question": "Je veux renouveler mon titre étudiant.", "on": ON})
    assert state["stage"] == "renewing"
    state = graph.invoke({"question": "Une entreprise me propose un CDI.", "on": ON})
    assert state["stage"] == "job_offer"


def test_eligibility_passes_the_inferred_stage_to_the_rules_tool() -> None:
    from rag.extract import ExtractedIntent

    class StageRules:
        def __init__(self) -> None:
            self.stages: list[str | None] = []

        def lookup(
            self,
            question: str,
            algerian: bool,
            *,
            nationality_scope: str | None = None,
            stage: str | None = None,
        ) -> list[RuleRow]:
            self.stages.append(stage)
            return []

    rules = StageRules()
    extractor = FakeExtractor(ExtractedIntent(journey_stage="job_offer"))
    graph = build_graph(
        Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED), rules, extractor=extractor)
    )
    graph.invoke({"question": "Une startup veut m'embaucher en CDI.", "on": ON})
    assert rules.stages == ["job_offer"]


def test_civil_status_domain_gates_the_algerian_regime_to_general() -> None:
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(nationality_iso="DZ", domain="civil_status"))
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2, AGREEMENT]),
            answerer,
            enabled_topics=frozenset({"naturalisation"}),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Je suis algérien, j'ai un titre de 10 ans, je veux demander "
            "la naturalisation",
            "on": ON,
            "nationality": "unknown",
        }
    )
    response = state["response"]
    assert state["domain"] == "civil_status"
    assert answerer.seen[0].regime_id == "general"
    assert answerer.seen[0].governing == "general"
    assert response["governing"] == "general"
    assert response["regime_id"] == "general"
    assert texts.notice("agreement_governs", "fr") not in response["notices"]
    # Under the general regime the algerian-scoped treaty chunk is not even retrieved.
    assert "treaty:accord:article-x" not in answerer.seen_chunks[0]


def test_deterministic_civil_status_fallback_gates_regime_and_skips_settling_stage() -> None:
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, AGREEMENT]),
            answerer,
            enabled_topics=frozenset({"naturalisation"}),
        )
    )
    state = graph.invoke(
        {"question": "Je suis algérien, je veux demander la naturalisation française", "on": ON}
    )
    # No extractor: the deterministic fallback infers civil_status...
    assert state["domain"] == "civil_status"
    # ...and "naturalis" no longer triggers the settling stage fallback (no STAGE_BOOST
    # on residence-card chunks for naturalisation questions).
    assert state.get("stage") is None
    assert answerer.seen[0].regime_id == "general"
    assert answerer.seen[0].governing == "general"


def test_immigration_domain_keeps_the_algerian_agreement_governing() -> None:
    from rag.extract import ExtractedIntent

    extractor = FakeExtractor(ExtractedIntent(nationality_iso="DZ", domain="immigration"))
    answerer = FakeAnswerer(
        DraftAnswer(
            False, [AnswerSentence("Le certificat dure 3 saisons.", ("treaty:accord:article-x",))]
        )
    )
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), answerer, extractor=extractor))
    state = graph.invoke(
        {
            "question": "Un étudiant algérien peut-il travailler pendant ses études ?",
            "on": ON,
            "nationality": "unknown",
        }
    )
    assert state["domain"] == "immigration"
    assert answerer.seen[0].governing == "agreement"
    assert answerer.seen[0].regime_id == "algerian_1968"
    assert answerer.seen_chunks[0][0] == "treaty:accord:article-x"
    assert state["response"]["governing"] == "agreement"
    assert texts.notice("agreement_governs", "fr") in state["response"]["notices"]


# ---------------------------------------------------------------------------
# Jev router integration tests (mocked JevRouting injected via Deps.jev)
# ---------------------------------------------------------------------------


@dataclass
class FakeJev:
    """Fake JevLookup returning a fixed JevRouting (or None to simulate fallback)."""

    routing: JevRouting | None
    calls: list[tuple[str, str | None]] = field(default_factory=list)

    def classify(
        self, question: str, previous_question: str | None = None, **kwargs: Any
    ) -> JevRouting | None:
        self.calls.append((question, previous_question))
        return self.routing


def _jev(
    *,
    domain: str = "immigration",
    stage: str = "none",
    regime: str = "general",
    topic: str = "rights",
    handoff: bool = False,
    handoff_noul: float | None = None,
    personal: bool = False,
    regime_probabilities: dict[str, float] | None = None,
    needs_slot_extraction: float = 0.1,
    missing_critical_context: float = 0.1,
    missing_field: str = "none",
    personal_noul: float = 0.1,
    topic_conf: float = 0.0,
    regime_conf: float = 0.0,
    stage_conf: float = 0.0,
    turn_relation: str = "continue",
    turn_conf: float = 0.0,
    updates_profile: float = 0.0,
) -> JevRouting:
    noul = handoff_noul if handoff_noul is not None else (0.98 if handoff else 0.1)
    if regime_probabilities is None:
        regime_probabilities = {
            r: 0.0
            for r in ("algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss", "general")
        }
        regime_probabilities[regime] = 0.95
    return JevRouting(
        domain=domain,  # type: ignore[arg-type]
        stage=stage,  # type: ignore[arg-type]
        regime=regime,  # type: ignore[arg-type]
        topic=topic,  # type: ignore[arg-type]
        handoff=handoff,
        personal=personal,
        regime_probabilities=regime_probabilities,
        needs_slot_extraction=needs_slot_extraction,
        missing_critical_context=missing_critical_context,
        missing_field=missing_field,
        turn_relation=turn_relation,
        updates_profile=updates_profile,
        confidences={
            "handoff": noul,
            "personal": personal_noul,
            "topic": topic_conf,
            "subject_regime": regime_conf,
            "stage": stage_conf,
            "turn_relation": turn_conf,
            "updates_profile": updates_profile,
        },
    )


def run_with_jev(
    question: str,
    chunks: list[RetrievedChunk],
    draft: DraftAnswer,
    jev: FakeJev,
    **request: Any,
) -> dict[str, Any]:
    answerer = FakeAnswerer(draft)
    graph = build_graph(Deps(FakeRetriever(chunks), answerer, jev=jev))
    state = graph.invoke({"question": question, "on": ON, **request})
    response: dict[str, Any] = state["response"]
    response["_answerer"] = answerer
    response["_jev"] = jev
    return response


def test_jev_handoff_overrides_regex_in_scope() -> None:
    """Jev detects an active personal refusal (handoff=True) where regex says in_scope."""
    jev = FakeJev(_jev(handoff=True))
    # Abstract refusal question is regex in_scope; Jev handoff=True must trigger handoff.
    response = run_with_jev(
        "Quels sont les motifs possibles d'un refus de titre ?",
        [SHEET],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "handoff"
    assert response["reason"] == "jev_refusal_appeal"


def test_jev_handoff_override_gates_strictly_on_the_noul() -> None:
    """H1/T4: handoff=True with a confident Noul (0.9 >= 0.85) on a plain in-scope
    question (no urgent-marker regex) routes to handoff with reason jev_refusal_appeal,
    and that handoff carries the Service-Public F18362 OQTF recourse link."""
    jev = FakeJev(_jev(handoff=True, handoff_noul=0.9))
    response = run_with_jev("Duree de la carte ?", [SHEET], SUPPORTED, jev)
    assert response["kind"] == "handoff"
    assert response["reason"] == "jev_refusal_appeal"
    urls = [link["url"] for link in response["links"]]
    assert "https://www.service-public.gouv.fr/particuliers/vosdroits/F18362" in urls
    # texts.handoff_links falls back to `default`, so the shared recourse links follow.
    assert "https://www.aidejuridictionnelle.justice.fr/" in urls
    assert all(link["label"] for link in response["links"])


def test_jev_handoff_below_override_threshold_stays_in_scope() -> None:
    """H1: handoff=True (Noul >= 0.70) but below HANDOFF_OVERRIDE_THRESHOLD (0.85)
    never overrides an in-scope classification."""
    jev = FakeJev(_jev(handoff=True, handoff_noul=0.80))
    response = run_with_jev("Duree de la carte ?", [SHEET, SHEET_2], SUPPORTED, jev)
    assert response["kind"] == "answer"


def test_jev_confident_handoff_overrides_v3_004_renewal() -> None:
    """Strict-Noul contract (H1): the regex guards are gone, so a confident handoff Noul
    (0.93 >= HANDOFF_OVERRIDE_THRESHOLD = 0.85) flips even the v3_004 renewal/API text to
    a handoff — Jev's own handoff criteria, not client-side regexes, decide routine cases."""
    jev = FakeJev(_jev(handoff=True, handoff_noul=0.93))
    response = run_with_jev(
        "Mon titre de séjour salarié a expiré hier. J'ai déposé ma demande de renouvellement "
        "sur l'ANEF il y a 3 mois et demi, je n'ai qu'une attestation de prolongation "
        "d'instruction (API) en cours de validité. Les RH de mon entreprise disent qu'ils "
        "doivent suspendre mon contrat de travail tant que je n'ai pas la nouvelle carte "
        "physique. Ont-ils le droit ? Et que faire si la préfecture ne répond toujours pas ?",
        [SHEET, SHEET_2],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "handoff"
    assert response["reason"] == "jev_refusal_appeal"


def test_jev_low_handoff_keeps_abstract_question_in_scope() -> None:
    """Abstract 'recours' question: regex refusal_appeal over-triggers handoff; Jev
    handoff=False corrects it back to in_scope."""
    jev = FakeJev(_jev(handoff=False))
    response = run_with_jev("Quels sont les recours possibles ?", [SHEET, SHEET_2], SUPPORTED, jev)
    assert response["kind"] == "answer"


def test_jev_eu_regime_is_not_algerian() -> None:
    """Jev regime=eu_eea_swiss on a non-Algerian question: nationality is not algerian,
    so the algerian_rules_differ notice is not shown."""
    jev = FakeJev(_jev(regime="eu_eea_swiss"))
    response = run_with_jev(
        "Mon épouse est de nationalité italienne, quel titre pour elle ?",
        [SHEET],
        SUPPORTED,
        jev,
    )
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]


def test_jev_algerian_regime_sets_nationality() -> None:
    """Jev regime=algerian_1968 → regime_id=algerian_1968 → agreement governs
    (precedence: explicit panel > Jev regime > regex)."""
    jev = FakeJev(_jev(regime="algerian_1968"))
    draft = DraftAnswer(
        False, [AnswerSentence("Le certificat dure 3 saisons.", ("treaty:accord:article-x",))]
    )
    response = run_with_jev(
        "Ma femme est algérienne, je suis français, quel titre pour elle ?",
        [SHEET, AGREEMENT],
        draft,
        jev,
    )
    answerer = response["_answerer"]
    assert answerer.seen[0].governing == "agreement"
    assert texts.notice("algerian_rules_differ", "fr") not in response["notices"]


def test_explicit_panel_beats_jev() -> None:
    """Explicit nationality='other' in request beats Jev regime=algerian_1968."""
    jev = FakeJev(_jev(regime="algerian_1968"))
    response = run_with_jev(
        "Durée de la carte ?",
        [AGREEMENT, SHEET],
        SUPPORTED,
        jev,
        nationality="other",
    )
    assert "treaty:accord:article-x" not in response["_answerer"].seen_chunks[0]


def test_jev_none_falls_back_to_regex() -> None:
    """When Jev returns None (disabled/timeout), the graph falls back to regex behavior."""
    jev = FakeJev(None)
    response = run_with_jev("J'ai reçu une OQTF, que faire ?", [SHEET], SUPPORTED, jev)
    assert response["kind"] == "handoff"
    assert response["reason"] == "oqtf"


def test_jev_called_once_per_request() -> None:
    """Jev classify is called exactly once in the route node."""
    jev = FakeJev(_jev(regime="general"))
    run_with_jev("Durée de la carte ?", [SHEET, SHEET_2], SUPPORTED, jev)
    assert len(jev.calls) == 1
    assert jev.calls[0][0] == "Durée de la carte ?"


# ---------------------------------------------------------------------------
# D-040: Jev control loop tests (extract skip, dual-regime, reranker, retry)
# ---------------------------------------------------------------------------


def test_jev_extract_skipped_when_no_slot_needed() -> None:
    """Phase-3 skip: a French `continue` turn with an existing prior frame, Jev confident
    (turn_relation >= 0.85) that the turn updates no profile and needs no slot extraction,
    and no unparsed ui_edit, skips the extract LLM call."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1, turn_conf=0.95, updates_profile=0.0))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": "Quelle est la duree de la carte etudiant ?",
            "on": ON,
            "state": {
                "profile": {"nationality_iso": "DZ", "current_permit": "student"},
                "frame": {
                    "domain": "immigration",
                    "subject_permit": "student",
                    "stage": "renewing",
                },
            },
        }
    )
    assert state.get("extract_skipped") is True
    assert len(extractor.calls) == 0


def test_jev_extract_not_skipped_on_first_turn_without_prior_frame() -> None:
    """Without a prior topic frame (first turn) the skip never fires, even when Jev's
    signals are all quiet — the extractor builds the initial frame."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1, turn_conf=0.95, updates_profile=0.0))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke({"question": "Quelle est la duree de la carte etudiant ?", "on": ON})
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_called_when_slot_needed() -> None:
    """needs_slot_extraction >= 0.30 runs the extract LLM call."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.85))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke({"question": "Je gagne 3500 euros chez Acme a Lyon", "on": ON})
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_not_skipped_when_explicit_tool_field() -> None:
    """Explicit salary_gross in request runs extract even when needs_slot_extraction is low."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke({"question": "Est-ce suffisant ?", "on": ON, "salary_gross": 3500.0})
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_not_skipped_for_english_question() -> None:
    """EN question (lang='en'): the extractor always runs even below EXTRACT_SKIP_THRESHOLD —
    search_query_fr must be generated because the raw English text does not match the
    French sources lexically."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke({"question": "How long is the student residence permit valid?", "on": ON})
    assert state["lang"] == "en"
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_not_skipped_for_followup_with_history() -> None:
    """FR follow-up with non-empty history: the extractor always runs even below
    EXTRACT_SKIP_THRESHOLD — search_query_fr must be generated for multi-turn follow-ups
    whose resolved context the raw question text does not carry."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": "Et pour la carte etudiante ?",
            "on": ON,
            "history": [("Quelle carte de séjour ?", "Reponse fictive.")],
        }
    )
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_not_skipped_on_renewal_without_detectable_permit() -> None:
    """v2_009 regression guard: a renewal question whose permit type no deterministic
    pattern catches (RECE / recherche d'emploi) must still run the extractor — without a
    permit_type the orient gate would misroute it to the generic vague_renewal answer."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent(permit_type="other")

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": (
                "Peut-on renouveler la carte à recherche d'emploi (RECE) une deuxième fois ?"
            ),
            "on": ON,
        }
    )
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1
    assert state["response"]["kind"] == "answer"
    assert state["response"].get("reason") != "vague_renewal"


def test_jev_extract_skipped_on_renewal_with_detectable_permit() -> None:
    """A renewal question whose permit type IS detectable deterministically (étudiant)
    still skips the extract call — the orient gate sees permit_type from the fallback."""
    from rag.graph import Deps, build_graph

    class FakeExtractor:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def extract(
            self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
        ) -> Any:
            self.calls.append(question)
            from rag.extract import ExtractedIntent

            return ExtractedIntent()

    extractor = FakeExtractor()
    jev = FakeJev(_jev(needs_slot_extraction=0.1, turn_conf=0.95, updates_profile=0.0))
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": "Comment renouveler ma carte étudiant ?",
            "on": ON,
            "state": {
                "profile": {"current_permit": "student"},
                "frame": {
                    "domain": "immigration",
                    "subject_permit": "student",
                    "stage": "renewing",
                },
            },
        }
    )
    assert state.get("extract_skipped") is True
    assert len(extractor.calls) == 0


# ---------------------------------------------------------------------------
# Priority 1: extractor skip on follow-up turns covered by dossier + confident Jev
# ---------------------------------------------------------------------------

_DOSSIER_FULL = {"nationality": "algerian", "regime_id": "algerian_1968", "permit": "employee"}
_FOLLOWUP_HISTORY = [("Quelle carte pour un salarié algérien ?", "Réponse fictive.")]

_MOROCCAN_ARTICLE = chunk(
    "treaty:accord-franco-marocain-1987:article-1:0",
    "Article 1 fictif de l'accord franco-marocain de 1987.",
    "treaty",
    "moroccan",
)


class _FakePackSource:
    """Records the (regime_id, context) calls and returns fixed pack chunks."""

    def __init__(self, chunks: list[Any]) -> None:
        self.chunks = chunks
        self.calls: list[tuple[str, str]] = []

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[Any]:
        self.calls.append((regime_id, context))
        return list(self.chunks)


def _confident_jev() -> FakeJev:
    return FakeJev(
        _jev(
            needs_slot_extraction=0.1,
            regime_conf=0.95,
            stage_conf=0.95,
            topic_conf=0.95,
            turn_conf=0.95,
            updates_profile=0.0,
        )
    )


class _CountingExtractor:
    def __init__(self, intent: Any = None) -> None:
        self.calls: list[str] = []
        self._intent = intent

    def extract(
        self, question: str, history: Any = (), known_profile: str = "", active_topic: str = ""
    ) -> Any:
        self.calls.append(question)
        from rag.extract import ExtractedIntent

        return self._intent if self._intent is not None else ExtractedIntent()


def test_jev_extract_skipped_on_followup_when_dossier_covers_core_facts() -> None:
    """Priority 1: a follow-up whose dossier already holds nationality + regime + permit, with
    a confident Jev classification and no correction signal, skips the extract LLM call."""
    extractor = _CountingExtractor()
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            answerer,
            jev=_confident_jev(),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Et quels sont les délais ?",
            "on": ON,
            "history": _FOLLOWUP_HISTORY,
            # journey_stage gives the legacy dossier a prior topic frame (Phase-3 skip gate).
            "dossier": {**_DOSSIER_FULL, "journey_stage": "renewing"},
        }
    )
    assert state.get("extract_skipped") is True
    assert len(extractor.calls) == 0
    # The answer prompt still receives the persistent dossier.
    assert answerer.seen_dossiers[-1] is not None
    assert answerer.seen_dossiers[-1].nationality == "algerian"


def test_jev_extract_runs_on_followup_when_dossier_missing_core_field() -> None:
    """Dossier without `permit`: the core facts are incomplete, so the extractor runs."""
    extractor = _CountingExtractor()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            jev=_confident_jev(),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Et quels sont les délais ?",
            "on": ON,
            "history": _FOLLOWUP_HISTORY,
            "dossier": {"nationality": "algerian", "regime_id": "algerian_1968"},
        }
    )
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_runs_on_followup_when_jev_confidence_low() -> None:
    """Jev below JEV_FOLLOWUP_MIN_CONFIDENCE on regime/stage/topic: the extractor runs."""
    extractor = _CountingExtractor()
    jev = FakeJev(
        _jev(needs_slot_extraction=0.1, regime_conf=0.95, stage_conf=0.40, topic_conf=0.95)
    )
    graph = build_graph(
        Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev, extractor=extractor)
    )
    state = graph.invoke(
        {
            "question": "Et quels sont les délais ?",
            "on": ON,
            "history": _FOLLOWUP_HISTORY,
            "dossier": dict(_DOSSIER_FULL),
        }
    )
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1


def test_jev_extract_skipped_on_renewal_followup_when_dossier_has_permit() -> None:
    """A renewal follow-up with the permit restored from the dossier satisfies the orient
    guard (no extractor run needed for permit detection), so the skip can fire."""
    extractor = _CountingExtractor()
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            jev=_confident_jev(),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Et pour renouveler ?",
            "on": ON,
            "history": _FOLLOWUP_HISTORY,
            "dossier": {**_DOSSIER_FULL, "journey_stage": "renewing"},
        }
    )
    assert state.get("extract_skipped") is True
    assert len(extractor.calls) == 0
    assert state["response"]["kind"] == "answer"


def test_jev_extract_runs_on_followup_correction_and_updates_stale_dossier() -> None:
    """A natural-language correction in a follow-up ("en fait je suis marocain") signals a
    new entity: the extractor runs and the extracted nationality updates the stale dossier
    field instead of being swallowed by the back-filled value."""
    from rag.extract import ExtractedIntent

    extractor = _CountingExtractor(ExtractedIntent(nationality_iso="MA"))
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            jev=_confident_jev(),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "En fait je suis marocain, pas algérien : quel titre de séjour ?",
            "on": ON,
            "history": _FOLLOWUP_HISTORY,
            "dossier": dict(_DOSSIER_FULL),
        }
    )
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1
    # The correction propagated: state and the persisted dossier carry the new regime.
    assert state["nationality"] == "moroccan"
    assert state["regime_id"] == "moroccan_1987"
    assert state["dossier"] is not None
    assert state["dossier"].nationality == "moroccan"
    assert state["dossier"].regime_id == "moroccan_1987"


def test_explicit_request_nationality_overridden_by_extractor_on_correction() -> None:
    """On a correction turn the extractor wins even over an explicit `AskRequest`
    nationality: the current message states the corrected fact, so the stale panel
    value must not survive (Turn-3 Dossier/regime overwrite fix)."""
    from rag.extract import ExtractedIntent

    extractor = _CountingExtractor(ExtractedIntent(nationality_iso="MA"))
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            jev=_confident_jev(),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "En fait je suis marocain, pas algérien : quel titre ?",
            "on": ON,
            "nationality": "tunisian",
            "history": _FOLLOWUP_HISTORY,
            "dossier": dict(_DOSSIER_FULL),
        }
    )
    assert len(extractor.calls) == 1
    assert state["nationality"] == "moroccan"
    assert state["regime_id"] == "moroccan_1987"
    assert state["dossier"].nationality == "moroccan"
    assert state["dossier"].regime_id == "moroccan_1987"


def test_explicit_request_nationality_wins_when_extractor_is_silent() -> None:
    """Phase-3 precedence: legacy flat request fields are ui_edits and the extractor's
    profile_patch is applied after them (chat wins over ui_edits) — so an explicit
    `AskRequest` nationality wins exactly when the extractor states no nationality."""
    from rag.extract import ExtractedIntent

    extractor = _CountingExtractor(ExtractedIntent())  # silent on nationality
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Quels sont les délais de renouvellement ?",
            "on": ON,
            "nationality": "tunisian",
            "history": _FOLLOWUP_HISTORY,
        }
    )
    assert len(extractor.calls) == 1
    assert state["nationality"] == "tunisian"
    assert state["regime_id"] == "tunisian_1988"


def test_extractor_nationality_wins_over_explicit_request_field() -> None:
    """When the extractor states a nationality this turn, the chat-stated fact wins over the
    legacy `AskRequest` panel field (Phase-1 reduce order: ui_edits, then TurnDelta)."""
    from rag.extract import ExtractedIntent

    extractor = _CountingExtractor(ExtractedIntent(nationality_iso="MA"))
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            extractor=extractor,
        )
    )
    state = graph.invoke(
        {
            "question": "Quels sont les délais de renouvellement ?",
            "on": ON,
            "nationality": "tunisian",
            "history": _FOLLOWUP_HISTORY,
        }
    )
    assert len(extractor.calls) == 1
    assert state["nationality"] == "moroccan"
    assert state["regime_id"] == "moroccan_1987"


def test_turn3_correction_overrides_stale_explicit_nationality_and_drives_pack() -> None:
    """Turn 3: "En fait je me suis trompé, je suis marocain et j habite à Lyon." sent with a
    stale explicit nationality="algerian" request field and the Turn-2 algerian dossier
    (Paris). The correction signal opens every field to extraction: nationality/regime
    become moroccan/moroccan_1987, the city becomes Lyon (69123, region 84), the persisted
    dossier is updated, and the regime pack is loaded for moroccan_1987 before retrieve."""
    from rag.extract import ExtractedIntent

    extractor = _CountingExtractor(ExtractedIntent(nationality_iso="MA", location_query="Lyon"))
    pack = _FakePackSource([_MOROCCAN_ARTICLE])
    graph = build_graph(
        Deps(
            FakeRetriever([SHEET, SHEET_2]),
            FakeAnswerer(SUPPORTED),
            jev=_confident_jev(),
            extractor=extractor,
            pack_source=pack,
            location_searcher=FakeSearcher(),  # type: ignore[arg-type]
        )
    )
    state = graph.invoke(
        {
            "question": "En fait je me suis trompé, je suis marocain et j habite à Lyon.",
            "on": ON,
            "nationality": "algerian",  # stale explicit request field from the Turn-1 panel
            "history": _FOLLOWUP_HISTORY,
            "dossier": {**_DOSSIER_FULL, "city": "75056", "department": "75"},
        }
    )
    # The correction signal keeps the extractor running (no skip) and opens all fields.
    assert state.get("extract_skipped") is not True
    assert len(extractor.calls) == 1
    # Corrected profile in state and in the persisted dossier.
    assert state["nationality"] == "moroccan"
    assert state["regime_id"] == "moroccan_1987"
    assert state["commune_code"] == "69123"
    assert state["region_code"] == "84"
    dossier = state["dossier"]
    assert dossier is not None
    assert dossier.nationality == "moroccan"
    assert dossier.regime_id == "moroccan_1987"
    assert dossier.city == "69123"
    assert dossier.department == "84"
    # Regime pack loaded for the corrected regime; retrieval follows it. The carried permit
    # ("employee", a salary-threshold permit) selects the "work" pack context.
    assert pack.calls == [("moroccan_1987", "work")]
    assert state["regime_pack_chunk_ids"] == [_MOROCCAN_ARTICLE.id]
    # Partial exclusivity: the plan retrieves the treaty regime AND general CESEDA.
    assert state["dual_regime_ids"] == ["moroccan_1987", "general"]
    assert state["response"]["regime_id"] == "moroccan_1987"


def test_jev_general_argmax_skips_secondary_regime_fanout() -> None:
    """v2_022 guard: when Jev's ARGMAX regime is "general", a secondary regime sitting at
    the dual threshold (eu_eea_swiss 0.30 here) must NOT join the fan-out — it would
    pollute the merged pool with a wrong-regime bucket. Only a non-general argmax (or a
    deterministic detect_regime hit) fans out."""
    jev = FakeJev(
        _jev(
            regime="general",
            regime_probabilities={"eu_eea_swiss": 0.30, "general": 0.60},
        )
    )
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "What are the Blue Card requirements in France?", "on": ON})
    assert state["dual_regime_ids"] == ["general"]


def test_jev_confident_topic_used_as_topic_override_when_extract_skipped() -> None:
    """Extract skipped + Jev topic confidence >= 0.90 → Jev's topic drives
    precedence.decide (which also sets `governing` for treaty regimes), instead of the
    regex fallback."""
    jev = FakeJev(_jev(regime="algerian_1968", topic="procedure", topic_conf=0.95))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Ma femme est algérienne, quel titre demander ?", "on": ON})
    found = state.get("search")
    assert found is not None
    assert found.decision.topic == "procedure"


def test_jev_low_confidence_topic_ignored_when_extract_skipped() -> None:
    """Below JEV_TOPIC_MIN_CONFIDENCE the regex topic fallback stays in charge."""
    jev = FakeJev(_jev(regime="algerian_1968", topic="procedure", topic_conf=0.5))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Ma femme est algérienne, quel titre demander ?", "on": ON})
    found = state.get("search")
    assert found is not None
    assert found.decision.topic == "rights"


def test_jev_dual_regime_retrieval_fires() -> None:
    """Two regimes >= 0.25 triggers dual-regime retrieval (merged buckets)."""
    jev = FakeJev(
        _jev(
            regime="algerian_1968",
            regime_probabilities={"algerian_1968": 0.55, "eu_eea_swiss": 0.40, "general": 0.05},
        )
    )
    response = run_with_jev(
        "Ma femme est italienne, je suis algerien, quel titre ?",
        [SHEET, AGREEMENT],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "answer"


def test_detected_partial_regime_unions_general_despite_jev_others() -> None:
    """Phase 3: the plan's retrieval regimes come from the EFFECTIVE regime only (here
    moroccan_1987, detected in the text and winning over Jev's algerian/tunisian guesses):
    partial exclusivity unions general — exactly [moroccan_1987, general], never a 4-way
    fan-out."""
    jev = FakeJev(
        _jev(
            regime="algerian_1968",
            regime_probabilities={"algerian_1968": 0.55, "tunisian_1988": 0.40, "general": 0.05},
        )
    )
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Je suis marocain, quelle carte ?", "on": ON})
    assert state["regime_id"] == "moroccan_1987"
    assert state["dual_regime_ids"] == ["moroccan_1987", "general"]


def test_jev_v3_004_stays_answer_below_override_threshold() -> None:
    """v3_004 regression: handoff=True fires at the 0.70 Noul threshold, but below the
    override gate (0.80 < 0.85) it must NOT flip an in-scope question to a handoff."""
    jev = FakeJev(_jev(handoff=True, handoff_noul=0.80))
    response = run_with_jev(
        "Mon titre de sejour salarie a expire hier. J'ai depose ma demande de renouvellement "
        "sur l'ANEF il y a 3 mois et demi, je n'ai qu'une attestation de prolongation "
        "d'instruction (API) en cours de validite. Que faire ?",
        [SHEET, SHEET_2],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "answer"


def test_jev_missing_context_surfaces_clarification() -> None:
    """missing_critical_context >= 0.70 + missing_field=nationality surfaces chip."""
    jev = FakeJev(_jev(missing_critical_context=0.85, missing_field="nationality"))
    response = run_with_jev(
        "Comment faire pour avoir un titre ?",
        [SHEET, SHEET_2],
        SUPPORTED,
        jev,
    )
    assert response["kind"] == "answer"
    assert "nationality" in response.get("missing_context", [])


def test_jev_reranker_off_by_default_bypasses_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-040 addendum: with JEV_RERANK_ENABLED unset the reranker never runs — hybrid
    BM25 + vector + precedence.order stays untouched, all chunks reach the answerer in
    order, kept == full count and no widened retry fires."""
    calls: list[int] = []

    def fake_rerank(question: str, chunks: list[Any], **kw: Any) -> list[Any]:
        calls.append(len(chunks))
        return chunks[:1] if chunks else []

    monkeypatch.setattr("rag.graph.rerank_chunks_sync", fake_rerank)
    monkeypatch.delenv("JEV_RERANK_ENABLED", raising=False)
    jev = FakeJev(_jev())
    answerer = FakeAnswerer(SUPPORTED)
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), answerer, jev=jev))
    state = graph.invoke({"question": "Duree de la carte ?", "on": ON})
    assert calls == []  # reranker bypassed entirely
    assert state.get("retrieval_retried") is not True
    assert state.get("reranker_kept_count") == len(state["search"].chunks) == 2
    # Both chunks reach the answerer, precedence order untouched.
    assert answerer.seen_chunks[0] == ["fact_sheet:F1:0", "fact_sheet:F2:0"]


def test_jev_reranker_filters_irrelevant_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Post-retrieval reranker drops chunks below threshold (mocked, opt-in flag on): a
    below-threshold chunk inside the top-20 is dropped, NOT re-appended after the kept ones."""

    def fake_rerank(question: str, chunks: list[Any], **kw: Any) -> list[Any]:
        return chunks[:1] if chunks else []

    monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
    monkeypatch.setattr("rag.graph.rerank_chunks_sync", fake_rerank)
    jev = FakeJev(_jev())
    response = run_with_jev("Duree de la carte ?", [SHEET, SHEET_2], SUPPORTED, jev)
    assert response["kind"] == "answer"
    # The dropped chunk never reaches the answerer: reranked + tail, no re-append.
    assert response["_answerer"].seen_chunks[0] == ["fact_sheet:F1:0"]


def test_jev_zero_passing_triggers_one_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the opted-in reranker keeps 0 chunks, exactly 1 widened retry fires."""
    call_count = {"n": 0}

    def fake_rerank(question: str, chunks: list[Any], **kw: Any) -> list[Any]:
        call_count["n"] += 1
        return []

    monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
    monkeypatch.setattr("rag.graph.rerank_chunks_sync", fake_rerank)
    jev = FakeJev(_jev())
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Duree de la carte ?", "on": ON})
    assert call_count["n"] == 2
    assert state.get("retrieval_retried") is True


def test_jev_reranker_timeout_falls_back_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opted-in reranker timeout/error returns un-reranked order, no crash."""

    def fallback(question: str, chunks: list[Any], **kw: Any) -> list[Any]:
        return chunks

    monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
    monkeypatch.setattr("rag.graph.rerank_chunks_sync", fallback)
    jev = FakeJev(_jev())
    response = run_with_jev("Duree de la carte ?", [SHEET, SHEET_2], SUPPORTED, jev)
    assert response["kind"] == "answer"


# ---------------------------------------------------------------------------
# D-040 soft-routing: inferred regime unions with "general", explicit stays strict
# ---------------------------------------------------------------------------


def test_inferred_eu_regime_retrieves_only_its_regime() -> None:
    """Plan-driven retrieval regimes (data-driven exclusivity): an inferred eu_eea_swiss
    regime retrieves ONLY its own regime (eu_free_movement exclusivity), not a union."""
    jev = FakeJev(_jev(regime="eu_eea_swiss"))
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Je suis europeen, quelle carte ?", "on": ON})
    assert state["dual_regime_ids"] == ["eu_eea_swiss"]
    assert state["plan"] is not None
    assert state["plan"].retrieval_regimes == ["eu_eea_swiss"]


def test_partial_regime_unions_with_general() -> None:
    """Partial-exclusivity regimes (moroccan_1987 / tunisian_1988) ALWAYS retrieve general
    CESEDA chunks alongside the treaty chunks — the plan's retrieval_regimes union."""
    jev = FakeJev(_jev(regime="moroccan_1987"))
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Je suis marocain, quelle carte ?", "on": ON})
    assert state["dual_regime_ids"] == ["moroccan_1987", "general"]
    assert state["plan"].retrieval_regimes == ["moroccan_1987", "general"]


def test_complete_regime_rights_retrieves_treaty_only() -> None:
    """Complete-exclusivity regime (algerian_1968) on a rights question retrieves ONLY the
    treaty — the general CESEDA chunks are not unioned in."""
    jev = FakeJev(_jev(regime="algerian_1968"))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Ma femme est algerienne, quel titre ?", "on": ON})
    assert state["dual_regime_ids"] == ["algerian_1968"]
    assert state["plan"].retrieval_regimes == ["algerian_1968"]


def test_explicit_panel_regime_stays_strict() -> None:
    """Explicit nationality='algerian' in the request panel resolves the complete-
    exclusivity regime: retrieval is the treaty only, no forced union with general."""
    jev = FakeJev(_jev(regime="general"))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke(
        {"question": "Ma femme est algerienne, quel titre ?", "on": ON, "nationality": "algerian"}
    )
    assert state["dual_regime_ids"] == ["algerian_1968"]


def test_detected_treaty_regime_wins_over_jev_general() -> None:
    """H9: Jev regime='general' on a question that names an Algerian national — the
    deterministic detect_regime hit wins (Jev 'general' never erases a treaty detection),
    so the plan retrieves the algerian_1968 treaty only (complete exclusivity, rights)."""
    jev = FakeJev(_jev(regime="general"))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Je suis algerien, quelle carte ?", "on": ON})
    assert state.get("regime_id") == "algerian_1968"
    assert state["dual_regime_ids"] == ["algerian_1968"]


def test_jev_general_regime_falls_back_to_detect_regime_in_clarify() -> None:
    """H9 (clarify): with the panel regime unknown and Jev saying 'general', the
    deterministic detect_regime verdict wins, so regime_id resolves to algerian_1968."""
    jev = FakeJev(_jev(regime="general"))
    graph = build_graph(Deps(FakeRetriever([SHEET, AGREEMENT]), FakeAnswerer(SUPPORTED), jev=jev))
    state = graph.invoke({"question": "Je suis algerien, quelle carte ?", "on": ON})
    assert state.get("regime_id") == "algerian_1968"


def test_treaty_query_still_ranks_governing_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Genuine treaty query (algerian_1968 inferred): precedence.py still ranks the
    governing treaty source first even with the soft union pool — including when a
    general CESEDA chunk has a HIGHER raw retrieval score and the reranker keeps
    everything (order comes from precedence.order, re-applied after merge and rerank)."""
    # General CESEDA chunk with a higher raw score than the treaty chunk.
    ceseda = replace(SHEET, score=0.9)
    jev = FakeJev(_jev(regime="algerian_1968"))
    # Identity reranker (opt-in flag on): both chunks pass, so ordering (not pruning) is
    # under test — order comes from precedence.order, re-applied after merge and rerank.
    monkeypatch.setenv("JEV_RERANK_ENABLED", "1")
    monkeypatch.setattr("rag.graph.rerank_chunks_sync", lambda question, chunks, **kw: list(chunks))
    draft = DraftAnswer(
        False, [AnswerSentence("Le certificat dure 3 saisons.", ("treaty:accord:article-x",))]
    )
    graph = build_graph(Deps(FakeRetriever([ceseda, AGREEMENT]), FakeAnswerer(draft), jev=jev))
    state = graph.invoke(
        {"question": "Ma femme est algerienne, je suis francais, quel titre ?", "on": ON}
    )
    found = state.get("search")
    assert found is not None
    # Treaty chunk should be in the retrieved pool (soft union keeps it).
    chunk_ids = [c.id for c in found.chunks]
    assert "treaty:accord:article-x" in chunk_ids
    # The treaty chunk ranks AHEAD of the higher-raw-score general CESEDA chunk.
    assert chunk_ids.index("treaty:accord:article-x") < chunk_ids.index("fact_sheet:F1:0")
    assert chunk_ids[0] == "treaty:accord:article-x"
    # And the decision should still say agreement governs (precedence.py untouched).
    assert found.decision.governing == "agreement"


def test_salary_tool_fires_in_reference_mode_on_smic_question_without_amount() -> None:
    """A salary/SMIC question with no stated amount still invokes the salary tool in
    reference mode (gross_amount=None); an unrelated question does not invoke it."""
    from tools.runtime import ToolFact, ToolOutput
    from tools.salary import SalaryThresholdInput

    class RecordingSalaryTool:
        def __init__(self) -> None:
            self.params: list[SalaryThresholdInput] = []

        def execute(self, params: SalaryThresholdInput) -> ToolOutput:
            self.params.append(params)
            fact = ToolFact(
                id="salary:smic:reference",
                label="SMIC mensuel brut en vigueur (Publicodes)",
                value="1999.99 €/mois",  # obviously fake fixture value (rule 6)
                source_name="URSSAF Mon-Entreprise (Publicodes)",
                source_url="https://mon-entreprise.urssaf.fr/simulateurs/salaire-brut-net",
                fetched_at="2026-11-27",
            )
            return ToolOutput(
                tool_name="compute_salary_thresholds",
                card={"tool": "compute_salary_thresholds", "mode": "reference"},
                facts=(fact,),
                source_name=fact.source_name,
                source_url=fact.source_url,
                fetched_at=fact.fetched_at,
            )

    salary = RecordingSalaryTool()
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED), salary_tool=salary))
    # Turn-2 style: a follow-up asking the SMIC with no amount anywhere in the request.
    state = graph.invoke(
        {
            "question": "Et quel est le salaire minimum (SMIC) exigé ?",
            "on": ON,
            "history": [
                (
                    "Je veux obtenir un titre de séjour salarié en France",
                    "Il faut une autorisation de travail.",
                )
            ],
        }
    )
    assert state["response"]["kind"] == "answer"
    assert len(salary.params) == 1
    assert salary.params[0].gross_amount is None
    assert salary.params[0].regime_id == "general"

    # No salary intent and no amount -> the tool is not fired at all.
    salary2 = RecordingSalaryTool()
    graph2 = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED), salary_tool=salary2))
    graph2.invoke({"question": "Quelle est la durée de la carte étudiant ?", "on": ON})
    assert salary2.params == []


def test_model_declined_abstain_default_wording_unchanged_when_nothing_known() -> None:
    declined = DraftAnswer(True, [])
    response = run("je cherche du boulot en ile de france", [SHEET], declined)
    assert response["kind"] == "abstain"
    assert response["abstain_reason"] == "model_declined"
    nq = response["next_question"]
    assert nq is not None
    assert "préciser" in nq
    assert "type de poste, salaire, nationalité" in nq
    # The abstain response surfaces all genuinely missing context chips, including stage.
    assert response["missing_context"] == ["permit_type", "nationality", "stage", "city"]


def test_stage_missing_context_dropped_when_provided_and_surfaced_when_flagged() -> None:
    draft = DraftAnswer(
        False,
        [AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))],
        missing_context=("city", "stage", "nationality", "permit_type"),
    )
    without_stage = run("Quelles démarches pour mon séjour ?", [SHEET], draft)
    assert without_stage["missing_context"] == ["permit_type", "nationality", "stage", "city"]
    with_stage = run(
        "Quelles démarches pour mon séjour ?",
        [SHEET],
        draft,
        stage="working",
    )
    assert with_stage["missing_context"] == ["permit_type", "nationality", "city"]


def test_model_declined_abstain_never_asks_known_profile_fields_fr() -> None:
    declined = DraftAnswer(True, [])
    response = run(
        "je cherche du boulot en ile de france",
        [SHEET],
        declined,
        nationality="algerian",
        permit_type="employee",
    )
    assert response["abstain_reason"] == "model_declined"
    nq = response["next_question"]
    assert nq is not None and "préciser" in nq
    # Nationality and permit type are known: never asked for again.
    assert "nationalité" not in nq
    assert "titre de séjour" not in nq
    # Still asks for the genuinely missing job/salary context.
    assert "poste" in nq and "salaire" in nq
    assert response["missing_context"] == ["stage", "city"]


def test_model_declined_abstain_full_profile_asks_specific_missing_element() -> None:
    declined = DraftAnswer(True, [])
    response = run(
        "je cherche du boulot en ile de france",
        [SHEET],
        declined,
        nationality="algerian",
        permit_type="employee",
        salary_gross=42000.0,
    )
    assert response["abstain_reason"] == "model_declined"
    nq = response["next_question"]
    assert nq is not None
    assert "nationalité" not in nq
    # Profile complete -> ask for the specific missing factual element instead.
    assert "type de contrat" in nq and "intitulé du poste" in nq


def test_model_declined_abstain_english_omits_known_nationality() -> None:
    declined = DraftAnswer(True, [])
    response = run(
        "I am looking for a job in France, what do I need?",
        [SHEET],
        declined,
        nationality="algerian",
    )
    assert response["lang"] == "en"
    assert response["abstain_reason"] == "model_declined"
    nq = response["next_question"]
    assert nq is not None and "clarify" in nq
    assert "nationality" not in nq
    assert "residence permit type" in nq
    assert "type of job" in nq


def test_comparative_nationality_followup_overrides_prior_regime_and_keeps_topic() -> None:
    """Regression for multi-turn comparative follow-ups:
    T1: RECE question -> general, topic_summary_fr captured.
    T2: 'et pour un algérien ?' -> algerian_1968 (DZ).
    T3: 'un marocain ?' -> must switch to moroccan_1987 (MA) and keep RECE topic in query.
    T4: 'Je veux savoir ce qui s\'applique à eux' -> stays moroccan_1987 (MA) with RECE topic.
    """
    seen_queries: list[str] = []

    class _RecordingRetriever(FakeRetriever):
        def retrieve(
            self,
            question: str,
            filters: Filters,
            depth: int = 10,
            query_vector: Sequence[float] | None = None,
            lexical_query: str | None = None,
        ) -> RetrievalResult:
            seen_queries.append(question)
            return super().retrieve(question, filters, depth, query_vector, lexical_query)

    class _SilentExtractor:
        def extract(
            self,
            question: str,
            history: Sequence[tuple[str, str]] = (),
            known_profile: str = "",
            active_topic: str = "",
        ) -> Any:
            from rag.turn_state import TurnDelta

            return TurnDelta()

    graph = build_graph(
        Deps(
            retriever=_RecordingRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=_SilentExtractor(),
        )
    )

    q1 = (
        "Comment obtenir la carte recherche d'emploi "
        "ou création d'entreprise (RECE) après un master ?"
    )
    r1 = graph.invoke({"question": q1, "lang": "fr", "on": date(2026, 6, 1)})
    assert r1["derived"].effective_regime_id == "general"
    assert r1["conv_state"].frame is not None
    assert "RECE" in (r1["conv_state"].frame.topic_summary_fr or "")

    r2 = graph.invoke(
        {
            "question": "et pour un algérien ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": r1["conv_state"].model_dump(mode="json"),
            "history": [(q1, "Réponse RECE.")],
        }
    )
    assert r2["conv_state"].profile.nationality_iso is None
    assert r2["conv_state"].frame is not None
    assert r2["conv_state"].frame.subject_nationality_iso == "DZ"
    assert r2["derived"].effective_regime_id == "algerian_1968"
    assert "RECE" in r2["plan"].retrieval_query

    r3 = graph.invoke(
        {
            "question": "un marocain ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": r2["conv_state"].model_dump(mode="json"),
            "history": [(q1, "Réponse RECE."), ("et pour un algérien ?", "Accord 1968.")],
        }
    )
    assert r3["conv_state"].profile.nationality_iso is None
    assert r3["conv_state"].frame is not None
    assert r3["conv_state"].frame.subject_nationality_iso == "MA"
    assert r3["derived"].effective_regime_id == "moroccan_1987"
    assert r3["plan"].retrieval_regimes == ["moroccan_1987", "general"]
    assert "RECE" in r3["plan"].retrieval_query
    assert "marocain" in r3["plan"].retrieval_query.lower()

    r4 = graph.invoke(
        {
            "question": "Je veux savoir ce qui s'applique à eux",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": r3["conv_state"].model_dump(mode="json"),
            "history": [
                (q1, "Réponse RECE."),
                ("et pour un algérien ?", "Accord 1968."),
                ("un marocain ?", "Accord 1987 + CESEDA."),
            ],
        }
    )
    assert r4["conv_state"].frame is not None
    assert r4["conv_state"].frame.subject_nationality_iso == "MA"
    assert r4["derived"].effective_regime_id == "moroccan_1987"
    assert "RECE" in r4["plan"].retrieval_query


def test_expired_permit_handoff_attaches_grounded_general_rules() -> None:
    """Expired-permit handoff pairs the urgent lawyer notice + F31969 link with grounded
    general-rule sentences from indexed official texts (Inform + Protect)."""
    state = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED))).invoke(
        {
            "question": "My student permit expired 10 days ago. Will I get an OQTF?",
            "on": ON,
        }
    )
    response = state["response"]
    assert (response["kind"], response["reason"]) == ("handoff", "expired_permit")
    assert response["links"][0]["url"] == (
        "https://www.service-public.gouv.fr/particuliers/vosdroits/F31969"
    )
    assert len(response["sentences"]) == 2
    assert response["sentences"][1]["sources"] == [1]
    assert response["sources"][0]["url"] == "https://example.test/F1"
    assert len(response["blocks"]) == 2
    assert response["blocks"][1]["heading"] == "General rules (for information only)"


def test_refusal_appeal_handoff_attaches_grounded_general_rules() -> None:
    """Live refusal/appeal handoff pairs the urgent lawyer notice + F31969/Telerecours links
    with grounded general-rule sentences from indexed official texts."""
    state = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED))).invoke(
        {
            "question": "The prefecture refused my permit renewal, how do I appeal?",
            "on": ON,
        }
    )
    response = state["response"]
    assert (response["kind"], response["reason"]) == ("handoff", "refusal_appeal")
    urls = [link["url"] for link in response["links"]]
    assert urls[0] == "https://www.service-public.gouv.fr/particuliers/vosdroits/F31969"
    assert urls[1] == "https://citoyens.telerecours.fr/"
    assert len(response["sentences"]) == 2
    assert len(response["sources"]) == 1


def test_jev_companion_noul_truth_table_comparative_focus_and_snapback() -> None:
    """Option 2 truth table:
    1. Companion Noul (`mentions_subject_nationality >= 0.70`) blocks extractor skip and
       drives `frame.subject_regime_override` on extractor fallback without mutating sticky
       `profile.nationality_iso` (including treaty -> general reset on Brazilians).
    2. Extractor comparative ISO (`MA`, `SN`, `CH`) sets `frame.subject_nationality_iso`
       while keeping `profile.nationality_iso = "DZ"` sticky.
    3. While a comparative focus is active, snap-back turns ("Et pour moi ?") never skip
       extraction even when Jev reports `continue` + low Noul, so `CLEAR` restores `DZ`.
    4. Uncertain Noul band (0.30..0.70) overrides only when `regime_probabilities >= 0.80`.
    """
    from rag.turn_state import TurnDelta

    class _ScriptedExtractor:
        def __init__(self, delta: TurnDelta) -> None:
            self._delta = delta
            self.calls = 0

        def extract(
            self,
            question: str,
            history: Sequence[tuple[str, str]] = (),
            known_profile: str = "",
            active_topic: str = "",
        ) -> Any:
            self.calls += 1
            return self._delta

    class _FixedJev:
        def __init__(
            self,
            regime: str,
            *,
            noul: float,
            reg_prob: float = 0.90,
            turn_relation: str = "continue",
        ) -> None:
            self._regime = regime
            self._noul = noul
            self._reg_prob = reg_prob
            self._turn_relation = turn_relation

        def classify(
            self,
            question: str,
            previous_question: str | None = None,
            *,
            known_profile: str = "",
            active_topic: str = "",
        ) -> JevRouting:
            return JevRouting(
                domain="immigration",
                stage="renewing",
                regime=self._regime,  # type: ignore[arg-type]
                topic="procedure",
                handoff=False,
                personal=False,
                regime_probabilities={self._regime: self._reg_prob},
                turn_relation=self._turn_relation,
                updates_profile=0.05,
                needs_slot_extraction=0.05,
                mentions_subject_nationality=self._noul,
                confidences={
                    "subject_regime": self._reg_prob,
                    "turn_relation": 0.95,
                    "mentions_subject_nationality": self._noul,
                },
            )

    dz_state = {
        "profile": {"nationality_iso": "DZ", "current_permit": "student"},
        "frame": {
            "domain": "immigration",
            "subject_permit": "student",
            "stage": "renewing",
            "intent_topic": "procedure",
            "topic_summary_fr": "renouvellement titre de séjour étudiant",
        },
    }

    # 1. Comparative typo ("maroccains") via extractor -> frame focus MA, profile stays DZ.
    ext_ma = _ScriptedExtractor(TurnDelta(subject_nationality_iso="MA"))
    r_ma = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=ext_ma,
            jev=_FixedJev("moroccan_1987", noul=0.99, reg_prob=0.92),
        )
    ).invoke(
        {
            "question": "Et pour les maroccains, la meme procédure ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": dz_state,
            "history": [("Précision : Algérienne (Accord 1968)", "Accord 1968.")],
        }
    )
    assert ext_ma.calls == 1
    assert r_ma["conv_state"].profile.nationality_iso == "DZ"
    assert r_ma["conv_state"].frame is not None
    assert r_ma["conv_state"].frame.subject_nationality_iso == "MA"
    assert r_ma["derived"].effective_regime_id == "moroccan_1987"
    assert r_ma["response"]["regime_id"] == "moroccan_1987"

    # 2. Snap-back ("Et pour moi ?") while comparative focus MA is active: must NOT skip
    #    extractor even though Jev says continue + low Noul -> CLEAR restores DZ.
    ext_clear = _ScriptedExtractor(TurnDelta(subject_nationality_iso="CLEAR"))
    r_back = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=ext_clear,
            jev=_FixedJev("algerian_1968", noul=0.04, reg_prob=0.85, turn_relation="continue"),
        )
    ).invoke(
        {
            "question": "Et pour moi ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": r_ma["conv_state"].model_dump(mode="json"),
            "history": [("Et pour les maroccains, la meme procédure ?", "Accord 1987.")],
        }
    )
    assert ext_clear.calls == 1
    assert not r_back.get("extract_skipped")
    assert r_back["conv_state"].profile.nationality_iso == "DZ"
    assert r_back["conv_state"].frame is not None
    assert r_back["conv_state"].frame.subject_nationality_iso is None
    assert r_back["derived"].effective_regime_id == "algerian_1968"

    # 3. Treaty -> general reset on extractor timeout/empty: Jev Noul=0.99 + regime=general
    #    sets subject_regime_override="general", actively clearing inherited DZ for this turn.
    ext_empty = _ScriptedExtractor(TurnDelta())
    r_br = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=ext_empty,
            jev=_FixedJev("general", noul=0.99, reg_prob=0.93),
        )
    ).invoke(
        {
            "question": "Et pour un brésilien ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": dz_state,
            "history": [("Précision : Algérienne (Accord 1968)", "Accord 1968.")],
        }
    )
    assert ext_empty.calls == 1
    assert r_br["conv_state"].profile.nationality_iso == "DZ"
    assert r_br["conv_state"].frame is not None
    assert r_br["conv_state"].frame.subject_regime_override == "general"
    assert r_br["derived"].effective_regime_id == "general"

    # 4. Uncertain band (0.30..0.70): high regime probability (>=0.80) overrides; low stays on DZ.
    r_unc_hi = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=_ScriptedExtractor(TurnDelta()),
            jev=_FixedJev("eu_eea_swiss", noul=0.55, reg_prob=0.88),
        )
    ).invoke(
        {
            "question": "Et pour les helvètes ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": dz_state,
            "history": [("Précision : Algérienne (Accord 1968)", "Accord 1968.")],
        }
    )
    assert r_unc_hi["derived"].effective_regime_id == "eu_eea_swiss"
    assert r_unc_hi["conv_state"].profile.nationality_iso == "DZ"

    r_unc_lo = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=_ScriptedExtractor(TurnDelta()),
            jev=_FixedJev("eu_eea_swiss", noul=0.50, reg_prob=0.60),
        )
    ).invoke(
        {
            "question": "Et sinon pour la suite ?",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": dz_state,
            "history": [("Précision : Algérienne (Accord 1968)", "Accord 1968.")],
        }
    )
    assert r_unc_lo["derived"].effective_regime_id == "algerian_1968"


def test_missing_context_never_reasks_permit_type_when_current_permit_set_on_continue() -> None:
    """Regression: after Turn 1 leaves `frame.subject_permit=None`, selecting a permit via
    `ui_edits={"current_permit": "student"}` on Turn 2 (`continue`) populates
    `profile.current_permit`; `_missing_context` must never re-ask for `permit_type` even
    when the answerer or Jev still flags `permit_type`."""
    from rag.turn_state import TurnDelta

    class _EmptyExtractor:
        def extract(
            self,
            question: str,
            history: Sequence[tuple[str, str]] = (),
            known_profile: str = "",
            active_topic: str = "",
        ) -> Any:
            return TurnDelta()

    class _JevFlagsPermit:
        def classify(
            self,
            question: str,
            previous_question: str | None = None,
            *,
            known_profile: str = "",
            active_topic: str = "",
        ) -> JevRouting:
            return JevRouting(
                domain="immigration",
                stage="renewing",
                regime="general",
                topic="procedure",
                handoff=False,
                personal=True,
                missing_critical_context=0.90,
                missing_field="permit_type",
                turn_relation="continue",
                confidences={"turn_relation": 0.90, "subject_regime": 0.90},
            )

    draft_flags_permit = DraftAnswer(
        False,
        [AnswerSentence("Le renouvellement se fait en ligne.", ("fact_sheet:F1:0",))],
        missing_context=("permit_type",),
    )
    prior_state = {
        "profile": {},
        "frame": {
            "domain": "immigration",
            "subject_permit": None,
            "stage": "renewing",
            "intent_topic": "procedure",
            "topic_summary_fr": "Je renouvle, comment faire ?",
        },
    }
    res = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(draft_flags_permit),
            extractor=_EmptyExtractor(),
            jev=_JevFlagsPermit(),
        )
    ).invoke(
        {
            "question": "Précision : Étudiant",
            "lang": "fr",
            "on": date(2026, 6, 1),
            "state": prior_state,
            "ui_edits": {"current_permit": "student"},
            "history": [("Je renouvle, comment faire ?", "Précisez votre titre.")],
        }
    )
    assert res["conv_state"].profile.current_permit == "student"
    assert res["permit_type"] == "student"
    assert "permit_type" not in res["response"]["missing_context"]


def test_tunisian_3turn_resident_employer_change_and_paris_docs() -> None:
    """Regression for the 3-turn Tunisian chat:
    1. Turn 1 ("carte de résident de 10 ans") classifies as `resident`, never `pluriannual`.
    2. Turn 2 ("Et si je change d'employeur avant le renouvellement ?") under partial-exclusivity
       `tunisian_1988` with a full 10-chunk regime pack preserves general-law employer-change
       chunks alongside the residual clause (Article 11) and treaty articles.
    3. Turn 3 ("Quels documents faut-il pour déposer le dossier à Paris ?") enriches retrieval
       with `carte de résident de 10 ans` (never `carte de séjour pluriannuelle`)."""
    from rag.turn_state import TurnDelta

    tn_art3 = RetrievedChunk(
        id="treaty:accord-franco-tunisien-1988:article-3:0",
        source_type="treaty",
        source_id="accord-franco-tunisien-1988:article-3",
        title="Accord franco-tunisien 1988 — Article 3",
        url="https://example.test/tn-art3",
        text="Titre de séjour salarié tunisien et titre de 10 ans après 3 ans fictif.",
        nationality_scope="tunisian",
        authority="official",
        score=0.92,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )
    tn_art11 = RetrievedChunk(
        id="treaty:accord-franco-tunisien-1988:article-11:0",
        source_type="treaty",
        source_id="accord-franco-tunisien-1988:article-11",
        title="Accord franco-tunisien 1988 — Article 11",
        url="https://example.test/tn-art11",
        text=(
            "Les dispositions de l'Accord ne font pas obstacle à la législation française fictive."
        ),
        nationality_scope="tunisian",
        authority="official",
        score=0.90,
        lexical_rank=2,
        vector_rank=2,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )
    extra_tn_treaties = [
        RetrievedChunk(
            id=f"treaty:accord-franco-tunisien-1988:article-{n}:0",
            source_type="treaty",
            source_id=f"accord-franco-tunisien-1988:article-{n}",
            title=f"Accord franco-tunisien 1988 — Article {n}",
            url=f"https://example.test/tn-art{n}",
            text=f"Disposition fictive article {n}.",
            nationality_scope="tunisian",
            authority="official",
            score=0.85,
            lexical_rank=3,
            vector_rank=3,
            fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
        )
        for n in (1, 5, 7)
    ]
    f15898_employer = RetrievedChunk(
        id="fact_sheet:F15898:6",
        source_type="fact_sheet",
        source_id="F15898",
        title="Travail d'un étranger en France : carte de séjour - salarié/travailleur temporaire",
        url="https://example.test/F15898",
        text=(
            "En cas de changement d'employeur, une nouvelle autorisation de travail "
            "est requise fictivement."
        ),
        nationality_scope="all",
        authority="official",
        score=0.95,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )
    f2208_docs = RetrievedChunk(
        id="fact_sheet:F2208:4",
        source_type="fact_sheet",
        source_id="F2208",
        title="Carte de résident de 10 ans d'un étranger en France",
        url="https://example.test/F2208",
        text=(
            "Pièces justificatives pour déposer une demande de carte de résident de 10 ans fictive."
        ),
        nationality_scope="all",
        authority="official",
        score=0.96,
        lexical_rank=1,
        vector_rank=1,
        fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
    )
    full_work_pack = [
        tn_art3,
        *[
            RetrievedChunk(
                id=f"treaty:accord-franco-tunisien-1988:protocole-2008-item-{i}:0",
                source_type="treaty",
                source_id=f"accord-franco-tunisien-1988:protocole-2008-item-{i}",
                title=f"Protocole 2008 — item {i}",
                url=f"https://example.test/p{i}",
                text=f"Clause protocole fictive {i}.",
                nationality_scope="tunisian",
                authority="official",
                score=0.0,
                lexical_rank=None,
                vector_rank=None,
                fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
            for i in range(4)
        ],
        *[
            RetrievedChunk(
                id=f"law:L522{i}:0",
                source_type="law",
                source_id=f"L522{i}",
                title=f"Code du travail R. 5221-{i}",
                url=f"https://example.test/l{i}",
                text=f"Article travail fictif {i}.",
                nationality_scope="all",
                authority="official",
                score=0.0,
                lexical_rank=None,
                vector_rank=None,
                fetched_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
            for i in range(5)
        ],
    ]
    assert len(full_work_pack) == 10

    class _RecordingRetriever:
        def __init__(self, chunks: list[RetrievedChunk]) -> None:
            self._chunks = chunks
            self.queries: list[str] = []

        def retrieve(
            self,
            question: str,
            filters: Filters,
            depth: int = 10,
            query_vector: Sequence[float] | None = None,
            lexical_query: str | None = None,
        ) -> RetrievalResult:
            self.queries.append(question)
            found = [
                c
                for c in self._chunks
                if c.nationality_scope in filters.nationality_scopes
                and (filters.source_types is None or c.source_type in filters.source_types)
            ]
            return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])

    class _SeqExtractor:
        def __init__(self, deltas: list[TurnDelta]) -> None:
            self._deltas = list(deltas)

        def extract(
            self,
            question: str,
            history: Sequence[tuple[str, str]] = (),
            known_profile: str = "",
            active_topic: str = "",
        ) -> TurnDelta:
            return self._deltas.pop(0) if self._deltas else TurnDelta()

    class _SeqJev:
        def __init__(self, routings: list[JevRouting]) -> None:
            self._routings = list(routings)

        def classify(
            self,
            question: str,
            previous_question: str | None = None,
            *,
            known_profile: str = "",
            active_topic: str = "",
        ) -> JevRouting:
            return self._routings.pop(0)

    class _FakePackSource:
        def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]:
            return list(full_work_pack)

    class _RecordingAnswerer:
        def __init__(self) -> None:
            self.seen_questions: list[str] = []
            self.seen_chunk_ids: list[list[str]] = []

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
            self.seen_questions.append(question)
            self.seen_chunk_ids.append([c.id for c in chunks])
            return DraftAnswer(
                False,
                [AnswerSentence("Réponse fictive étayée.", (chunks[0].id,))],
            )

    retriever = _RecordingRetriever(
        [tn_art3, tn_art11, *extra_tn_treaties, f15898_employer, f2208_docs]
    )
    answerer = _RecordingAnswerer()
    extractor = _SeqExtractor(
        [
            TurnDelta(
                profile_patch={"nationality_iso": "TN", "current_permit": "employee"},
                domain="immigration",
                subject_permit="resident",
                stage="settling",
                intent_topic="rights",
            ),
            TurnDelta(
                domain="immigration",
                stage="working",
                intent_topic="rights",
                search_query_fr="changement employeur titre de séjour salarié",
            ),
            TurnDelta(
                profile_patch={"commune_code": "75056"},
                domain="immigration",
                intent_topic="procedure",
                search_query_fr="documents dossier carte de résident 10 ans Paris",
            ),
        ]
    )
    jev = _SeqJev(
        [
            _jev(
                regime="tunisian_1988",
                stage="settling",
                topic="rights",
                turn_relation="pivot",
                turn_conf=0.95,
                updates_profile=0.95,
                topic_conf=0.95,
                stage_conf=0.95,
                regime_conf=0.95,
            ),
            _jev(
                regime="tunisian_1988",
                stage="working",
                topic="rights",
                turn_relation="continue",
                turn_conf=0.70,  # below skip threshold so extractor runs
                updates_profile=0.10,
                topic_conf=0.95,
                stage_conf=0.95,
                regime_conf=0.95,
            ),
            _jev(
                regime="tunisian_1988",
                stage="settling",
                topic="procedure",
                turn_relation="continue",
                turn_conf=0.95,
                updates_profile=0.95,
                needs_slot_extraction=0.95,
                topic_conf=0.95,
                stage_conf=0.95,
                regime_conf=0.95,
            ),
        ]
    )
    graph = build_graph(
        Deps(
            retriever=retriever,
            answerer=answerer,
            extractor=extractor,
            jev=jev,
            pack_source=_FakePackSource(),
        )
    )

    q1 = (
        "Je suis Tunisien, salarié en France depuis 3 ans. "
        "Puis-je demander une carte de résident de 10 ans ?"
    )
    # Also verify the deterministic permit-type fallback (no extractor) classifies as `resident`.
    from rag.graph import _detect_permit_type

    assert _detect_permit_type(q1) == "resident"
    r1 = graph.invoke({"question": q1, "lang": "fr", "on": ON})
    assert r1["conv_state"].profile.nationality_iso == "TN"
    assert r1["conv_state"].profile.current_permit == "employee"
    assert r1["conv_state"].frame.subject_permit == "resident"
    assert r1["permit_type"] == "resident"
    assert r1["derived"].effective_regime_id == "tunisian_1988"

    q2 = "Et si je change d'employeur avant le renouvellement ?"
    r2 = graph.invoke(
        {
            "question": q2,
            "lang": "fr",
            "on": ON,
            "state": r1["conv_state"].model_dump(mode="json"),
            "history": [(q1, "Réponse fictive étayée.")],
        }
    )
    turn2_chunks = set(answerer.seen_chunk_ids[1])
    assert tn_art3.id in turn2_chunks
    assert tn_art11.id in turn2_chunks
    assert f15898_employer.id in turn2_chunks

    q3 = "Quels documents faut-il pour déposer le dossier à Paris ?"
    retriever_count_before_t3 = len(retriever.queries)
    r3 = graph.invoke(
        {
            "question": q3,
            "lang": "fr",
            "on": ON,
            "state": r2["conv_state"].model_dump(mode="json"),
            "history": [
                (q1, "Réponse fictive étayée."),
                (q2, "Réponse fictive étayée."),
            ],
        }
    )
    assert r3["conv_state"].profile.commune_code == "75056"
    assert r3["permit_type"] == "resident"
    t3_queries = retriever.queries[retriever_count_before_t3:]
    assert all("pluriannuelle" not in q.lower() for q in t3_queries)
    assert any("carte de résident de 10 ans" in q.lower() for q in t3_queries)
    assert "carte de séjour pluriannuelle" not in answerer.seen_questions[2].lower()
    assert "carte de résident de 10 ans" in answerer.seen_questions[2].lower()


def test_ground_subject_permit_keeps_grounded_cross_permit_and_fixes_ungrounded_mislabel() -> None:
    """Generic permit grounding in `clarify()` across `_PERMIT_TYPE_PATTERNS`:
    - Grounded cross-permit ("étudiant -> salarié"): extractor's `employee` IS mentioned in the
      question and is kept untouched (never overwritten by the earlier `student` match).
    - Ungrounded LLM mislabel ("salarié -> carte de résident" where extractor emits
      `pluriannual`): `pluriannual` is absent from the question, so the literally named target
      permit (`resident`, excluding `current_permit="employee"`) wins."""
    from rag.turn_state import TurnDelta

    class _FixedDeltaExtractor:
        def __init__(self, delta: TurnDelta) -> None:
            self._delta = delta

        def extract(
            self,
            question: str,
            history: Sequence[tuple[str, str]] = (),
            known_profile: str = "",
            active_topic: str = "",
        ) -> TurnDelta:
            return self._delta

    # 1. Grounded cross-permit: "étudiant -> salarié" stays "employee".
    g_cross = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=_FixedDeltaExtractor(
                TurnDelta(
                    profile_patch={"current_permit": "student"},
                    domain="immigration",
                    subject_permit="employee",
                    stage="job_offer",
                    intent_topic="rights",
                )
            ),
        )
    )
    r_cross = g_cross.invoke(
        {
            "question": "Je suis étudiant, quelles sont les règles de la carte salarié ?",
            "lang": "fr",
            "on": ON,
        }
    )
    assert r_cross["conv_state"].profile.current_permit == "student"
    assert r_cross["conv_state"].frame.subject_permit == "employee"
    assert r_cross["permit_type"] == "employee"

    # 2. Ungrounded LLM mislabel: extractor emits "pluriannual" for "carte de résident de 10 ans".
    g_mislabel = build_graph(
        Deps(
            retriever=FakeRetriever([SHEET]),
            answerer=FakeAnswerer(SUPPORTED),
            extractor=_FixedDeltaExtractor(
                TurnDelta(
                    profile_patch={"nationality_iso": "TN", "current_permit": "employee"},
                    domain="immigration",
                    subject_permit="pluriannual",
                    stage="settling",
                    intent_topic="rights",
                )
            ),
        )
    )
    r_mislabel = g_mislabel.invoke(
        {
            "question": (
                "Je suis Tunisien, salarié en France depuis 3 ans. "
                "Puis-je demander une carte de résident de 10 ans ?"
            ),
            "lang": "fr",
            "on": ON,
        }
    )
    assert r_mislabel["conv_state"].profile.current_permit == "employee"
    assert r_mislabel["conv_state"].frame.subject_permit == "resident"
    assert r_mislabel["permit_type"] == "resident"
