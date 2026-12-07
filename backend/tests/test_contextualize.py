"""Contextual Retrieval prefix generation (`ingestion.contextualize`) and grounding checks."""

from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from db.models import EMBEDDING_DIM, Chunk, TermIdf
from ingestion.contextualize import (
    ContextError,
    ContextResult,
    MistralContextGenerator,
    PendingContextChunk,
    build_document_outline,
    build_user_prompt,
    contextualize_chunks,
    pending_context_chunks,
)
from ingestion.drafts import SourceMeta
from ingestion.service_public.loader import sheet_drafts
from ingestion.service_public.parser import parse_sheet_bytes
from ingestion.store import sync
from rag.embeddings import EmbeddingBatch
from rag.retrieval import Filters, HybridRetriever, RetrievedChunk

SHEET = Path(__file__).parent / "fixtures" / "service_public" / "F2231.xml"
T0 = datetime(2026, 11, 27, tzinfo=UTC)


def test_mistral_context_generator_retries_429_and_parses_content() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx2.Response(429, headers={"Retry-After": "1"})
        msg = "  Fiche étudiant   renouvellement VLS-TS.  "
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": msg}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 12},
            },
        )

    sleeps: list[float] = []
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    with MistralContextGenerator("secret", http=client, sleep=sleeps.append) as gen:
        result = gen.generate("<chunk>Texte</chunk>")
    assert calls == 2 and sleeps == [1.0]
    assert result == ContextResult("Fiche étudiant renouvellement VLS-TS.", 120, 12)


def test_mistral_context_generator_handles_float_retry_after_and_429_backoff() -> None:
    calls = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx2.Response(429, headers={"Retry-After": "1.5"})
        if calls in (2, 3):
            return httpx2.Response(429)
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": "Contexte test."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 5},
            },
        )

    sleeps: list[float] = []
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    with MistralContextGenerator(
        "secret", http=client, sleep=sleeps.append, jitter=lambda d: d
    ) as gen:
        result = gen.generate("<chunk>Texte</chunk>")
    assert calls == 4
    assert sleeps == [1.5, 4.0, 8.0]
    assert result == ContextResult("Contexte test.", 50, 5)


def test_build_document_outline_dedups_and_caps_headings() -> None:
    outline = build_document_outline(
        ["Titre A\nCorps", "titre a\nAutre", "", "Titre B\nSuite", "Titre C\nFin"],
        max_headings=2,
    )
    assert outline == ["Titre A", "Titre B"]


def test_build_user_prompt_escapes_xml() -> None:
    chunks = pending_context_chunks_sample()
    prompt = build_user_prompt(chunks[0], ["Section <1> & 2"])
    assert "<document_metadata>" in prompt
    assert "Section &lt;1&gt; &amp; 2" in prompt
    assert "text &lt;b&gt;" in prompt


def pending_context_chunks_sample() -> list[PendingContextChunk]:
    return [
        PendingContextChunk(
            id="c:0",
            source_type="fact_sheet",
            source_id="F1",
            chunk_index=0,
            domain="immigration",
            title="Titre",
            nationality_scope="all",
            journey_stages=("arriving",),
            procedure_tags=("anef",),
            text="text <b>",
            content_hash="h1",
        )
    ]


class FakeContextGenerator:
    model = "fake-small"

    def __init__(self, fail_on_call: int | None = None) -> None:
        self.calls: list[str] = []
        self._fail_on_call = fail_on_call

    def generate(self, user_prompt: str) -> ContextResult:
        self.calls.append(user_prompt)
        if self._fail_on_call is not None and len(self.calls) == self._fail_on_call:
            raise ContextError("boom")
        return ContextResult(
            text="Époux conjoint de français vie privée et familiale.",
            prompt_tokens=100,
            completion_tokens=10,
        )


def _ingest(engine: Engine) -> int:
    drafts = sheet_drafts(parse_sheet_bytes(SHEET.read_bytes()), SourceMeta())[:3]
    with Session(engine) as session, session.begin():
        sync(session, drafts, [("fact_sheet", "F2231")], T0)
    return len(drafts)


@pytest.mark.db
def test_contextualize_caches_by_hash_resets_embedding_and_refreshes_bm25(
    migrated_engine: Engine,
) -> None:
    total = _ingest(migrated_engine)
    dry = contextualize_chunks(migrated_engine, None, dry_run=True, limit=2)
    assert dry.chunks == 2 and dry.estimated_prompt_tokens > 0

    gen = FakeContextGenerator()
    rep = contextualize_chunks(migrated_engine, gen, limit=2, workers=1)
    assert rep.chunks == 2 and rep.requests == 2 and rep.skipped == 0

    with Session(migrated_engine) as session:
        # Cached chunks are skipped on the next non-forced run.
        rem = pending_context_chunks(session)
        assert len(rem) == total - 2
        # BM25 stats were refreshed automatically for the contextualized prefix.
        assert session.get(TermIdf, "époux") is not None

    # Finish the remaining chunk and verify force=False is then a no-op.
    assert contextualize_chunks(migrated_engine, FakeContextGenerator(), workers=2).chunks == 1
    assert contextualize_chunks(migrated_engine, FakeContextGenerator(), workers=2).chunks == 0
    # Force regenerates all chunks and resets embedding back to NULL.
    forced = contextualize_chunks(migrated_engine, FakeContextGenerator(), force=True, workers=2)
    assert forced.chunks == total


@pytest.mark.db
def test_contextualize_finally_refreshes_bm25_on_partial_failure(
    migrated_engine: Engine,
) -> None:
    _ingest(migrated_engine)
    gen = FakeContextGenerator(fail_on_call=2)
    with pytest.raises(ContextError, match="boom"):
        contextualize_chunks(
            migrated_engine,
            gen,
            workers=1,
        )
    assert len(gen.calls) == 2
    with Session(migrated_engine) as session:
        assert session.get(TermIdf, "époux") is not None


@dataclass
class DummyEmbedder:
    model: str = "fake"

    def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        vec = [0.0] * EMBEDDING_DIM
        vec[0] = 1.0
        return EmbeddingBatch([vec for _ in texts], prompt_tokens=1)


@pytest.mark.db
def test_search_context_never_leaks_into_retrieved_chunk_text(migrated_engine: Engine) -> None:
    assert "search_context" not in {f.name for f in fields(RetrievedChunk)}
    with Session(migrated_engine) as session, session.begin():
        session.add(
            Chunk(
                id="fact_sheet:F2209:0",
                source_type="fact_sheet",
                source_id="F2209",
                chunk_index=0,
                title="Carte de séjour",
                url="https://example.test/F2209",
                text="Texte officiel uniquement.",
                search_context="Synonyme privé époux conjoint de français.",
                search_context_hash="h",
                lang="fr",
                fetched_at=T0,
                content_hash="h",
            )
        )
        session.execute(text("SELECT refresh_bm25_stats()"))
    retriever = HybridRetriever(
        migrated_engine, DummyEmbedder(), weights={"lexical": 1.0, "vector": 0}
    )
    res = retriever.retrieve("époux", Filters(), depth=5)
    assert len(res.chunks) == 1
    assert res.chunks[0].text == "Texte officiel uniquement."
    assert "Synonyme privé" not in res.chunks[0].text
