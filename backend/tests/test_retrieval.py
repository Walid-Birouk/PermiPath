"""Hybrid retrieval against Postgres (TEST_DATABASE_URL). Texts are made up for the test."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from db.models import EMBEDDING_DIM, Chunk, ChunkTerm
from rag.embeddings import EmbeddingBatch, EmbeddingError
from rag.retrieval import Filters, HybridRetriever

pytestmark = pytest.mark.db


def _unit(axis: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIM
    vector[axis] = 1.0
    return vector


@dataclass
class AxisEmbedder:
    """Embeds every question as the unit vector of `axis`."""

    axis: int
    model: str = "fake-embed"

    def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        return EmbeddingBatch([_unit(self.axis) for _ in texts], prompt_tokens=7)


def _chunk(chunk_id: str, text: str, axis: int, **meta: object) -> Chunk:
    return Chunk(
        id=f"fact_sheet:{chunk_id}:0",
        source_type=meta.pop("source_type", "fact_sheet"),
        source_id=chunk_id,
        chunk_index=0,
        title=f"Fiche {chunk_id}",
        url=f"https://example.test/{chunk_id}",
        text=text,
        lang="fr",
        journey_stages=meta.pop("journey_stages", ["arriving"]),
        fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
        content_hash=chunk_id,
        embedding=_unit(axis),
        **meta,
    )


def _refresh_bm25(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SELECT refresh_bm25_stats()"))


@pytest.fixture
def engine(migrated_engine: Engine) -> Engine:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk("A", "Le passeport du voyageur imaginaire est vert.", axis=0),
                _chunk("B", "La licorne administrative remplit un formulaire bleu.", axis=1),
                _chunk(
                    "ALG",
                    "Le voyageur imaginaire algérien remplit un formulaire jaune.",
                    axis=1,
                    nationality_scope="algerian",
                ),
                _chunk(
                    "OLD",
                    "Ancienne règle du voyageur imaginaire.",
                    axis=0,
                    in_force_to=date(2020, 1, 1),
                ),
                _chunk("PREF", "Liste du voyageur imaginaire.", axis=0, prefecture="Nowhere"),
            ]
        )
    _refresh_bm25(migrated_engine)
    return migrated_engine


def test_rankings_are_fused_and_ids_resolved(engine: Engine) -> None:
    retriever = HybridRetriever(engine, AxisEmbedder(axis=1))
    result = retriever.retrieve(
        "formulaire licorne", Filters(in_force_on=date(2026, 6, 1)), depth=5
    )
    refs = [c.source_ref for c in result.chunks]
    # B matches both rankings; A only the vector ranking (orthogonal, lower similarity).
    assert refs[0] == "fact_sheet:B"
    top = result.chunks[0]
    assert top.lexical_rank == 1 and top.vector_rank == 1
    assert top.url == "https://example.test/B" and "licorne" in top.text
    # `domain` rides along from the chunks table (server default "immigration").
    assert top.domain == "immigration"
    assert result.embedding_tokens == 7


def test_lexical_query_matches_any_term(engine: Engine) -> None:
    retriever = HybridRetriever(engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0})
    result = retriever.retrieve("passeport inexistantmot", Filters(), depth=5)
    assert [c.source_ref for c in result.chunks] == ["fact_sheet:A"]


def test_algerian_sources_need_the_algerian_scope(engine: Engine) -> None:
    retriever = HybridRetriever(engine, AxisEmbedder(axis=1))
    default = {c.source_id for c in retriever.retrieve("formulaire", Filters(), 10).chunks}
    algerian = {
        c.source_id
        for c in retriever.retrieve(
            "formulaire", Filters(nationality_scopes=("all", "algerian")), 10
        ).chunks
    }
    assert "ALG" not in default
    assert "ALG" in algerian


def test_repealed_and_other_prefecture_chunks_are_filtered(engine: Engine) -> None:
    retriever = HybridRetriever(engine, AxisEmbedder(axis=0))
    on_date = {
        c.source_id
        for c in retriever.retrieve("voyageur", Filters(in_force_on=date(2026, 6, 1)), 10).chunks
    }
    assert "OLD" not in on_date and "PREF" not in on_date
    with_prefecture = {
        c.source_id
        for c in retriever.retrieve("voyageur", Filters(prefecture="Nowhere"), 10).chunks
    }
    assert "PREF" in with_prefecture
    assert "OLD" in with_prefecture  # no date filter


@dataclass
class FailingEmbedder:
    """Embedder whose provider is down (e.g. budget exhausted)."""

    model: str = "fake-embed-down"

    def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        raise EmbeddingError("POST /embeddings -> HTTP 402")


def test_embedding_failure_degrades_to_lexical_only(engine: Engine) -> None:
    retriever = HybridRetriever(engine, FailingEmbedder())
    result = retriever.retrieve(
        "voyageur imaginaire", Filters(in_force_on=date(2026, 12, 6)), depth=5
    )
    assert result.vector_used is False
    assert result.vector_hits == 0
    assert result.embedding_tokens == 0
    assert result.lexical_hits > 0
    assert result.chunks and all(c.vector_rank is None for c in result.chunks)


def test_empty_query_vector_passthrough_stays_lexical_only(engine: Engine) -> None:
    # search.py passes the first retrieval's query_vector to the treaty/case-law lookups; an
    # empty one (degraded first retrieval) must not run a vector query with a '[]' vector.
    retriever = HybridRetriever(engine, FailingEmbedder())
    result = retriever.retrieve(
        "voyageur imaginaire",
        Filters(in_force_on=date(2026, 12, 6)),
        depth=5,
        query_vector=[],
    )
    assert result.vector_used is False
    assert result.vector_hits == 0 and result.embedding_tokens == 0
    assert result.chunks


@dataclass
class RecordingTextEmbedder:
    """Records every embedded text; embeds the i-th text of a batch as axis i's unit vector."""

    seen: list[str] = field(default_factory=list)
    model: str = "fake-embed"

    def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        self.seen.extend(texts)
        return EmbeddingBatch([_unit(i) for i in range(len(texts))], prompt_tokens=7)


def test_lexical_query_routes_to_the_lexical_ranking_only(
    engine: Engine,
) -> None:
    embedder = RecordingTextEmbedder()
    retriever = HybridRetriever(engine, embedder, weights={"lexical": 0.5, "vector": 1.0})
    # The standalone French lexical query ("licorne") reaches the FTS ranking; the question
    # and the French query are embedded together in ONE batched call and fused as two
    # half-weight vector rankings.
    result = retriever.retrieve(
        "voyageur imaginaire", Filters(), depth=5, lexical_query="licorne administrative"
    )
    assert embedder.seen == ["voyageur imaginaire", "licorne administrative"]
    # The French query's vector is the one handed back for reuse by the supplements.
    assert result.query_vector == _unit(1)
    assert result.embedding_tokens == 7
    scores = {c.source_id: c.score for c in result.chunks}
    # A is rank 1 of the question's vector ranking (axis 0) and rank 2 of the French
    # vector ranking (axis 1, behind B): 0.5/61 + 0.5/62 — only a half-weight split of
    # the 1.0 vector weight gives this, a full-weight single ranking would give 1.0/61.
    assert scores["A"] == pytest.approx(0.5 / 61 + 0.5 / 62)
    # B is rank 1 of the lexical ranking AND of the French vector ranking, rank 3 of the
    # question's: 0.5/61 + 0.5/61 + 0.5/63 — so B leads A under the dual fusion.
    assert scores["B"] == pytest.approx(0.5 / 61 + 0.5 / 61 + 0.5 / 63)
    assert scores["B"] > scores["A"]


def test_case_equivalent_lexical_query_embeds_the_question_once(engine: Engine) -> None:
    embedder = RecordingTextEmbedder()
    retriever = HybridRetriever(engine, embedder, weights={"lexical": 0.0, "vector": 1.0})
    # Whitespace/case-equivalent to the question: no second embedding, full vector weight.
    result = retriever.retrieve(
        "voyageur imaginaire", Filters(), depth=5, lexical_query="  Voyageur   IMAGINAIRE "
    )
    assert embedder.seen == ["voyageur imaginaire"]
    assert result.query_vector == _unit(0)
    scores = {c.source_id: c.score for c in result.chunks}
    # A is rank 1 of the single (full 1.0 weight) vector ranking on axis 0.
    assert scores["A"] == pytest.approx(1.0 / 61)


def test_blank_or_missing_lexical_query_embeds_the_question_once(engine: Engine) -> None:
    embedder = RecordingTextEmbedder()
    retriever = HybridRetriever(engine, embedder)
    retriever.retrieve("voyageur imaginaire", Filters(), depth=5)
    assert embedder.seen == ["voyageur imaginaire"]
    blank = RecordingTextEmbedder()
    blank_retriever = HybridRetriever(engine, blank)
    result = blank_retriever.retrieve(
        "voyageur imaginaire", Filters(), depth=5, lexical_query="   "
    )
    assert blank.seen == ["voyageur imaginaire"]
    assert result.query_vector == _unit(0)


def test_explicit_query_vector_passthrough_never_re_embeds(engine: Engine) -> None:
    embedder = RecordingTextEmbedder()
    retriever = HybridRetriever(engine, embedder)
    result = retriever.retrieve("voyageur imaginaire", Filters(), depth=5, query_vector=_unit(1))
    assert embedder.seen == []
    assert result.embedding_tokens == 0
    assert result.query_vector == _unit(1)
    assert "B" in {c.source_id for c in result.chunks}


def test_lexical_splits_slashes_prefers_distinct_coverage_and_handles_stopwords(
    migrated_engine: Engine,
) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk(
                    "SLASH",
                    "Carte recherche d'emploi/création d'entreprise après un master.",
                    axis=0,
                ),
                _chunk(
                    "REPEAT",
                    "Carte carte carte carte carte pour un dossier administratif.",
                    axis=0,
                ),
            ]
        )
    _refresh_bm25(migrated_engine)
    retriever = HybridRetriever(
        migrated_engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0}
    )
    slash_res = retriever.retrieve("emploi/création carte master", Filters(), depth=5)
    assert [c.source_id for c in slash_res.chunks][:1] == ["SLASH"]

    cov_res = retriever.retrieve("carte recherche emploi création", Filters(), depth=5)
    assert cov_res.chunks[0].source_id == "SLASH"

    empty_res = retriever.retrieve("le la et de ???", Filters(), depth=5)
    assert empty_res.chunks == []
    assert empty_res.lexical_hits == 0


# -------------------------------------------------------------------------------------------
# Deterministic English -> French term expansion (fallback for French-language sources)
# -------------------------------------------------------------------------------------------


def test_expand_query_appends_french_terms_for_english_questions() -> None:
    from rag.retrieval import expand_query

    question = "How do I switch from student to employee status?"
    expanded = expand_query(question)
    assert expanded.startswith(question)
    assert "changement de statut" in expanded
    assert "salarié" in expanded
    assert "étudiant" in expanded


def test_expand_query_appends_work_authorisation_and_employer_terms() -> None:
    from rag.retrieval import expand_query

    expanded = expand_query("Does my employer need a work permit for an Algerian worker?")
    assert "autorisation de travail" in expanded
    assert "employeur" in expanded
    assert "algérien" in expanded


def test_expand_query_never_duplicates_terms_already_present() -> None:
    from rag.retrieval import expand_query

    # A French question with no procedure keyword stays untouched.
    fr = "Comment un étudiant algérien obtient-il sa première carte de séjour ?"
    assert expand_query(fr) == fr
    # A French work-authorisation question also gets the ANEF téléservice terms appended.
    fr_auth = "Comment un étudiant algérien demande-t-il une autorisation de travail ?"
    expanded_fr = expand_query(fr_auth)
    assert expanded_fr.count("autorisation de travail") == 1
    assert "téléservice en ligne ANEF immiprousager" in expanded_fr
    # An English question already carrying the French term does not get it twice.
    mixed = "Do I need a work permit (autorisation de travail) as an Algerian student?"
    expanded = expand_query(mixed)
    assert expanded.count("autorisation de travail") == 1
    assert "algérien" in expanded
    assert "étudiant" in expanded


# -------------------------------------------------------------------------------------------
# Journey-stage soft boost (Filters.journey_stages, STAGE_BOOST)
# -------------------------------------------------------------------------------------------


def test_stage_boost_promotes_matching_chunks_without_dropping_others() -> None:
    from rag.retrieval import STAGE_BOOST, _apply_stage_boost

    fused = [("fact_sheet:A:0", 1.0), ("fact_sheet:B:0", 0.9), ("fact_sheet:C:0", 0.8)]
    stages = {"fact_sheet:B:0": ["job_offer"], "fact_sheet:C:0": ["arriving"]}
    boosted = _apply_stage_boost(fused, stages, frozenset({"job_offer"}))
    # B is boosted ahead of A; A and C stay in the pool, original order otherwise preserved.
    assert [doc_id for doc_id, _ in boosted] == [
        "fact_sheet:B:0",
        "fact_sheet:A:0",
        "fact_sheet:C:0",
    ]
    assert boosted[0][1] == pytest.approx(0.9 * STAGE_BOOST)
    assert boosted[1][1] == 1.0 and boosted[2][1] == 0.8
    # Equal boosted scores keep the original fused order (stable tiebreak).
    tied = _apply_stage_boost(
        [("x:1", 1.0), ("x:2", 1.0)], {"x:1": ["a"], "x:2": ["a"]}, frozenset({"a"})
    )
    assert [doc_id for doc_id, _ in tied] == ["x:1", "x:2"]
    # No chunk carries the target stage: the fused ranking is returned unchanged.
    untouched = _apply_stage_boost(fused, {}, frozenset({"job_offer"}))
    assert untouched == fused


def test_journey_stage_boost_reorders_without_filtering(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk(
                    "OFFER",
                    "Le voyageur imaginaire trouve un emploi.",
                    axis=0,
                    journey_stages=["job_offer"],
                ),
                _chunk("ARRIVE", "Le voyageur imaginaire arrive en France.", axis=0),
            ]
        )
    _refresh_bm25(migrated_engine)
    retriever = HybridRetriever(
        migrated_engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0}
    )
    plain = retriever.retrieve("voyageur imaginaire", Filters(), depth=5)
    boosted = retriever.retrieve(
        "voyageur imaginaire", Filters(journey_stages=("job_offer",)), depth=5
    )
    # Soft boost: no chunk is ever dropped by the stage filter.
    assert (
        {c.source_id for c in plain.chunks}
        == {c.source_id for c in boosted.chunks}
        == {
            "OFFER",
            "ARRIVE",
        }
    )
    # Lexically the shorter sentence wins; the job_offer chunk is re-ranked first by the boost.
    assert plain.chunks[0].source_id == "ARRIVE"
    assert boosted.chunks[0].source_id == "OFFER"
    plain_scores = {c.source_id: c.score for c in plain.chunks}
    assert boosted.chunks[0].score > plain_scores["OFFER"]


def test_empty_journey_stages_chunk_is_never_filtered_out(migrated_engine: Engine) -> None:
    """Step B sheets carry `journey_stages: []`: an inferred stage must be a soft boost only,
    never a hard `WHERE` exclusion, or those chunks become unreachable (ood_stress)."""
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk(
                    "NOSTAGE",
                    "Le voyageur imaginaire perd sa carte de séjour.",
                    axis=0,
                    journey_stages=[],
                ),
                _chunk(
                    "STAGED",
                    "Le voyageur imaginaire renouvelle son titre de séjour.",
                    axis=0,
                    journey_stages=["renewing"],
                ),
            ]
        )
    _refresh_bm25(migrated_engine)
    retriever = HybridRetriever(
        migrated_engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0}
    )
    result = retriever.retrieve(
        "voyageur imaginaire", Filters(journey_stages=("renewing",)), depth=5
    )
    # The untagged chunk stays in the pool; the stage only re-ranks the tagged one first.
    assert {c.source_id for c in result.chunks} == {"NOSTAGE", "STAGED"}
    assert result.chunks[0].source_id == "STAGED"


def test_bm25_rare_term_outranks_boilerplate_terms(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk("BOIL1", "Accord général sur le séjour des étrangers.", axis=0),
                _chunk("BOIL2", "Accord bilatéral et procédure générale.", axis=0),
                _chunk("BOIL3", "Accord accord accord accord sur les visas.", axis=0),
                _chunk("RARE", "Disposition relative à l'époux d'un ressortissant.", axis=0),
            ]
        )
    _refresh_bm25(migrated_engine)
    retriever = HybridRetriever(
        migrated_engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0}
    )
    res = retriever.retrieve("accord époux", Filters(), depth=5)
    assert [c.source_id for c in res.chunks][:2] == ["RARE", "BOIL3"]


def test_bm25_uses_true_term_frequency_saturation(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                _chunk("ONCE", "Le statut salarié demande un contrat.", axis=0),
                _chunk(
                    "MANY",
                    "Le salarié salarié salarié salarié signe un contrat.",
                    axis=0,
                ),
            ]
        )
    _refresh_bm25(migrated_engine)
    with Session(migrated_engine) as session:
        tfs = {
            row.chunk_id: row.tf
            for row in session.scalars(select(ChunkTerm).where(ChunkTerm.lexeme == "salari")).all()
        }
    assert tfs["fact_sheet:ONCE:0"] == 1
    assert tfs["fact_sheet:MANY:0"] == 4
    retriever = HybridRetriever(
        migrated_engine, AxisEmbedder(axis=0), weights={"lexical": 1.0, "vector": 0}
    )
    res = retriever.retrieve("salarié", Filters(), depth=5)
    assert [c.source_id for c in res.chunks] == ["MANY", "ONCE"]
