"""Ingestion-time Contextual Retrieval prefix generation (cached by `content_hash`).

Reads chunks whose `search_context` is missing or stale (`search_context_hash != content_hash`),
generates a concise bilingual/administrative search prefix via Mistral chat completions, writes
`search_context` + `search_context_hash` with an optimistic hash check, and resets `embedding`
to NULL so `ingestion.embed` re-embeds the enriched input (`title + search_context + text`).

`search_context` is stored exclusively for indexing (`chunks.tsv` and `chunks.embedding`); it
must never be exposed in `RetrievedChunk.text`, LLM answer prompts, or user citations.
"""

import random
import time
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol
from xml.sax.saxutils import escape

import httpx2
from sqlalchemy import Engine, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from db.models import Chunk

CONTEXT_MODEL = "mistral-small-2506"
MISTRAL_API_URL = "https://api.mistral.ai/v1"
PROMPT_PATH = Path(__file__).with_name("prompts") / "contextualize.md"

_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_DELAY_S = 60.0
_BODY_EXCERPT = 300
_MAX_OUTLINE_HEADINGS = 40
_MAX_HEADING_CHARS = 140


def _default_jitter(delay: float) -> float:
    return random.uniform(delay * 0.5, delay)


@lru_cache(maxsize=1)
def _load_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8").strip()


@dataclass(frozen=True)
class ContextResult:
    text: str
    prompt_tokens: int
    completion_tokens: int


class ContextError(Exception):
    """Provider call failed or returned an unexpected payload. Messages never contain the key."""


class ContextGenerator(Protocol):
    @property
    def model(self) -> str: ...

    def generate(self, user_prompt: str) -> ContextResult: ...


@dataclass(frozen=True)
class PendingContextChunk:
    id: str
    source_type: str
    source_id: str
    chunk_index: int
    domain: str
    title: str
    nationality_scope: str
    journey_stages: tuple[str, ...]
    procedure_tags: tuple[str, ...]
    text: str
    content_hash: str


@dataclass
class ContextReport:
    chunks: int = 0
    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    skipped: int = 0
    estimated_prompt_tokens: int = 0


class MistralContextGenerator:
    """`ContextGenerator` over the Mistral chat completions REST endpoint."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = MISTRAL_API_URL,
        model: str = CONTEXT_MODEL,
        http: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = _default_jitter,
        max_retries: int = 6,
        timeout_s: float = 30.0,
    ) -> None:
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._model = model
        self._http = http or httpx2.Client(timeout=timeout_s)
        self._sleep = sleep
        self._jitter = jitter
        self._max_retries = max_retries
        self._system_prompt = _load_prompt()

    @property
    def model(self) -> str:
        return self._model

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "MistralContextGenerator":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def generate(self, user_prompt: str) -> ContextResult:
        payload = self._post(
            {
                "model": self._model,
                "temperature": 0.0,
                "max_tokens": 160,
                "messages": [
                    {"role": "system", "content": self._system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
        )
        return _parse_chat(payload)

    def _post(self, body: dict[str, Any]) -> Any:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        response: httpx2.Response | None = None
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = self._http.post(self._url, json=body, headers=headers)
                last_exc = None
            except (httpx2.TimeoutException, httpx2.TransportError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    raise ContextError(
                        f"POST /chat/completions transport error: {type(exc).__name__}"
                    ) from exc
                self._sleep(_backoff_delay(attempt, self._jitter))
                continue
            if response.status_code not in _RETRY_STATUSES or attempt >= self._max_retries:
                break
            self._sleep(_retry_delay(response, attempt, self._jitter))
        if response is None:  # pragma: no cover - defensive
            raise ContextError(f"POST /chat/completions failed: {type(last_exc).__name__}")
        if response.status_code != 200:
            raise ContextError(
                f"POST /chat/completions -> HTTP {response.status_code}: "
                f"{response.text[:_BODY_EXCERPT]}"
            )
        return response.json()


def _parse_chat(payload: Any) -> ContextResult:
    try:
        content = str(payload["choices"][0]["message"]["content"]).strip()
        usage = payload.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ContextError(f"unexpected chat payload: {exc!r}") from exc
    if not content:
        raise ContextError("empty search_context returned by provider")
    return ContextResult(
        text=" ".join(content.split()),
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


def _backoff_delay(attempt: int, jitter: Callable[[float], float]) -> float:
    return min(jitter(float(2**attempt)), _MAX_RETRY_DELAY_S)


def _retry_delay(
    response: httpx2.Response, attempt: int, jitter: Callable[[float], float] = _default_jitter
) -> float:
    header = response.headers.get("Retry-After", "").strip()
    if header:
        try:
            secs = float(header)
        except ValueError:
            secs = 0.0
        if secs > 0:
            return min(secs, _MAX_RETRY_DELAY_S)
    if response.status_code == 429:
        return min(jitter(float(2 ** (attempt + 1))), _MAX_RETRY_DELAY_S)
    return _backoff_delay(attempt, jitter)


def build_document_outline(
    texts: Sequence[str], *, max_headings: int = _MAX_OUTLINE_HEADINGS
) -> list[str]:
    """Extract a deduplicated, capped list of section headings from sibling chunks."""
    seen: set[str] = set()
    headings: list[str] = []
    for raw in texts:
        first_line = " ".join(raw.split("\n", 1)[0].split())
        if not first_line:
            continue
        clipped = first_line[:_MAX_HEADING_CHARS]
        key = clipped.casefold()
        if key in seen:
            continue
        seen.add(key)
        headings.append(clipped)
        if len(headings) >= max_headings:
            break
    return headings


def build_user_prompt(chunk: PendingContextChunk, outline: Sequence[str]) -> str:
    stages = ", ".join(chunk.journey_stages) or "none"
    tags = ", ".join(chunk.procedure_tags) or "none"
    outline_block = "\n".join(f"- {escape(h)}" for h in outline) if outline else "- (single chunk)"
    return (
        "<document_metadata>\n"
        f"source: {escape(chunk.source_type)}:{escape(chunk.source_id)}\n"
        f"title: {escape(chunk.title)}\n"
        f"domain: {escape(chunk.domain)}\n"
        f"nationality_scope: {escape(chunk.nationality_scope)}\n"
        f"journey_stages: {escape(stages)}\n"
        f"procedure_tags: {escape(tags)}\n"
        "</document_metadata>\n\n"
        "<document_outline>\n"
        f"{outline_block}\n"
        "</document_outline>\n\n"
        "<chunk>\n"
        f"{escape(chunk.text)}\n"
        "</chunk>"
    )


def pending_context_chunks(
    session: Session, *, force: bool = False, limit: int | None = None
) -> list[PendingContextChunk]:
    query = select(
        Chunk.id,
        Chunk.source_type,
        Chunk.source_id,
        Chunk.chunk_index,
        Chunk.domain,
        Chunk.title,
        Chunk.nationality_scope,
        Chunk.journey_stages,
        Chunk.procedure_tags,
        Chunk.text,
        Chunk.content_hash,
    )
    if not force:
        query = query.where(
            Chunk.search_context.is_(None)
            | Chunk.search_context_hash.is_distinct_from(Chunk.content_hash)
        )
    query = query.order_by(Chunk.source_type, Chunk.source_id, Chunk.chunk_index, Chunk.id).limit(
        limit
    )
    return [
        PendingContextChunk(
            id=r.id,
            source_type=r.source_type,
            source_id=r.source_id,
            chunk_index=r.chunk_index,
            domain=r.domain,
            title=r.title,
            nationality_scope=r.nationality_scope,
            journey_stages=tuple(r.journey_stages or ()),
            procedure_tags=tuple(r.procedure_tags or ()),
            text=r.text,
            content_hash=r.content_hash,
        )
        for r in session.execute(query)
    ]


def _load_doc_outlines(
    session: Session, doc_keys: set[tuple[str, str]]
) -> dict[tuple[str, str], list[str]]:
    if not doc_keys:
        return {}
    by_doc: dict[tuple[str, str], list[str]] = {}
    rows = session.execute(
        select(Chunk.source_type, Chunk.source_id, Chunk.text)
        .where(Chunk.source_type.in_({st for st, _ in doc_keys}))
        .order_by(Chunk.source_type, Chunk.source_id, Chunk.chunk_index, Chunk.id)
    )
    for r in rows:
        key = (r.source_type, r.source_id)
        if key in doc_keys:
            by_doc.setdefault(key, []).append(r.text)
    return {key: build_document_outline(texts) for key, texts in by_doc.items()}


def _persist_context(
    engine: Engine, chunk_id: str, expected_hash: str, search_context: str
) -> int:
    stmt = (
        update(Chunk)
        .where(Chunk.id == chunk_id, Chunk.content_hash == expected_hash)
        .values(
            search_context=search_context,
            search_context_hash=expected_hash,
            embedding=None,
        )
    )
    with Session(engine) as session, session.begin():
        result = session.execute(stmt)
        return int(result.rowcount or 0) if isinstance(result, CursorResult) else 0


def contextualize_chunks(
    engine: Engine,
    generator: ContextGenerator | None,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    force: bool = False,
    workers: int = 4,
    on_progress: Callable[[ContextReport], None] | None = None,
) -> ContextReport:
    """Generate `search_context` prefixes for pending chunks and refresh BM25 stats on exit."""
    report = ContextReport()
    with Session(engine) as session:
        chunks = pending_context_chunks(session, force=force, limit=limit)
        if not chunks:
            return report
        outlines = _load_doc_outlines(session, {(c.source_type, c.source_id) for c in chunks})

    prompts = [
        (chunk, build_user_prompt(chunk, outlines.get((chunk.source_type, chunk.source_id), ())))
        for chunk in chunks
    ]
    if dry_run:
        report.chunks = len(prompts)
        report.estimated_prompt_tokens = sum(len(prompt) // 4 for _, prompt in prompts)
        return report
    if generator is None:
        raise ValueError("generator is required when dry_run is False")

    max_workers = max(1, workers)
    pool = ThreadPoolExecutor(max_workers=max_workers)
    try:
        prompt_iter = iter(prompts)
        in_flight: dict[Future[ContextResult], PendingContextChunk] = {}

        def _fill() -> None:
            while len(in_flight) < max_workers:
                item = next(prompt_iter, None)
                if item is None:
                    break
                chunk, prompt = item
                in_flight[pool.submit(generator.generate, prompt)] = chunk

        _fill()
        while in_flight:
            done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for future in done:
                chunk = in_flight.pop(future)
                res = future.result()
                updated = _persist_context(engine, chunk.id, chunk.content_hash, res.text)
                report.requests += 1
                report.prompt_tokens += res.prompt_tokens
                report.completion_tokens += res.completion_tokens
                report.chunks += updated
                report.skipped += 1 - updated
                if on_progress is not None:
                    on_progress(report)
            _fill()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        if report.chunks > 0:
            with Session(engine) as session, session.begin():
                session.execute(text("SELECT refresh_bm25_stats()"))
    return report
