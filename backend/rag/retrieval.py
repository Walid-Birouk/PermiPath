"""Hybrid retrieval: Postgres Okapi BM25 and pgvector rankings fused with RRF (`rag.fusion`).

Both rankings apply the same metadata filters (nationality scope, source types, in force on a
date, prefecture). The lexical query tokenizes the question with the `french` configuration
(the language of the indexed text), scores matching `chunk_terms` with corpus-wide `term_idf`
and `doc_stats` via Okapi BM25, and avoids `plainto_tsquery` AND-conjunction collapse. The
vector ranking is the cosine distance to the question embedded with the index's model.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Engine,
    Select,
    Text,
    and_,
    cast,
    func,
    literal,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.orm import Session

from db.models import Chunk, ChunkTerm, DocStats, TermIdf
from rag.embeddings import Embedder, EmbeddingError
from rag.fusion import DEFAULT_K, rrf

log = logging.getLogger(__name__)

CANDIDATES = 50
"""Depth of each ranking before fusion."""
BM25_K1 = 1.2
BM25_B = 0.4
"""Okapi BM25 parameters: term-frequency saturation (`k1`) and passage-level length normalization
(`b=0.4`, calibrated for uniform contextualized chunks)."""
HNSW_EF_SEARCH = 100
"""Minimum `hnsw.ef_search` for pgvector scans. The pgvector default (40) is smaller than
`CANDIDATES` (50) and can truncate results when metadata `WHERE` filters are selective."""
QUERY_CONFIG = "french"
DEFAULT_WEIGHTS = {"lexical": 0.8, "vector": 1.0}
"""RRF fusion weights: upgraded from D-016 (0.5) once Contextual Okapi BM25 replaced `ts_rank_cd`
on contextualized chunks."""
STAGE_BOOST = 1.25
"""Soft score multiplier for fused chunks whose `journey_stages` overlap the requested stage:
re-ranks stage-relevant chunks upward without ever dropping the other candidates."""

_ACRONYM_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bvls[- ]?ts\b", re.IGNORECASE),
        "visa de long séjour valant titre de séjour téléservice",
    ),
    (re.compile(r"\brece\b", re.IGNORECASE), "recherche d'emploi création d'entreprise"),
    (re.compile(r"\baps\b", re.IGNORECASE), "autorisation provisoire de séjour"),
    (re.compile(r"\banef\b", re.IGNORECASE), "téléservice en ligne"),
    (re.compile(r"\bcsp\b", re.IGNORECASE), "carte de séjour pluriannuelle"),
    (re.compile(r"\bcst\b", re.IGNORECASE), "carte de séjour temporaire"),
)

_TERM_EXPANSIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"change of status|switch(?:ing|ed)? from .+? to|mov(?:e|ing|ed) from .+? to",
            re.IGNORECASE,
        ),
        "changement de statut",
    ),
    (
        re.compile(r"work permits?|work authori[sz]ation", re.IGNORECASE),
        "autorisation de travail",
    ),
    (
        re.compile(
            r"autorisation de travail|embauche|\bhire\b|\brecrut|nouvel employeur",
            re.IGNORECASE,
        ),
        "téléservice en ligne ANEF immiprousager",
    ),
    (re.compile(r"\bsalaried\b|\bemployees?\b", re.IGNORECASE), "salarié"),
    (re.compile(r"\bstudents?\b", re.IGNORECASE), "étudiant"),
    (re.compile(r"\bemployers?\b", re.IGNORECASE), "employeur"),
    (re.compile(r"\balgerians?\b", re.IGNORECASE), "algérien"),
)
"""Deterministic English -> French legal-term fallback: the indexed sources are French, so a
plain-English question otherwise shares no lexical term with the governing chunks. Only words
missing from the query are appended, so a question already in French stays clean."""


_WORD_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def expand_query(question: str) -> str:
    """Append statutory French terms for common immigration acronyms and official French terms
    for common English immigration phrases, so CESEDA articles and Service-Public sheets
    (which rarely use acronyms such as VLS-TS or RECE, and are written in French) match
    alongside; terms already present are never duplicated."""
    existing = set(_WORD_TOKEN_RE.findall(question.casefold()))
    extras: list[str] = []
    for pattern, expansion in (*_ACRONYM_EXPANSIONS, *_TERM_EXPANSIONS):
        if pattern.search(question):
            missing = [w for w in expansion.split() if w.casefold() not in existing]
            if missing:
                extras.append(" ".join(missing))
    return f"{question} {' '.join(extras)}" if extras else question


@dataclass(frozen=True)
class Filters:
    nationality_scopes: tuple[str, ...] = ("all",)
    """`("all",)` excludes regime-specific sources; `("all", "algerian")` includes them."""
    source_types: tuple[str, ...] | None = None
    domains: tuple[str, ...] | None = None
    """Optional domain pre-filter (`immigration`, `labor`, `civil_status`, etc.)."""
    in_force_on: date | None = None
    prefecture: str | None = None
    """When set, prefecture-specific chunks of other prefectures are excluded."""
    journey_stages: tuple[str, ...] | None = None
    """When set, chunks whose `journey_stages` overlap these get a soft score boost
    (`STAGE_BOOST`) in `HybridRetriever.retrieve`; never a hard `WHERE` filter."""


@dataclass(frozen=True)
class RetrievedChunk:
    id: str
    source_type: str
    source_id: str
    title: str
    url: str
    text: str
    nationality_scope: str
    authority: str
    score: float
    lexical_rank: int | None
    vector_rank: int | None
    in_force_from: date | None = None
    source_updated_at: datetime | None = None
    fetched_at: datetime | None = None
    """When the source was last checked (rule 3)."""
    domain: str = "immigration"
    """Content domain of the chunk (`immigration`, `labor`, `tax`, `social`, ...), used by
    `rag.search` to drop out-of-regime immigration chunks under EU free movement."""

    @property
    def source_ref(self) -> str:
        return f"{self.source_type}:{self.source_id}"


@dataclass(frozen=True)
class RetrievalResult:
    chunks: list[RetrievedChunk]
    embedding_tokens: int
    lexical_hits: int
    vector_hits: int
    query_vector: list[float] = field(default_factory=list)
    vector_used: bool = True
    """False when the embedding provider was unavailable and retrieval degraded to lexical-only
    (D-033); the fused ranking is then purely FTS."""


def _stage_overlaps(row_stages: Sequence[str] | None, target_stages: frozenset[str]) -> bool:
    """True when a chunk's `journey_stages` and the requested stages share at least one stage."""
    return bool(row_stages and target_stages.intersection(row_stages))


def _apply_stage_boost(
    fused: list[tuple[str, float]],
    stages_by_id: Mapping[str, Sequence[str] | None],
    target_stages: frozenset[str],
) -> list[tuple[str, float]]:
    """Multiply the score of chunks whose `journey_stages` overlap `target_stages` by
    `STAGE_BOOST` and re-sort descending, stably on the original fused order (ties keep the
    fusion ranking). A soft boost only: every candidate stays in the pool."""
    boosted = [
        (
            doc_id,
            score * STAGE_BOOST
            if _stage_overlaps(stages_by_id.get(doc_id), target_stages)
            else score,
        )
        for doc_id, score in fused
    ]
    order = sorted(range(len(boosted)), key=lambda i: (-boosted[i][1], i))
    return [boosted[i] for i in order]


@dataclass
class HybridRetriever:
    engine: Engine
    embedder: Embedder
    candidates: int = CANDIDATES
    k: int = DEFAULT_K
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    bm25_k1: float = BM25_K1
    bm25_b: float = BM25_B
    hnsw_ef_search: int = HNSW_EF_SEARCH
    """Transaction-local `hnsw.ef_search` floor for filtered pgvector queries."""

    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        """`query_vector`: the question already embedded with the index's model (no API call).
        `lexical_query`: optional French FTS query; when set it replaces the question on the
        lexical side only. When it differs from the question (case/whitespace-insensitive),
        both texts are embedded in ONE batched call and fused as two half-weight vector
        rankings (`vector_q` for the question, `vector_fr` for the French query); a caller can
        then reuse the French vector via `RetrievalResult.query_vector` at no extra API cost."""

        def _norm_query(text: str) -> str:
            return " ".join(text.split()).casefold()

        lex = lexical_query.strip() if lexical_query and lexical_query.strip() else None
        dual = (
            query_vector is None and lex is not None and _norm_query(lex) != _norm_query(question)
        )
        vectors: list[list[float]] = []
        tokens = 0
        vector_used = False
        if query_vector is not None:
            # Caller-provided vector (search.py reuses the first retrieval's); an empty one means
            # that retrieval already degraded to lexical-only — do not call the API again.
            vectors = [list(query_vector)]
            vector_used = len(vectors[0]) > 0
        else:
            vector_used = True
            try:
                if dual and lex is not None:
                    batch = self.embedder.embed([question, lex])
                else:
                    batch = self.embedder.embed([question])
                vectors = [list(v) for v in batch.vectors]
                tokens = batch.prompt_tokens
            except EmbeddingError:
                # Provider outage (e.g. budget exhausted): degrade to lexical-only retrieval
                # instead of failing the whole request (D-033).
                log.warning("embedding provider unavailable; lexical-only retrieval")
                vectors, tokens, vector_used = [], 0, False
        ef_search = max(int(self.hnsw_ef_search), self.candidates * 2)
        by_vector: list[str] = []
        by_q: list[str] = []
        by_fr: list[str] = []
        with Session(self.engine) as session:
            session.execute(text(f"SET LOCAL hnsw.ef_search = {ef_search}"))
            lexical = [
                r.id for r in session.execute(self._lexical(expand_query(lex or question), filters))
            ]
            if len(vectors) == 2:
                # Dual vector: the question and the French lexical query rank separately at
                # half vector weight each, so both phrasings contribute to the fused ranking.
                by_q = [r.id for r in session.execute(self._vector(vectors[0], filters))]
                by_fr = [r.id for r in session.execute(self._vector(vectors[1], filters))]
                fused = rrf(
                    {"lexical": lexical, "vector_q": by_q, "vector_fr": by_fr},
                    k=self.k,
                    weights={
                        "lexical": self.weights["lexical"],
                        "vector_q": self.weights["vector"] / 2,
                        "vector_fr": self.weights["vector"] / 2,
                    },
                )
                by_vector = by_q
            else:
                if vector_used and vectors:
                    by_vector = [r.id for r in session.execute(self._vector(vectors[0], filters))]
                fused = rrf(
                    {"lexical": lexical, "vector": by_vector}, k=self.k, weights=self.weights
                )
            if filters.journey_stages and fused:
                stage_rows: dict[str, Sequence[str] | None] = {
                    row.id: row.journey_stages
                    for row in session.execute(
                        select(Chunk.id, Chunk.journey_stages).where(
                            Chunk.id.in_([doc_id for doc_id, _ in fused])
                        )
                    )
                }
                fused = _apply_stage_boost(fused, stage_rows, frozenset(filters.journey_stages))
            top = fused[:depth]
            rows = {
                r.id: r
                for r in session.execute(
                    select(Chunk).where(Chunk.id.in_([doc_id for doc_id, _ in top]))
                ).scalars()
            }
        lexical_rank = {doc_id: i for i, doc_id in enumerate(lexical, start=1)}
        if len(vectors) == 2:
            # A chunk's `vector_rank` is its best (minimum) rank across the two rankings.
            rank_q = {doc_id: i for i, doc_id in enumerate(by_q, start=1)}
            rank_fr = {doc_id: i for i, doc_id in enumerate(by_fr, start=1)}
            vector_rank: dict[str, int] = {}
            for doc_id in rank_q.keys() | rank_fr.keys():
                ranks = [r for r in (rank_q.get(doc_id), rank_fr.get(doc_id)) if r is not None]
                vector_rank[doc_id] = min(ranks)
        else:
            vector_rank = {doc_id: i for i, doc_id in enumerate(by_vector, start=1)}
        chunks = [
            RetrievedChunk(
                id=doc_id,
                source_type=rows[doc_id].source_type,
                source_id=rows[doc_id].source_id,
                title=rows[doc_id].title,
                url=rows[doc_id].url,
                text=rows[doc_id].text,
                nationality_scope=rows[doc_id].nationality_scope,
                authority=rows[doc_id].authority,
                score=score,
                lexical_rank=lexical_rank.get(doc_id),
                vector_rank=vector_rank.get(doc_id),
                in_force_from=rows[doc_id].in_force_from,
                source_updated_at=rows[doc_id].source_updated_at,
                fetched_at=rows[doc_id].fetched_at,
                domain=str(rows[doc_id].domain or "immigration"),
            )
            for doc_id, score in top
        ]
        # `query_vector` carries the French lexical query's embedding when dual, so the
        # treaty/case-law supplements in `rag.search` reuse it with zero extra API calls.
        return RetrievalResult(
            chunks,
            tokens,
            len(lexical),
            len(by_vector),
            vectors[-1] if vectors else [],
            vector_used,
        )

    def _lexical(self, question: str, filters: Filters) -> Select[str]:
        config = cast(literal(QUERY_CONFIG), REGCONFIG)
        clean_q = question.replace("/", " ")
        q_arr = func.tsvector_to_array(func.to_tsvector(config, clean_q))
        q = select(q_arr.label("arr")).cte("q")
        # Scalar subquery evaluates `q` once (InitPlan) for index lookup on `chunk_terms`.
        arr_once = cast(select(q.c.arr).scalar_subquery(), ARRAY(Text))
        avg_dl = func.greatest(
            func.coalesce(
                select(DocStats.avg_len).where(DocStats.singleton.is_(True)).scalar_subquery(),
                literal(1.0),
            ),
            literal(1.0),
        )
        idf_expr = func.coalesce(TermIdf.idf, literal(1.0))
        dl_expr = func.greatest(Chunk.tsv_len, literal(1))
        tf_expr = ChunkTerm.tf
        k1 = float(self.bm25_k1)
        b = float(self.bm25_b)
        bm25 = func.sum(
            idf_expr * (tf_expr * (k1 + 1.0)) / (tf_expr + k1 * (1.0 - b + b * dl_expr / avg_dl))
        )
        return (
            select(Chunk.id)
            .join(
                ChunkTerm,
                and_(ChunkTerm.chunk_id == Chunk.id, ChunkTerm.lexeme == func.any_(arr_once)),
            )
            .outerjoin(TermIdf, TermIdf.lexeme == ChunkTerm.lexeme)
            .where(*_conditions(filters))
            .group_by(Chunk.id)
            .order_by(bm25.desc(), Chunk.id)
            .limit(self.candidates)
        )

    def _vector(self, vector: Sequence[float], filters: Filters) -> Select[str]:
        distance = Chunk.embedding.cosine_distance(list(vector))
        return (
            select(Chunk.id)
            .where(Chunk.embedding.is_not(None), *_conditions(filters))
            .order_by(distance, Chunk.id)
            .limit(self.candidates)
        )


def _conditions(filters: Filters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        Chunk.nationality_scope.in_(filters.nationality_scopes)
    ]
    if filters.source_types is not None:
        conditions.append(Chunk.source_type.in_(filters.source_types))
    if filters.domains is not None:
        conditions.append(Chunk.domain.in_(filters.domains))
    if filters.in_force_on is not None:
        on = filters.in_force_on
        conditions.append(
            and_(
                or_(Chunk.in_force_from.is_(None), Chunk.in_force_from <= on),
                or_(Chunk.in_force_to.is_(None), Chunk.in_force_to > on),
            )
        )
    if filters.prefecture is not None:
        conditions.append(or_(Chunk.prefecture.is_(None), Chunk.prefecture == filters.prefecture))
    else:
        conditions.append(Chunk.prefecture.is_(None))
    return conditions
