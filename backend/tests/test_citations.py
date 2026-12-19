"""Chunk texts and figures are made up for the test (AGENTS.md, rule 6)."""

import pytest

from rag.abstain import abstain_reason
from rag.citations import AnswerSentence, CheckedAnswer, check, figures

CHUNKS = {
    "c1": "Le plafond fictif est de 12 345,5 unités par an, soit 77 % du total.",
    "c2": "La démarche fictive se fait en ligne dans un délai de 9 jours.",
}


def S(text: str, *ids: str) -> AnswerSentence:
    return AnswerSentence(text, ids)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12 345,5 unités", {"12345.5"}),
        ("12345.50", {"12345.5"}),
        ("77 % et 9 jours", {"77", "9"}),
        ("article L. 422-1", {"422", "1"}),
        ("aucun chiffre", set()),
        ("09 jours", {"9"}),
        ("39" + chr(0x00A0) + "582 € et 2" + chr(0x202F) + "800,53 €", {"39582", "2800.53"}),
    ],
)
def test_figures_are_normalised(text: str, expected: set[str]) -> None:
    assert figures(text) == expected


def test_supported_sentences_are_kept_in_order() -> None:
    result = check(
        [S("Le plafond est de 12345,5 unités.", "c1"), S("En ligne, sous 9 jours.", "c2")], CHUNKS
    )
    assert [s.chunk_ids for s in result.kept] == [("c1",), ("c2",)]
    assert result.dropped == []
    assert result.cited_chunk_ids == ["c1", "c2"]


@pytest.mark.parametrize(
    ("sentence", "reason"),
    [
        (S("Une phrase sans source."), "no_citation"),
        (S("Une source inventée.", "c9"), "unknown_chunk"),
        (S("Le plafond est de 15 000 unités.", "c1"), "figure_not_in_source"),
    ],
)
def test_unsupported_sentences_are_dropped_with_a_reason(
    sentence: AnswerSentence, reason: str
) -> None:
    result = check([sentence], CHUNKS)
    assert result.kept == []
    assert result.dropped[0].reason == reason


def test_figure_in_another_retrieved_source_keeps_the_sentence_and_cites_it() -> None:
    """The figure exists in the pool but not in the chunks the sentence cites: the sentence
    is kept and the supporting source is appended to its citations (the old behaviour —
    dropping it — turned faithful sentences into false 'figure_not_in_source' drops)."""
    result = check([S("Le délai est de 9 jours.", "c1")], CHUNKS)
    assert result.dropped == []
    assert [s.chunk_ids for s in result.kept] == [("c1", "c2")]
    assert result.cited_chunk_ids == ["c1", "c2"]


def test_figures_absent_from_all_retrieved_sources_still_drop() -> None:
    """A figure no retrieved source states (hallucinated or computed) keeps dropping."""
    result = check([S("Le plafond est de 15 000 unités.", "c1"), S("Puis 4 jours.", "c1")], CHUNKS)
    assert result.kept == []
    assert [d.reason for d in result.dropped] == ["figure_not_in_source", "figure_not_in_source"]
    assert result.dropped[0].detail == "15000"
    assert result.dropped[1].detail == "4"


def test_abstain_gate() -> None:
    supported = check([S("En ligne.", "c2")], CHUNKS)
    unsupported = check([S("Le plafond est de 1 unité.", "c2")], CHUNKS)
    assert abstain_reason(0, False, None) == "no_retrieval"
    assert abstain_reason(3, True, supported) == "model_declined"
    assert abstain_reason(3, False, unsupported) == "no_supported_sentence"
    assert abstain_reason(3, False, CheckedAnswer([], [])) == "no_supported_sentence"
    assert abstain_reason(3, False, supported) is None


def G(text: str, role: str = "gap") -> AnswerSentence:
    return AnswerSentence(text, (), role=role)  # type: ignore[arg-type]


def test_gap_and_clarify_survive_figure_free_with_empty_chunk_ids() -> None:
    result = check(
        [
            S("En ligne.", "c2"),
            G("Les sources ne précisent pas ce point."),
            AnswerSentence("Quel est le montant exact ?", (), role="clarify"),
        ],
        CHUNKS,
    )
    assert result.dropped == []
    assert [s.role for s in result.kept] == ["claim", "gap", "clarify"]
    # Surviving gap/clarify sentences are forced to empty chunk_ids: no fake citation badge.
    assert result.kept[1].chunk_ids == ()
    assert result.kept[2].chunk_ids == ()
    assert result.cited_chunk_ids == ["c2"]


def test_at_most_one_gap_and_one_clarify_survive() -> None:
    result = check(
        [
            G("Premier écart."),
            G("Second écart."),
            AnswerSentence("Première question ?", (), role="clarify"),
            AnswerSentence("Seconde question ?", (), role="clarify"),
        ],
        CHUNKS,
    )
    assert [s.role for s in result.kept] == ["gap", "clarify"]
    assert [d.reason for d in result.dropped] == ["duplicate_non_claim", "duplicate_non_claim"]


def test_gap_or_clarify_with_any_figure_is_dropped() -> None:
    result = check(
        [
            G("Les sources ne donnent pas de délai de 3 jours."),
            G("Les sources ne parlent pas d'un délai de trois mois."),
            AnswerSentence("Is the fee 888 euros?", (), role="clarify"),
            AnswerSentence("Do you earn at least 2 000 €?", (), role="clarify"),
        ],
        CHUNKS,
    )
    assert result.kept == []
    assert [d.reason for d in result.dropped] == ["figure_not_in_source"] * 4


def test_gap_or_clarify_alone_never_satisfies_the_abstain_gate() -> None:
    only_gap = check([G("Les sources ne précisent pas cela.")], CHUNKS)
    assert [s.role for s in only_gap.kept] == ["gap"]
    assert abstain_reason(3, False, only_gap) == "no_supported_sentence"
    mixed = check([S("En ligne.", "c2"), G("Les sources ne précisent pas le reste.")], CHUNKS)
    assert abstain_reason(3, False, mixed) is None


@pytest.mark.parametrize(
    ("words", "number"),
    [
        ("douze", 12),
        ("dix-huit", 18),
        ("dix-neuf", 19),
        ("vingt-et-un", 21),
        ("vingt-deux", 22),
        ("soixante-dix", 70),
        ("soixante-et-onze", 71),
        ("quatre-vingts", 80),
        ("quatre-vingt-dix-huit", 98),
    ],
)
def test_french_number_words(words: str, number: int) -> None:
    from rag.citations import word_number

    assert word_number(words) == number


def test_number_words_in_sources_support_digits_but_not_other_figures() -> None:
    chunks = {
        "law": "La durée fictive ne peut excéder douze mois, renouvelable quatre-vingt-dix jours."
    }
    kept = check(
        [S("La durée ne peut excéder 12 mois.", "law"), S("Puis 90 jours.", "law")], chunks
    )
    assert len(kept.kept) == 2
    dropped = check([S("La durée ne peut excéder 18 mois.", "law")], chunks)
    assert dropped.dropped[0].reason == "figure_not_in_source"
    # Words in the sentence are not figures by default: `figures()` reads digits; the
    # `check` sentence side opts into French number words (`number_words=True`).
    assert figures("douze mois") == set()


def test_french_word_figure_in_sentence_is_checked_against_sources() -> None:
    """A spelled-out French figure in a generated sentence passes only when a cited
    source states it — as words or as the matching digits (both sides read number words)."""
    word_form = check(
        [S("La durée est de douze mois.", "s")], {"s": "une durée fictive de douze mois"}
    )
    assert word_form.dropped == []
    assert len(word_form.kept) == 1
    digits = check([S("La durée est de douze mois.", "s")], {"s": "une durée fictive de 12 mois"})
    assert digits.dropped == []
    assert len(digits.kept) == 1


def test_french_word_figure_absent_from_sources_drops_the_sentence() -> None:
    """A spelled-out French figure no retrieved source states (in any form) drops the
    sentence with figure_not_in_source."""
    result = check([S("La durée est de douze mois.", "s")], {"s": "un délai fictif de 18 mois"})
    assert result.kept == []
    assert result.dropped[0].reason == "figure_not_in_source"
    assert result.dropped[0].detail == "12"


def test_articles_and_neuf_are_not_numbers() -> None:
    assert figures("un délai, une carte, un titre neuf", number_words=True) == set()


def test_un_before_a_unit_is_one() -> None:
    assert figures("valable un an, renouvelable", number_words=True) == {"1"}
    assert figures("une semaine", number_words=True) == {"1"}
    assert "1" not in figures("un titre, une carte", number_words=True)


@pytest.mark.parametrize(
    ("sentence_text", "source_text"),
    [
        ("La durée est de 4 ans.", "La durée fictive est de quatre ans."),
        ("Un délai de 18 mois.", "un délai fictif de dix-huit mois"),
        ("Le montant est de 2,846.02 €.", "Le montant fictif est de 2 846,02 €."),
        ("Le montant est de 2.846,02 €.", "Le montant fictif est de 2 846,02 €."),
        ("Un total de 120 euros.", "un total fictif de cent vingt euros"),
        ("Un délai de 9 mois.", "un délai fictif de neuf mois"),
        ("Il faut 1000 euros.", "il faut fictivement mille euros"),
        ("Une durée de 2.5 ans.", "une durée fictive de deux ans et demi"),
        ("You may work four years.", "Vous pouvez travailler quatre ans fictifs."),
        ("Un taux de 10%.", "Un taux fictif de 10 %."),
    ],
)
def test_equivalent_figure_representations_pass(sentence_text: str, source_text: str) -> None:
    """Digit/word and separator-style variants of the same figure are equivalent."""
    result = check([S(sentence_text, "s")], {"s": source_text})
    assert result.dropped == []
    assert len(result.kept) == 1


def test_dot_thousands_candidates_match_both_readings() -> None:
    """A bare `2.846` reads as dot-thousands (2846) or a decimal (2.846): either reading
    of the answer matches either reading of the source, and `figures()` keeps reporting
    the primary (thousands) reading."""
    assert figures("2.846,02 €") == {"2846.02"}
    assert figures("1.897") == {"1897"}
    assert check([S("Soit 2.846 unités.", "s")], {"s": "un total fictif de 2846 unités"}).kept
    assert check([S("Soit 2846 unités.", "s")], {"s": "un total fictif de 2.846 unités"}).kept


def test_prompt_labels_and_fiche_ids_are_not_figures() -> None:
    """Prompt labels (S1, R2, T3) and service-public fiche ids (F2231) are identifiers:
    their digits must not count as unsupported figures."""
    assert figures("La source S1 le confirme.") == set()
    assert figures("Voir la fiche F2231 (labels R2, T3, S12).") == set()
    result = check(
        [S("Voir la fiche F2231 (source S1).", "s")], {"s": "Texte fictif sans chiffre."}
    )
    assert result.dropped == []
    assert len(result.kept) == 1


@pytest.mark.parametrize(
    ("sentence_text", "source_text", "detail"),
    [
        # Rounded figure: the source states a different, precise amount.
        ("Le plafond est de 1 800 €.", "Le plafond fictif est de 1 798,73 €.", "1800"),
        # Invented figure: no retrieved source states it.
        ("Un total de 42 unités.", "Un total fictif de 41 unités.", "42"),
        # Computed annualisation: the source only states the monthly amount.
        ("Soit 21 600 € par an.", "Un plafond mensuel fictif de 1 800 €.", "21600"),
    ],
)
def test_absent_or_computed_figures_still_drop(
    sentence_text: str, source_text: str, detail: str
) -> None:
    """Genuinely hallucinated, rounded or computed figures keep dropping with
    'figure_not_in_source' — the looser attribution never rescues them."""
    result = check([S(sentence_text, "s")], {"s": source_text})
    assert result.kept == []
    assert result.dropped[0].reason == "figure_not_in_source"
    assert result.dropped[0].detail == detail


def test_figure_fallback_picks_single_best_source_and_skips_excluded() -> None:
    """When multiple chunks mention the same small figure (e.g. '1'), fallback appends only
    the single highest-ranked in-regime source rather than stuffing every matching chunk."""
    pool = {
        "excluded_talent": "Carte talent valable 1 an.",
        "c1": "Règle générale sans chiffre.",
        "c2": "Certificat valable 1 an.",
        "c3": "Autre fiche qui mentionne 1 an aussi.",
        "c4": "Encore une fiche avec 1 an.",
    }
    result = check(
        [S("Ce certificat est valable 1 an.", "c1")],
        pool,
        excluded_fallback_ids={"excluded_talent"},
    )
    assert result.dropped == []
    assert result.kept[0].chunk_ids == ("c1", "c2")


def test_sanitise_summary_keeps_grounded_and_drops_invented_figures() -> None:
    from rag.citations import sanitise_summary

    kept = sanitise_summary(
        "The online renewal takes place within 9 jours. Expect to pay 999 € in extra fees.",
        CHUNKS,
        has_claims=True,
    )
    assert kept == "The online renewal takes place within 9 jours."
    assert sanitise_summary("All figures match 9 jours.", CHUNKS, has_claims=False) is None
    assert sanitise_summary("Invented 42 € only.", CHUNKS, has_claims=True) is None


def test_sanitise_summary_preserves_paragraph_breaks_and_drops_bad_sentences() -> None:
    from rag.citations import sanitise_summary

    multi = (
        "Direct takeaway without figures.\n\n"
        "The window is 9 jours. Invented 999 € fee.\n\n"
        "Only invented 42 € here.\n\n"
        "Practical closing reminder."
    )
    kept = sanitise_summary(multi, CHUNKS, has_claims=True)
    assert kept == (
        "Direct takeaway without figures.\n\nThe window is 9 jours.\n\nPractical closing reminder."
    )
