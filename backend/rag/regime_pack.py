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

import time
from collections.abc import Sequence
from datetime import date
from typing import Protocol

from sqlalchemy import and_, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from db.models import Chunk
from rag.precedence import get_regime, order
from rag.retrieval import RetrievedChunk
from rag.search import SearchResult

PACK_MAX_CHUNKS = 10
"""Hard cap on pack chunks merged into one answer context (prompt renders each chunk as
an excerpt, so this bounds pack prompt size)."""

PACK_BUDGET_CHARS = 12_000
"""Character budget (title + full text) for the non-core pack chunks, keeping prompts
bounded. Core governing sources are exempt (see `select_pack_chunks`)."""

MERGED_MAX_CHUNKS = 14
"""Hard cap on total chunks (pack + non-pack hybrid tail) returned by `merge_pack`. Every
pack chunk is preserved intact so `<regime_pack>` stays byte-identical for provider prefix
caching; non-pack hybrid chunks fill the remaining `max(0, max_chunks - len(pack_ids))`
slots in `precedence.order` rank (at least 4 hybrid slots even on a full 10-chunk pack)."""


def _ref(source_type: str, source_id: str, core: bool = False) -> tuple[str, str, bool]:
    return (source_type, source_id, core)


# Pack definitions: regime_id -> context -> prioritised (source_type, source_id, core).
# `core` entries are guaranteed at least one chunk each (highest-priority governing
# sources); non-core entries fill the remaining chunk/char budget in priority order.
# Contexts: "core" (residence rights) and "work" (work authorisation / status change).
# Every `source_id` below is an actually-ingested id in Postgres; Légifrance law
# articles are keyed by their ingested `cid` (ingestion/legifrance/loader.py).

# Common-law work-authorisation sources (Code du travail + the consolidated arrete of
# 2021-04-01 + general Service-Public sheets) shared by the non-Algerian work packs.
_COMMON_WORK: tuple[tuple[str, str, bool], ...] = (
    _ref("law", "LEGIARTI000018495606", core=True),  # Code du travail R. 5221-20
    _ref("law", "arrete-2021-04-01-autorisation-travail:article-3", core=True),
    _ref("fact_sheet", "F2728", core=True),  # autorisation de travail salarié (general)
    _ref("law", "LEGIARTI000018495608"),  # R. 5221-21
    _ref("law", "arrete-2021-04-01-autorisation-travail:article-7"),
    _ref("fact_sheet", "F2229"),  # étudiant étranger travaillant après ses études
    _ref("fact_sheet", "F16922"),  # carte talent
)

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
    "tunisian_1988": {
        # Franco-Tunisian agreement of 17 Mar 1988 (as amended) + 2008 Protocol.
        "core": (
            _ref("treaty", "accord-franco-tunisien-1988:article-1", core=True),
            _ref("treaty", "accord-franco-tunisien-1988:article-5", core=True),
            _ref("treaty", "accord-franco-tunisien-1988:article-7"),
            _ref("treaty", "accord-franco-tunisien-1988:article-10"),  # 10-year residence in France
            _ref("treaty", "accord-franco-tunisien-1988:article-11"),  # residual CESEDA clause
        ),
        "work": (
            _ref("treaty", "accord-franco-tunisien-1988:article-3", core=True),
            _ref("treaty", "accord-franco-tunisien-1988:protocole-2008-article-2-3", core=True),
            _ref("treaty", "accord-franco-tunisien-1988:protocole-2008-annexe-1"),
            _ref("treaty", "accord-franco-tunisien-1988:article-3-bis"),
            _ref("treaty", "accord-franco-tunisien-1988:protocole-2008-article-2-2"),
            *_COMMON_WORK,
        ),
    },
    "moroccan_1987": {
        # Franco-Moroccan agreement of 9 Oct 1987 (partial exclusivity).
        "core": (
            _ref("treaty", "accord-franco-marocain-1987:article-1", core=True),
            _ref("treaty", "accord-franco-marocain-1987:article-5", core=True),
            _ref("treaty", "accord-franco-marocain-1987:article-7"),
            _ref("treaty", "accord-franco-marocain-1987:article-9"),  # residual CESEDA clause
        ),
        "work": (
            _ref("treaty", "accord-franco-marocain-1987:article-3", core=True),
            _ref("treaty", "accord-franco-marocain-1987:article-7"),
            *_COMMON_WORK,
        ),
    },
    "eu_eea_swiss": {
        # EU/EEA/Swiss free movement: no CESEDA articles are indexed for EU citizens,
        # so the pack is built from the Service-Public EU sheets present in `chunks`.
        "core": (
            _ref("fact_sheet", "F16003", core=True),  # citoyen UE/EEE/Suisse travaillant
            _ref("fact_sheet", "F2651", core=True),  # séjour de longue durée d'un Européen
            _ref("fact_sheet", "F19315"),  # membre de famille d'un Européen
        ),
        "work": (
            _ref("fact_sheet", "F16003", core=True),
            _ref("fact_sheet", "F13519"),  # étudiant européen travaillant en France
            _ref("fact_sheet", "F22116"),  # carte de séjour d'un étudiant européen
        ),
    },
    "general": {
        # Common-law third-country nationals: CESEDA residence provisions + general sheets.
        "core": (
            _ref("law", "LEGIARTI000042801368", core=True),  # CESEDA R. 432-2
            _ref("law", "LEGIARTI000042801306", core=True),  # CESEDA R. 431-2
            _ref("fact_sheet", "F2208", core=True),  # carte de résident de 10 ans
            _ref("fact_sheet", "F2209"),  # vie privée et familiale
            _ref("fact_sheet", "F15763"),  # récépissé de demande de titre de séjour
        ),
        "work": (
            *_COMMON_WORK,
            _ref("fact_sheet", "F17319"),  # recherche d'emploi / création d'entreprise
        ),
    },
}


class RegimePackSource(Protocol):
    """Read-only source of Regime Pack chunks (Postgres in production, fake in tests)."""

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]: ...


PACK_CACHE_TTL_SECONDS = 300.0
"""Default TTL of the per-instance pack cache (monotonic clock), bounding how long a
pack result is reused within one source instance. `ttl_seconds <= 0` disables caching."""


class PostgresRegimePackSource:
    """Fetches pack chunks with a read-only SELECT on `chunks`, in-force on `on`.

    Results are cached **on this instance only** (never a module-level global, so separate
    `make_agent` / database instances cannot cross-contaminate), keyed by
    `(regime_id, context)`, expiring after `ttl_seconds` on the `time.monotonic()` clock.
    The cache stores an immutable `tuple` and every call returns a fresh `list(...)` copy,
    so downstream list mutations cannot pollute later turns; `RetrievedChunk` is a frozen
    dataclass, so its fields (e.g. `score`) cannot be mutated downstream either.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        max_chunks: int = PACK_MAX_CHUNKS,
        budget_chars: int = PACK_BUDGET_CHARS,
        ttl_seconds: float = PACK_CACHE_TTL_SECONDS,
    ) -> None:
        self._engine = engine
        self._max_chunks = max_chunks
        self._budget_chars = budget_chars
        self._ttl_seconds = ttl_seconds
        # (regime_id, context) -> (monotonic timestamp, frozen pack chunks).
        self._cache: dict[tuple[str, str], tuple[float, tuple[RetrievedChunk, ...]]] = {}

    def clear_cache(self) -> None:
        """Drop all cached packs; the next `pack_chunks` call re-queries."""
        self._cache.clear()

    def pack_chunks(self, regime_id: str, context: str, on: date) -> list[RetrievedChunk]:
        entries = REGIME_PACKS.get(regime_id, {}).get(context) or REGIME_PACKS.get(
            regime_id, {}
        ).get("core")
        if not entries:
            return []
        key = (regime_id, context)
        caching = self._ttl_seconds > 0
        if caching:
            now = time.monotonic()
            hit = self._cache.get(key)
            if hit is not None and now - hit[0] < self._ttl_seconds:
                # Fresh list copy on every hit: the cached tuple is never handed out.
                return list(hit[1])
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
        pack = tuple(_row_to_chunk(row) for row in selected)
        if caching:
            self._cache[key] = (time.monotonic(), pack)
        return list(pack)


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
    found: SearchResult,
    pack: Sequence[RetrievedChunk],
    *,
    max_chunks: int = MERGED_MAX_CHUNKS,
) -> tuple[SearchResult, list[str]]:
    """Merge pack chunks into a retrieval result, deduplicated by chunk id and capped at
    `max_chunks` total.

    Retrieved chunks win over pack chunks with the same id (they carry real fusion scores).
    Every pack chunk is always preserved and `pack_ids` stays in exact deterministic pack
    priority order so `<regime_pack>` stays byte-identical across queries sharing a regime
    (provider prefix cache). Non-pack hybrid chunks are deduplicated against `pack_ids`
    first (so overlapping chunks never consume hybrid slots), ranked with `precedence.order`,
    and sliced to `max(0, max_chunks - len(pack_ids))` so only the lowest-ranked non-pack
    tail is dropped.
    """
    if not pack:
        return found, []
    retrieved_by_id = {c.id: c for c in found.chunks}
    pack_ids: list[str] = []
    seen_pack: set[str] = set()
    pack_chunks: list[RetrievedChunk] = []
    for chunk in pack:
        if chunk.id in seen_pack:
            continue
        seen_pack.add(chunk.id)
        pack_ids.append(chunk.id)
        # Retrieved copy wins over pack copy so real fusion scores are preserved.
        pack_chunks.append(retrieved_by_id.get(chunk.id, chunk))

    seen_hybrid: set[str] = set()
    non_pack_hybrid: list[RetrievedChunk] = []
    for chunk in found.chunks:
        if chunk.id in seen_pack or chunk.id in seen_hybrid:
            continue
        seen_hybrid.add(chunk.id)
        non_pack_hybrid.append(chunk)

    hybrid_slots = max(0, max_chunks - len(pack_ids))
    if hybrid_slots:
        if (
            found.decision.exclusivity == "partial"
            and found.decision.governing == "agreement"
            and any(c.source_type == "treaty" for c in pack_chunks)
        ):
            # Partial-exclusivity regime whose pack already supplies governing treaty
            # articles: preserve the regime's residual clause (if configured and not
            # already in the pack) and give the remaining hybrid slots to non-treaty
            # general-law chunks so extra non-pack treaty articles never evict CESEDA /
            # Service-Public evidence for points the agreement leaves to French law.
            residual_id = get_regime(found.decision.regime_id).residual_clause_source_id
            pack_source_ids = {c.source_id for c in pack_chunks}
            reserved_residual: list[RetrievedChunk] = []
            if residual_id is not None and residual_id not in pack_source_ids:
                candidate = next((c for c in non_pack_hybrid if c.source_id == residual_id), None)
                if candidate is not None:
                    reserved_residual.append(candidate)
            reserved_ids = {c.id for c in reserved_residual}
            general_hybrid = [
                c for c in non_pack_hybrid if c.id not in reserved_ids and c.source_type != "treaty"
            ]
            other_treaty_hybrid = [
                c for c in non_pack_hybrid if c.id not in reserved_ids and c.source_type == "treaty"
            ]
            kept_hybrid = [
                *reserved_residual,
                *order(general_hybrid, found.decision),
                *order(other_treaty_hybrid, found.decision),
            ][:hybrid_slots]
        else:
            kept_hybrid = order(non_pack_hybrid, found.decision)[:hybrid_slots]
    else:
        kept_hybrid = []
    merged = order([*pack_chunks, *kept_hybrid], found.decision)
    result = SearchResult(
        chunks=merged,
        decision=found.decision,
        embedding_tokens=found.embedding_tokens,
        pool_chunks=found.pool_chunks,
    )
    return result, pack_ids
