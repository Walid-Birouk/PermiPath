"""Deterministic Regime Pack assembly (the CAG layer of the Hybrid CAG-RAG design).

Hybrid retrieval caps the candidate pool (`depth`, per-source caps in `rag.search`), so a
critical regime source can fall outside the top-20 even when it governs the answer (the
2026-12-11 benchmark showed `fact_sheet:F2215`, `law:LEGIARTI000018495606` (CESEDA
R. 5221-20) and `law:arrete-2021-04-01-autorisation-travail:*` missing from the top-20 on
Algerian work/status-change queries). A Regime Pack deterministically re-includes the
high-priority grounded chunks of the active regime, merged with hybrid retrieval and
deduplicated by chunk id, so governing sources are never lost to retrieval recall.

Pack membership is data (source refs), never legal figures: no SMIC amount, threshold or
deadline is hardcoded here (AGENTS.md, rule 6). Chunks are read from Postgres with SELECT
only and bounded by a character/count budget so prompts stay bounded.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from sqlalchemy import and_, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from db.models import Chunk
from rag.precedence import order
from rag.retrieval import RetrievedChunk
from rag.search import SearchResult

PACK_MAX_CHUNKS = 10
"""Hard cap on pack chunks merged into one answer context (prompt renders each chunk as
an excerpt, so this bounds pack prompt size)."""

PACK_BUDGET_CHARS = 12_000
"""Character budget (title + full text) for the non-core pack chunks, keeping prompts
bounded. Core governing sources are exempt (see `select_pack_chunks`)."""


def _ref(source_type: str, source_id: str, core: bool = False) -> tuple[str, str, bool]:
    return (source_type, source_id, core)


# Pack definitions: regime_id -> context -> prioritised (source_type, source_id, core).
# `core` entries are guaranteed at least one chunk each (highest-priority governing
# sources); non-core entries fill the remaining chunk/char budget in priority order.
# Contexts: "core" (residence rights) and "work" (work authorisation / status change).
REGIME_PACKS: dict[str, dict[str, tuple[tuple[str, str, bool], ...]]] = {
    "algerian_1968": {
        # Franco-Algerian agreement of 27 Dec 1968, key residence provisions.
        "core": (
            _ref("treaty", "accord-franco-algerien-1968:article-7", core=True),
            _ref("fact_sheet", "F2215", core=True),
            _ref("fact_sheet", "F2733", core=True),
            _ref("treaty", "accord-franco-algerien-1968:article-7-bis"),
            _ref("treaty", "accord-franco-algerien-1968:article-5"),
        ),
        # Work authorisation / student -> salarie status change: agreement article 7,
        # the Algerian-specific work-authorisation sheets, CESEDA R. 5221-20 (Code du
        # travail article LEGIARTI000018495606, manifest label "R5221-20") and the
        # consolidated arrete of 2021-04-01 (work-authorisation document list).
        "work": (
            _ref("treaty", "accord-franco-algerien-1968:article-7", core=True),
            _ref("fact_sheet", "F2733", core=True),
            _ref("fact_sheet", "F2215", core=True),
            # Ingestion keys law chunks by `cid` (ingestion/legifrance/loader.py), so the
            # pack refs use the ingested root cids, which hold the 2024-09-01 in-force text.
            _ref("law", "LEGIARTI000018495606", core=True),  # R. 5221-20
            _ref("law", "arrete-2021-04-01-autorisation-travail:article-3", core=True),
            _ref("law", "LEGIARTI000018495608"),  # R. 5221-21
            _ref("law", "arrete-2021-04-01-autorisation-travail:article-7"),
        ),
    },
}

WORK_CONTEXT_STAGES = frozenset({"job_offer", "working", "finishing"})


def pack_context(stage: str | None, domain: str | None) -> str:
    """`work` for work-authorisation / status-change questions, else `core`."""
    if stage in WORK_CONTEXT_STAGES or domain == "labor":
        return "work"
    return "core"


class RegimePackSource(Protocol):
    """Read-only source of Regime Pack chunks (Postgres in production, fake in tests)."""

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]: ...


class PostgresRegimePackSource:
    """Fetches pack chunks with a read-only SELECT on `chunks`, in-force on `on`."""

    def __init__(
        self,
        engine: Engine,
        *,
        max_chunks: int = PACK_MAX_CHUNKS,
        budget_chars: int = PACK_BUDGET_CHARS,
    ) -> None:
        self._engine = engine
        self._max_chunks = max_chunks
        self._budget_chars = budget_chars

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]:
        entries = REGIME_PACKS.get(regime_id, {}).get(context) or REGIME_PACKS.get(
            regime_id, {}
        ).get("core")
        if not entries:
            return []
        conditions = or_(
            *[and_(Chunk.source_type == st, Chunk.source_id == sid) for st, sid, _ in entries]
        )
        in_force = and_(
            or_(Chunk.in_force_from.is_(None), Chunk.in_force_from <= on),
            or_(Chunk.in_force_to.is_(None), Chunk.in_force_to > on),
        )
        stmt = (
            select(Chunk)
            .where(conditions, in_force)
            .order_by(Chunk.source_type, Chunk.source_id, Chunk.chunk_index)
        )
        with Session(self._engine) as session:
            rows = list(session.execute(stmt).scalars().all())
        selected = select_pack_chunks(
            rows, entries, max_chunks=self._max_chunks, budget_chars=self._budget_chars
        )
        return [_row_to_chunk(row) for row in selected]


def select_pack_chunks(
    rows: Sequence[Chunk],
    entries: Sequence[tuple[str, str, bool]],
    *,
    max_chunks: int = PACK_MAX_CHUNKS,
    budget_chars: int = PACK_BUDGET_CHARS,
) -> list[Chunk]:
    """Pure pack selection: order rows by pack priority (then chunk index) and admit them
    under two caps.

    - Core entries (the governing sources: treaty article 7, F2733, F2215, R. 5221-20,
      the consolidated arrete) are guaranteed their first chunk each, in priority order,
      even if that alone would exceed `budget_chars` — a pack never loses a governing source.
    - Every other chunk is admitted only while `len(out) < max_chunks` and the running
      title+text total stays within `budget_chars`; an over-budget chunk is skipped (a
      smaller later chunk may still fit).
    """
    priority = {f"{st}:{sid}": i for i, (st, sid, _) in enumerate(entries)}
    core_refs = {f"{st}:{sid}" for st, sid, core in entries if core}
    ordered = sorted(
        rows,
        key=lambda r: (priority.get(f"{r.source_type}:{r.source_id}", 10**6), r.chunk_index),
    )

    def cost(row: Chunk) -> int:
        return len(row.title or "") + len(row.text or "")

    # Reserved: the first chunk (lowest index) of each core source, so a source with many
    # chunks can never starve the later core sources of their guaranteed chunk.
    reserved: set[int] = set()
    seen: set[str] = set()
    for row in ordered:
        ref = f"{row.source_type}:{row.source_id}"
        if ref in core_refs and ref not in seen:
            seen.add(ref)
            reserved.add(id(row))

    out: list[Chunk] = []
    used = 0
    # Pass 1: reserved core chunks, in pack priority order, bounded only by max_chunks
    # (they bypass the char budget so a governing source is never dropped for size).
    for row in ordered:
        if len(out) >= max_chunks:
            break
        if id(row) in reserved:
            used += cost(row)
            out.append(row)
    # Pass 2: all remaining chunks in priority order, under both caps; an over-budget
    # chunk is skipped (a smaller later chunk may still fit).
    for row in ordered:
        if len(out) >= max_chunks:
            break
        if id(row) in reserved:
            continue
        c = cost(row)
        if used + c > budget_chars:
            continue
        used += c
        out.append(row)
    return out


def _row_to_chunk(row: Chunk) -> RetrievedChunk:
    return RetrievedChunk(
        id=row.id,
        source_type=row.source_type,
        source_id=row.source_id,
        title=row.title,
        url=row.url,
        text=row.text,
        nationality_scope=row.nationality_scope,
        authority=row.authority,
        score=0.0,
        lexical_rank=None,
        vector_rank=None,
        in_force_from=row.in_force_from,
        source_updated_at=row.source_updated_at,
        fetched_at=row.fetched_at,
        domain=str(row.domain or "immigration"),
    )


def merge_pack(
    found: SearchResult, pack: Sequence[RetrievedChunk]
) -> tuple[SearchResult, list[str]]:
    """Merge pack chunks into a retrieval result, deduplicated by chunk id.

    Retrieved chunks win over pack chunks with the same id (they carry real fusion
    scores); pack chunks are appended and the deterministic `precedence.order` is
    re-applied so a governing treaty chunk still ranks first. Returns the new
    `SearchResult` and the ids of the pack chunks that survived the merge.
    """
    if not pack:
        return found, []
    by_id = {c.id: c for c in found.chunks}
    added: list[RetrievedChunk] = []
    for chunk in pack:
        if chunk.id not in by_id:
            by_id[chunk.id] = chunk
            added.append(chunk)
    merged = order(list(by_id.values()), found.decision)
    result = SearchResult(
        chunks=merged,
        decision=found.decision,
        embedding_tokens=found.embedding_tokens,
        pool_chunks=found.pool_chunks,
    )
    return result, [c.id for c in added]


@dataclass(frozen=True)
class RegimePackPlan:
    """What the graph asked for: regime, context and the chunk ids merged in."""

    regime_id: str
    context: str
    chunk_ids: tuple[str, ...]
