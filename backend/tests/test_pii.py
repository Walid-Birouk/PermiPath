"""Tests for pre-API PII redaction (`guardrails.pii`, AGENTS.md rule 5)."""

from datetime import date

import pytest

from evals.golden_set import load_golden_set, set_path
from guardrails.pii import scrub_pii
from rag.graph import Deps, build_graph
from tests.test_graph import SHEET, SUPPORTED, FakeAnswerer, FakeRetriever


@pytest.mark.parametrize(
    ("raw", "expected_token", "category"),
    [
        ("Contact me at student.test@example.org for renewal.", "[EMAIL]", "email"),
        ("Mon IBAN est FR76 3000 6000 0112 3456 7890 189.", "[IBAN]", "iban"),
        ("Mon NIR 1 99 05 75 123 456 78 est-il requis ?", "[NIR]", "nir"),
        ("Mon numéro étranger 9912345678 expire bientôt.", "[AGDREF]", "agdref"),
        ("Mon AGDREF n° 1234567890 est en cours.", "[AGDREF]", "agdref"),
        ("Appelez-moi au 06 12 34 56 78 pour mon titre.", "[PHONE]", "phone"),
        ("My French number is +33 6 12 34 56 78.", "[PHONE]", "phone"),
    ],
)
def test_scrub_pii_masks_structured_identifiers(
    raw: str, expected_token: str, category: str
) -> None:
    result = scrub_pii(raw)
    assert expected_token in result.text
    assert category in result.redacted


@pytest.mark.parametrize(
    "legal_question",
    [
        "Puis-je travailler 964 heures par an avec une carte étudiant ?",
        "Le salaire minimum est-il de 39 582 € brut pour le passeport talent ?",
        "Que dit l'article L422-1 du CESEDA et l'accord du 27 décembre 1968 ?",
        "Combien coûte le timbre fiscal de 225 € et la décision n° 500835 ?",
    ],
)
def test_scrub_pii_preserves_legal_figures(legal_question: str) -> None:
    result = scrub_pii(legal_question)
    assert result.text == legal_question
    assert result.redacted == ()


def test_scrub_pii_has_no_false_positives_on_golden_set() -> None:
    golden = load_golden_set(set_path("golden"))
    for item in golden.items:
        result = scrub_pii(item.question)
        assert result.redacted == (), f"{item.id}: unexpected PII match {result.redacted}"


def test_graph_scrubs_pii_before_retrieval_and_generation() -> None:
    seen_questions: list[str] = []

    class CapturingRetriever(FakeRetriever):
        def retrieve(self, question, filters, depth=10, query_vector=None, lexical_query=None):  # type: ignore[no-untyped-def]
            seen_questions.append(question)
            return super().retrieve(question, filters, depth, query_vector, lexical_query)

    class CapturingAnswerer(FakeAnswerer):
        def answer(  # type: ignore[no-untyped-def]
            self,
            question,
            lang,
            chunks,
            decision,
            rules=(),
            history=(),
            tool_facts=(),
            dossier=None,
            pack_chunk_ids=(),
        ):
            seen_questions.append(question)
            return super().answer(
                question,
                lang,
                chunks,
                decision,
                rules,
                history,
                tool_facts,
                dossier=dossier,
                pack_chunk_ids=pack_chunk_ids,
            )

    graph = build_graph(Deps(CapturingRetriever([SHEET]), CapturingAnswerer(SUPPORTED)))
    graph.invoke(
        {
            "question": "Durée de la carte pour alice@example.org (06 12 34 56 78) ?",
            "on": date(2026, 11, 29),
        }
    )
    assert seen_questions
    for q in seen_questions:
        assert "alice@example.org" not in q
        assert "06 12 34 56 78" not in q
        assert "[EMAIL]" in q and "[PHONE]" in q
