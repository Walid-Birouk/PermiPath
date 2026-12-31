from dataclasses import dataclass, field
from datetime import date

import pytest

from rag.precedence import (
    PARTIAL_TREATY_CANDIDATES,
    PrecedenceDecision,
    decide,
    load_regimes,
    merge,
    order,
    regime_for_iso,
    topic_of,
    unindexed_agreement_for_iso,
)
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.search import MAX_PER_SOURCE, MAX_PER_TREATY, diversify, search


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


def test_law_chunks_never_trigger_bilateral_treaty_precedence() -> None:
    # The consolidated arrêté (arrete-2021-04-01-autorisation-travail) is indexed as `law`
    # since 2026-12-11: under an agreement-governing decision only `treaty` chunks lead.
    decision = PrecedenceDecision("agreement", "rights", "algerian_1968", "algerian")
    chunks = [
        C("arrete", "law", "all"),
        C("agreement", "treaty", "algerian"),
    ]
    assert [c.name for c in order(chunks, decision)] == ["agreement", "arrete"]


def test_agreement_ordering_puts_treaty_strictly_ahead_of_case_law() -> None:
    # The court decision arrives first in retrieval order but must never lead the treaty.
    decision = PrecedenceDecision("agreement", "rights", "algerian_1968", "algerian")
    chunks = [
        C("ruling-first", "case_law", "algerian"),
        C("treaty-second", "treaty", "algerian"),
    ]
    assert [c.name for c in order(chunks, decision)] == ["treaty-second", "ruling-first"]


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
    # Fact sheets are capped at MAX_PER_FACT_SHEET (2), lower than the default cap: the rest of
    # the limit backfills from the overflow.
    from rag.search import MAX_PER_FACT_SHEET

    assert MAX_PER_FACT_SHEET == 2
    assert [c.id for c in result] == [
        "fact_sheet:F2728:0",
        "fact_sheet:F2728:1",
        "fact_sheet:F2229:0",
        "fact_sheet:F16922:0",
        "fact_sheet:F2728:2",
        "fact_sheet:F2728:3",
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
# EU free-movement retrieval leak fix (out-of-regime immigration chunks)
# -------------------------------------------------------------------------------------------


def _scoped_chunk(name: str, source_type: str, scope: str, domain: str) -> RetrievedChunk:
    return RetrievedChunk(
        f"{source_type}:{name}:0",
        source_type,
        name,
        f"Titre {name}",
        f"https://example.test/{name}",
        "Texte fictif.",
        scope,
        "official",
        0.9,
        1,
        1,
        domain=domain,
    )


def test_search_eu_regime_drops_general_immigration_chunks_when_eu_sources_present() -> None:
    pool = [
        _scoped_chunk("eu-directive", "eu_directive", "eu_eea", "immigration"),
        _scoped_chunk("eu-sheet", "fact_sheet", "eu_eea", "immigration"),
        _scoped_chunk("ceseda-salarie", "law", "all", "immigration"),
        _scoped_chunk("F1234", "fact_sheet", "all", "immigration"),
    ]
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Does an EU citizen need a residence permit to work in France?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="eu_eea_swiss",
    )
    assert result.decision.regime_id == "eu_eea_swiss"
    ids = [c.source_id for c in result.chunks]
    assert "eu-directive" in ids and "eu-sheet" in ids
    # General third-country immigration chunks (scope "all") leak out of the EU pool.
    assert "ceseda-salarie" not in ids and "F1234" not in ids


def test_search_eu_regime_keeps_non_immigration_domains_for_eu_citizens() -> None:
    pool = [
        _scoped_chunk("eu-directive", "eu_directive", "eu_eea", "immigration"),
        _scoped_chunk("smic-sheet", "fact_sheet", "all", "labor"),
        _scoped_chunk("tax-sheet", "fact_sheet", "all", "tax"),
        _scoped_chunk("ceseda-salarie", "law", "all", "immigration"),
    ]
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Does an EU citizen need a residence permit to work in France?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="eu_eea_swiss",
    )
    ids = [c.source_id for c in result.chunks]
    # Labor/tax evidence still reaches EU citizens; only the immigration leak is dropped.
    assert "smic-sheet" in ids and "tax-sheet" in ids
    assert "ceseda-salarie" not in ids


def test_search_keeps_all_chunks_without_eu_governed_sources_or_non_eu_regime() -> None:
    pool = [
        _scoped_chunk("ceseda-salarie", "law", "all", "immigration"),
        _scoped_chunk("F1234", "fact_sheet", "all", "immigration"),
    ]
    # EU regime but no EU-governed chunk in the pool: nothing is dropped.
    retriever = _SearchRetriever(list(pool))
    eu = search(
        retriever,
        "Does an EU citizen need a residence permit to work in France?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="eu_eea_swiss",
    )
    assert sorted(c.source_id for c in eu.chunks) == ["F1234", "ceseda-salarie"]
    # A non-EU regime never triggers the filter.
    general = _SearchRetriever(list(pool))
    other = search(
        general,
        "Un étudiant peut-il travailler ?",
        algerian=False,
        on=date(2026, 12, 6),
    )
    assert sorted(c.source_id for c in other.chunks) == ["F1234", "ceseda-salarie"]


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
    francophone = {"SN", "CI", "ML", "CM", "GA", "CG", "BF", "BJ", "TG", "MR", "NE", "CF"}
    assert set(table) == francophone | {"GB", "MC", "AD"}
    assert all(table[code].startswith("Accord bilatéral franco-") for code in francophone)
    assert "Brexit" in table["GB"]
    assert "monégasque" in table["MC"]
    assert "andorran" in table["AD"]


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
        "Quels documents pour une carte de séjour pluriannuelle salarié pour un Algérien ?",
        "Où déposer une demande de carte de résident longue durée-UE pour un Algérien ?",
        "Quels documents pour une convention d'accueil chercheur pour un Algérien ?",
        "Où déposer une demande de famille accompagnante pour un Algérien ?",
    ):
        decision = decide(question, algerian=True, regime_id="algerian_1968", nationality_iso="DZ")
        assert decision.asks_non_applicable is True, question
        assert decision.governing == "agreement", question
        assert decision.topic == "rights", question


def test_non_applicable_patterns_avoid_chercheur_d_emploi_and_bare_longue_duree() -> None:
    for question in (
        "Où déposer une inscription comme chercheur d'emploi pour un Algérien ?",
        "Quels documents pour les chercheurs d\u2019emploi algériens ?",
        "Quels documents pour un contrat longue durée en tant qu'Algérien ?",
        "Où déposer une demande de séjour longue durée pour un Algérien ?",
    ):
        decision = decide(question, algerian=True, regime_id="algerian_1968", nationality_iso="DZ")
        assert decision.asks_non_applicable is False, question
        assert decision.topic == "procedure", question
        assert decision.governing == "general", question


def test_non_applicable_permits_exact_parity_between_regimes_yaml_and_python_maps() -> None:
    """Every `non_applicable_permits` key across all regimes in `sources/regimes.yaml` must have
    an exact 1:1 match in both `precedence._NON_APPLICABLE_PATTERNS` and
    `graph._NON_APPLICABLE_PERMIT_SHEETS` (catches both missing and stale keys)."""
    from rag.graph import _NON_APPLICABLE_PERMIT_SHEETS
    from rag.precedence import _NON_APPLICABLE_PATTERNS

    yaml_permits = {
        permit for regime in load_regimes().values() for permit in regime.non_applicable_permits
    }
    assert yaml_permits, "expected at least one non_applicable_permit in sources/regimes.yaml"
    assert set(_NON_APPLICABLE_PATTERNS) == yaml_permits
    assert set(_NON_APPLICABLE_PERMIT_SHEETS) == yaml_permits


def test_multi_regime_merge_enforces_max_per_source_and_fact_sheet_caps() -> None:
    """When dual-regime search merges pools across two regimes, a shared source must still
    obey `MAX_PER_SOURCE` (and `MAX_PER_FACT_SHEET` for fact sheets) in the final result."""
    from collections.abc import Sequence

    from rag.search import MAX_PER_FACT_SHEET, MAX_PER_SOURCE

    class _PerRegimeRetriever:
        def retrieve(
            self,
            question: str,
            filters: Filters,
            depth: int = 10,
            query_vector: Sequence[float] | None = None,
            lexical_query: str | None = None,
        ) -> RetrievalResult:
            # Regime 1 ("algerian" included) returns chunks 0..3 of shared fact sheet F2728
            # and law L1; regime 2 ("all" only) returns distinct chunks 4..7 of the SAME
            # sources. Without post-merge `diversify`, merged chunks would contain 4 F2728
            # chunks (> MAX_PER_FACT_SHEET=2) and 8 L1 chunks (> MAX_PER_SOURCE=4).
            offset = 0 if "algerian" in filters.nationality_scopes else 4
            chunks: list[RetrievedChunk] = []
            for i in range(4):
                idx = offset + i
                chunks.append(
                    RetrievedChunk(
                        id=f"fact_sheet:F2728:{idx}",
                        source_type="fact_sheet",
                        source_id="F2728",
                        title=f"F2728 chunk {idx}",
                        url="https://example.test/F2728",
                        text=f"Texte {idx}",
                        nationality_scope="all",
                        authority="official",
                        score=1.0 - idx * 0.01,
                        lexical_rank=idx + 1,
                        vector_rank=idx + 1,
                    )
                )
                chunks.append(
                    RetrievedChunk(
                        id=f"law:L1:{idx}",
                        source_type="law",
                        source_id="L1",
                        title=f"L1 chunk {idx}",
                        url="https://example.test/L1",
                        text=f"Loi {idx}",
                        nationality_scope="all",
                        authority="official",
                        score=0.9 - idx * 0.01,
                        lexical_rank=idx + 1,
                        vector_rank=idx + 1,
                    )
                )
            # Distinct lower-ranked competing sources so diversity caps do not need to backfill
            # from overflow (without post-merge `diversify`, F2728 + L1 crowd them all out).
            for j in range(5):
                other_id = f"F300{offset + j}"
                chunks.append(
                    RetrievedChunk(
                        id=f"fact_sheet:{other_id}:0",
                        source_type="fact_sheet",
                        source_id=other_id,
                        title=f"{other_id} title",
                        url=f"https://example.test/{other_id}",
                        text=f"Autre fiche {other_id}",
                        nationality_scope="all",
                        authority="official",
                        score=0.5 - j * 0.01,
                        lexical_rank=10 + j,
                        vector_rank=10 + j,
                    )
                )
            return RetrievalResult(chunks[:depth], 1, len(chunks), len(chunks), [0.1])

    result = search(
        _PerRegimeRetriever(),
        "Où déposer une demande d'autorisation de travail ?",
        algerian=True,
        on=date(2026, 12, 6),
        depth=10,
        retrieval_regimes=["algerian_1968", "general"],
    )
    f2728_count = sum(1 for c in result.chunks if c.source_id == "F2728")
    l1_count = sum(1 for c in result.chunks if c.source_id == "L1")
    other_count = sum(1 for c in result.chunks if c.source_id.startswith("F300"))
    assert len(result.chunks) == 10
    assert f2728_count <= MAX_PER_FACT_SHEET
    assert l1_count <= MAX_PER_SOURCE
    assert other_count == 10 - f2728_count - l1_count and other_count >= 4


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


# -------------------------------------------------------------------------------------------
# Treaty instrument cap, retrieval query / journey stage plumbing, non-applicable flag
# -------------------------------------------------------------------------------------------


def _treaty_chunk(article: str, scope: str = "algerian") -> RetrievedChunk:
    return RetrievedChunk(
        f"treaty:accord:{article}",
        "treaty",
        f"accord:{article}",
        "Accord franco-algérien",
        "https://example.test/accord",
        "Texte fictif.",
        scope,
        "official",
        0.9,
        1,
        1,
    )


def _sheet_chunk(source_id: str) -> RetrievedChunk:
    return RetrievedChunk(
        f"fact_sheet:{source_id}:0",
        "fact_sheet",
        source_id,
        f"Titre {source_id}",
        f"https://example.test/{source_id}",
        "Texte fictif.",
        "all",
        "official",
        0.5,
        2,
        2,
    )


def test_diversify_caps_treaty_chunks_per_instrument_and_backfills() -> None:
    articles = [_treaty_chunk(f"article-{i}") for i in range(5)]
    # All five provisions share the instrument "accord": at most MAX_PER_TREATY are kept when
    # enough other sources pass, and each article still counts as its own source_ref.
    pool = [*articles, *[_sheet_chunk(f"F{i}") for i in range(8)]]
    result = diversify(pool, limit=10, max_per_source=4, max_per_treaty=MAX_PER_TREATY)
    assert len(result) == 10
    assert sum(c.source_type == "treaty" for c in result) == MAX_PER_TREATY
    # Backfill: with no other source to fill the limit, the overflow provisions come back.
    assert len(diversify(articles, limit=5, max_per_treaty=MAX_PER_TREATY)) == 5
    # Without the cap every provision of one instrument may stay in the pool.
    assert len(diversify(articles, limit=5)) == 5


@dataclass
class _SearchRetriever:
    """Records every (question, lexical_query, filters) fetch; returns chunks like the real one."""

    chunks: list[RetrievedChunk]
    questions: list[str] = field(default_factory=list)
    lexical_queries: list[str | None] = field(default_factory=list)
    filters: list[Filters] = field(default_factory=list)
    depths: list[int] = field(default_factory=list)

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: object = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        self.questions.append(question)
        self.lexical_queries.append(lexical_query)
        self.filters.append(filters)
        self.depths.append(depth)
        found = [
            c
            for c in self.chunks
            if c.nationality_scope in filters.nationality_scopes
            and (filters.source_types is None or c.source_type in filters.source_types)
        ]
        return RetrievalResult(found[:depth], 5, len(found), len(found), [0.1])


def _search_pool() -> list[RetrievedChunk]:
    return [
        *[_treaty_chunk(f"article-{i}") for i in range(5)],
        *[_sheet_chunk(f"F{i}") for i in range(8)],
    ]


def test_search_sends_question_to_fetches_and_lexical_query_to_lexical_side() -> None:
    question = "Can an Algerian student switch from a student permit to a salaried one?"
    fr_query = "changement de statut étudiant vers salarié"
    retriever = _SearchRetriever(_search_pool())
    result = search(
        retriever,
        question,
        algerian=True,
        on=date(2026, 12, 6),
        regime_id="algerian_1968",
        stage="job_offer",
        retrieval_query=fr_query,
    )
    # The agreement branch fetches main + treaty top-up + case-law top-up: all three carry
    # the original question (the vector side always embeds it) and the French retrieval
    # query goes only to the lexical side, never as the main query.
    assert retriever.questions == [question, question, question]
    assert retriever.lexical_queries == [fr_query, fr_query, fr_query]
    assert len(retriever.filters) == 3
    assert all(f.journey_stages == ("job_offer",) for f in retriever.filters)
    # The precedence decision still runs on the question itself (rights -> agreement).
    assert result.decision.governing == "agreement"
    assert result.decision.topic == "rights"


def test_search_without_a_retrieval_query_never_passes_the_lexical_keyword() -> None:
    question = "Un étudiant peut-il travailler ?"
    retriever = _SearchRetriever(_search_pool())
    search(retriever, question, algerian=False, on=date(2026, 12, 6))
    # No lexical_query keyword at all: backward-compatible with fakes that do not accept it.
    assert retriever.questions == [question]
    assert retriever.lexical_queries == [None]
    blank = _SearchRetriever(_search_pool())
    search(blank, question, algerian=False, on=date(2026, 12, 6), retrieval_query="   ")
    assert blank.questions == [question]
    assert blank.lexical_queries == [None]


def test_search_caps_treaty_provisions_in_the_final_pool() -> None:
    retriever = _SearchRetriever(_search_pool())
    result = search(
        retriever,
        "Un étudiant algérien peut-il obtenir un certificat de résidence salarié ?",
        algerian=True,
        on=date(2026, 12, 6),
        regime_id="algerian_1968",
    )
    assert result.decision.governing == "agreement"
    assert result.decision.exclusivity == "complete"
    # The five provisions of the same instrument cannot crowd out the procedure sheets.
    assert sum(c.source_type == "treaty" for c in result.chunks) == MAX_PER_TREATY


def test_search_caps_large_fact_sheets_lower_in_the_final_pool() -> None:
    def flood(source_id: str, count: int) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                f"fact_sheet:{source_id}:{i}",
                "fact_sheet",
                source_id,
                f"Titre {source_id}",
                f"https://example.test/{source_id}",
                "Texte fictif.",
                "all",
                "official",
                0.9 - i * 0.01,
                i + 1,
                i + 1,
            )
            for i in range(count)
        ]

    # A large fact sheet (F2728) floods the ranking; with enough other sources available the
    # source-type-aware cap keeps at most MAX_PER_FACT_SHEET of its chunks in the final pool.
    from rag.search import MAX_PER_FACT_SHEET

    pool = [*flood("F2728", 6), *[_sheet_chunk(f"F{i}") for i in range(10)]]
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Comment renouveler un titre de séjour ?",
        algerian=False,
        on=date(2026, 12, 6),
    )
    per_source = [c for c in result.chunks if c.source_id == "F2728"]
    assert len(per_source) == MAX_PER_FACT_SHEET
    assert MAX_PER_FACT_SHEET == 2
    assert MAX_PER_SOURCE == 4  # legal texts (treaty/law/case_law) keep the default cap


def test_decision_exclusivity_is_data_driven_from_the_regime() -> None:
    complete = decide("Un Algérien peut-il travailler ?", regime_id="algerian_1968")
    assert complete.exclusivity == "complete"
    partial = decide("Un ressortissant tunisien peut-il travailler ?", regime_id="tunisian_1988")
    assert partial.exclusivity == "partial"
    moroccan = decide("Un Marocain peut-il travailler ?", regime_id="moroccan_1987")
    assert moroccan.exclusivity == "partial"
    # No treaty regime matches: the default is "none" (also for EU free movement).
    general = decide("Un étudiant peut-il travailler ?", algerian=False)
    assert general.exclusivity == "none"
    eu = decide("Does an EU citizen need a permit?", regime_id="eu_eea_swiss")
    assert eu.exclusivity == "none"
    plain = PrecedenceDecision("general", None)
    assert plain.exclusivity == "none"


def test_search_without_stage_or_retrieval_query_keeps_the_previous_behaviour() -> None:
    question = "Un étudiant peut-il travailler ?"
    retriever = _SearchRetriever([])
    search(retriever, question, algerian=False, on=date(2026, 12, 6))
    assert retriever.questions == [question]
    assert retriever.filters[0].journey_stages is None
    # A blank retrieval query falls back to the question, never to an empty string.
    blank = _SearchRetriever([])
    search(blank, question, algerian=False, on=date(2026, 12, 6), retrieval_query="   ")
    assert blank.questions == [question]


def test_decide_flags_non_applicable_permits_and_not_status_changes() -> None:
    rece = decide(
        "Quels documents pour la carte RECE après un master ?",
        algerian=True,
        regime_id="algerian_1968",
        nationality_iso="DZ",
    )
    assert rece.asks_non_applicable is True
    talent = decide(
        "Un Algérien peut-il obtenir le passeport talent ?",
        algerian=True,
        regime_id="algerian_1968",
    )
    assert talent.asks_non_applicable is True
    # A change of status into a certificate the agreement provides is NOT an absent permit.
    status = decide(
        "Comment un étudiant algérien peut-il changer de statut vers salarié ?",
        algerian=True,
        regime_id="algerian_1968",
    )
    assert status.asks_non_applicable is False
    assert status.governing == "agreement" and status.topic == "rights"
    # Default off, also outside the treaty regimes.
    plain = PrecedenceDecision("general", None)
    assert plain.asks_non_applicable is False
    general = decide("Combien d'heures puis-je travailler ?", algerian=False)
    assert general.asks_non_applicable is False


# -------------------------------------------------------------------------------------------
# Balanced dual-bucket selection under partial exclusivity (Tunisia 1988 / Morocco 1987)
# -------------------------------------------------------------------------------------------


def _partial_treaty_chunk(prefix: str, article: int, scope: str) -> RetrievedChunk:
    source_id = f"{prefix}:article-{article}"
    return RetrievedChunk(
        f"treaty:{source_id}",
        "treaty",
        source_id,
        "Accord fictif",
        f"https://example.test/{source_id}",
        "Texte fictif.",
        scope,
        "official",
        0.9,
        1,
        1,
    )


_TN = "accord-franco-tunisien-1988"
_MA = "accord-franco-marocain-1987"


def _partial_pool(treaty_articles: tuple[int, ...], sheets: int) -> list[RetrievedChunk]:
    return [
        *(_partial_treaty_chunk(_TN, a, "tunisian") for a in treaty_articles),
        *(_sheet_chunk(f"F{i}") for i in range(sheets)),
    ]


def test_partial_rights_question_keeps_four_treaty_and_six_general_at_depth_ten() -> None:
    # The residual clause (article 11) sits outside the top 4 treaty chunks and must still
    # be kept, replacing the last bucket slot.
    pool = _partial_pool((1, 2, 3, 4, 5, 11), sheets=16)
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Un ressortissant tunisien peut-il changer de statut vers salarié ?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="tunisian_1988",
    )
    assert result.decision.governing == "agreement"
    assert result.decision.exclusivity == "partial"
    # Main fetch (max(depth * 2, 40)), wide partial-treaty supplement, case-law supplement.
    assert retriever.depths == [40, PARTIAL_TREATY_CANDIDATES, 2]
    treaty = [c for c in result.chunks if c.source_type == "treaty"]
    general = [c for c in result.chunks if c.source_type != "treaty"]
    assert len(treaty) == 4
    assert "accord-franco-tunisien-1988:article-11" in [c.source_id for c in treaty]
    assert len(general) == 6


def test_partial_bucket_backfills_at_depth_twenty_when_general_runs_short() -> None:
    pool = _partial_pool((1, 2, 3, 4, 5, 11), sheets=10)
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Un ressortissant tunisien peut-il changer de statut vers salarié ?",
        algerian=False,
        on=date(2026, 12, 6),
        depth=20,
        regime_id="tunisian_1988",
    )
    treaty = [c for c in result.chunks if c.source_type == "treaty"]
    assert retriever.depths[0] == 40
    # 4 treaty bucket slots + 10 general + backfill of the 2 remaining treaty articles.
    assert len(result.chunks) == 16
    assert len(treaty) == 6
    assert "accord-franco-tunisien-1988:article-11" in [c.source_id for c in treaty]


def test_partial_bucket_scales_to_two_treaty_slots_at_depth_five() -> None:
    pool = _partial_pool((1, 2, 3, 4, 5, 11), sheets=8)
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Un ressortissant tunisien peut-il changer de statut vers salarié ?",
        algerian=False,
        on=date(2026, 12, 6),
        depth=5,
        regime_id="tunisian_1988",
    )
    treaty = [c for c in result.chunks if c.source_type == "treaty"]
    assert len(result.chunks) == 5
    assert len(treaty) == 2
    assert [c.source_id for c in treaty] == [
        "accord-franco-tunisien-1988:article-1",
        "accord-franco-tunisien-1988:article-11",
    ]
    assert sum(c.source_type != "treaty" for c in result.chunks) == 3


def test_partial_bucket_never_duplicates_the_residual_clause() -> None:
    # Article 11 already sits in the top treaty chunks: no replacement, no duplicate.
    pool = _partial_pool((1, 11, 2, 3, 4), sheets=8)
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Un ressortissant tunisien peut-il changer de statut vers salarié ?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="tunisian_1988",
    )
    ids = [c.id for c in result.chunks]
    assert ids.count("treaty:accord-franco-tunisien-1988:article-11") == 1


def test_partial_bucket_keeps_the_moroccan_residual_clause_article_9() -> None:
    pool = [
        *(_partial_treaty_chunk(_MA, a, "moroccan") for a in (1, 2, 3, 4, 5, 9)),
        *(_sheet_chunk(f"F{i}") for i in range(12)),
    ]
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        "Un Marocain peut-il travailler en France ?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="moroccan_1987",
    )
    treaty_ids = [c.source_id for c in result.chunks if c.source_type == "treaty"]
    assert len(treaty_ids) == 4
    assert "accord-franco-marocain-1987:article-9" in treaty_ids


# -------------------------------------------------------------------------------------------
# LLM-driven topic override (intent_topic) with the non-applicable-permit guard
# -------------------------------------------------------------------------------------------


def test_topic_override_replaces_the_regex_topic_fallback() -> None:
    # No procedural marker in the question: only the LLM-extracted topic makes it procedure.
    question = "Un ressortissant tunisien peut-il changer de statut vers salarié ?"
    assert decide(question, regime_id="tunisian_1988").topic == "rights"
    overridden = decide(question, regime_id="tunisian_1988", topic_override="procedure")
    assert overridden.topic == "procedure"
    assert overridden.governing == "general"


def test_non_applicable_permits_guard_beats_the_procedure_topic_override() -> None:
    # Complete exclusivity (Algeria): a "talent" question forces rights even when the
    # extractor labelled the turn procedural.
    decision = decide(
        "Quels documents pour le passeport talent pour un Algérien ?",
        algerian=True,
        regime_id="algerian_1968",
        topic_override="procedure",
    )
    assert decision.asks_non_applicable is True
    assert decision.topic == "rights" and decision.governing == "agreement"


def test_search_forwards_topic_override_to_decide() -> None:
    retriever = _SearchRetriever(_partial_pool((1, 11), sheets=6))
    result = search(
        retriever,
        "Un ressortissant tunisien peut-il changer de statut vers salarié ?",
        algerian=False,
        on=date(2026, 12, 6),
        regime_id="tunisian_1988",
        topic_override="procedure",
    )
    # Procedure: the general sources govern, no treaty/case-law supplement is fetched.
    assert result.decision.topic == "procedure"
    assert result.decision.governing == "general"
    assert retriever.depths == [40]


def test_max_per_treaty_is_three_and_keeps_the_third_algerian_article() -> None:
    assert MAX_PER_TREATY == 3
    retriever = _SearchRetriever(_search_pool())
    result = search(
        retriever,
        "Un étudiant algérien peut-il obtenir un certificat de résidence salarié ?",
        algerian=True,
        on=date(2026, 12, 6),
        regime_id="algerian_1968",
    )
    kept = [c.id for c in result.chunks if c.source_type == "treaty"]
    assert len(kept) == 3
    assert "treaty:accord:article-2" in kept  # the 3rd-ranked article survives the cap


def test_search_result_pool_chunks_capture_the_pre_precedence_pool() -> None:
    retriever = _SearchRetriever(_search_pool())
    result = search(
        retriever,
        "Un étudiant algérien peut-il obtenir un certificat de résidence salarié ?",
        algerian=True,
        on=date(2026, 12, 6),
        regime_id="algerian_1968",
    )
    assert isinstance(result.pool_chunks, tuple)
    pool_ids = [c.id for c in result.pool_chunks]
    # The pool holds the merged main + treaty + case-law fetches before ordering and caps:
    # every treaty article fetched is in the pool even though only 3 survive in `chunks`.
    assert len(pool_ids) > len(result.chunks)
    assert all(c.id in pool_ids for c in result.chunks)
    assert sum(c.source_type == "treaty" for c in result.pool_chunks) == 5


def test_search_resists_single_sheet_flooding_at_depth_ten() -> None:
    flood_chunks = [
        RetrievedChunk(
            f"fact_sheet:F2728:{i}",
            "fact_sheet",
            "F2728",
            "Autorisation de travail",
            "https://example.test/F2728",
            "Texte fictif.",
            "all",
            "official",
            0.9 - i * 0.01,
            i + 1,
            i + 1,
        )
        for i in range(25)
    ]
    secondary_specs = (
        ("law", "LEGIARTI000042771530"),
        ("law", "LEGIARTI000018495606"),
        ("fact_sheet", "F2229"),
        ("law", "LEGIARTI000042771556"),
        ("fact_sheet", "F16922"),
        ("fact_sheet", "F2231"),
    )
    other_chunks = [
        RetrievedChunk(
            f"{st}:{sid}:0",
            st,
            sid,
            f"Titre {sid}",
            f"https://example.test/{sid}",
            "Texte fictif.",
            "all",
            "official",
            0.6 - idx * 0.01,
            26 + idx,
            26 + idx,
        )
        for idx, (st, sid) in enumerate(secondary_specs)
    ]
    retriever = _SearchRetriever([*flood_chunks, *other_chunks])
    result = search(
        retriever,
        "When is an employer exempt from the labour-market test?",
        algerian=False,
        on=date(2026, 12, 7),
        depth=10,
    )
    refs = [c.source_ref for c in result.chunks]
    assert retriever.depths == [40]
    assert len(result.chunks) == 10
    assert sum(ref == "fact_sheet:F2728" for ref in refs) == MAX_PER_SOURCE
    for st, sid in secondary_specs:
        assert f"{st}:{sid}" in refs


# -------------------------------------------------------------------------------------------
# governed_domains: declarative legal-framework map (Batch 3)
# -------------------------------------------------------------------------------------------

NATURALISATION_Q = "Je suis algérien, j'ai un titre de 10 ans, je veux demander la naturalisation"


def test_governed_domains_are_loaded_from_regimes_yaml() -> None:
    regimes = load_regimes()
    assert regimes["general"].governed_domains == ()
    for rid in ("algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss"):
        assert regimes[rid].governed_domains == ("immigration", "labor")


def test_decide_falls_back_to_general_when_domain_is_outside_governed_domains() -> None:
    decision = decide(
        NATURALISATION_Q, regime_id="algerian_1968", nationality_iso="DZ", domain="civil_status"
    )
    assert decision == PrecedenceDecision("general", None, "general", "all")


@pytest.mark.parametrize(
    "regime_id", ["algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss"]
)
def test_decide_domain_gate_applies_to_every_treaty_or_eu_regime(regime_id: str) -> None:
    gated = decide(NATURALISATION_Q, regime_id=regime_id, domain="civil_status")
    assert (gated.governing, gated.topic, gated.regime_id, gated.nationality_scope) == (
        "general",
        None,
        "general",
        "all",
    )


@pytest.mark.parametrize("domain", [None, "immigration", "labor"])
def test_decide_keeps_treaty_precedence_for_governed_or_absent_domains(
    domain: str | None,
) -> None:
    question = "Un étudiant algérien peut-il travailler pendant ses études ?"
    baseline = decide(question, regime_id="algerian_1968", nationality_iso="DZ")
    gated = decide(question, regime_id="algerian_1968", nationality_iso="DZ", domain=domain)
    assert gated == baseline
    assert gated.governing == "agreement" and gated.regime_id == "algerian_1968"


def test_domain_gated_decision_does_not_promote_regime_sheets_over_civil_status_sources() -> None:
    chunks = [
        C("f2213", "fact_sheet"),  # civil_status sheet, scope all
        C("code-civil-21-17", "law"),  # Code civil, scope all
        C("f2257", "fact_sheet", "algerian"),
    ]
    gated = decide(NATURALISATION_Q, regime_id="algerian_1968", domain="civil_status")
    # General decision: topic None -> priority 0 for every chunk, retrieval order kept,
    # so F2257 no longer outranks F2213 / Code civil 21-17.
    assert [c.name for c in order(chunks, gated)] == ["f2213", "code-civil-21-17", "f2257"]
    ungated = decide(NATURALISATION_Q, regime_id="algerian_1968")
    assert [c.name for c in order(chunks, ungated)] == ["f2257", "f2213", "code-civil-21-17"]


def test_search_forwards_domain_to_decide() -> None:
    pool = [
        _scoped_chunk("F2213", "fact_sheet", "all", "civil_status"),
        _scoped_chunk("F2257", "fact_sheet", "algerian", "immigration"),
    ]
    retriever = _SearchRetriever(pool)
    result = search(
        retriever,
        NATURALISATION_Q,
        algerian=True,
        on=date(2026, 12, 8),
        regime_id="algerian_1968",
        domain="civil_status",
    )
    assert result.decision == PrecedenceDecision("general", None, "general", "all")
    # Under the general regime the algerian-scoped F2257 is not even fetched.
    assert [c.source_id for c in result.chunks] == ["F2213"]
