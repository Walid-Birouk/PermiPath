"""Periodic retention purges for `query_logs`, `usage_counters`, `tool_cache`, and `office_cache`.

- `query_logs` (AGENTS.md rule 5, D-044): 30-day rolling retention (`created_at < now - 30d`).
- `usage_counters` (rule 5): past UTC days (`day < today`) purged off the hot admission path.
- `tool_cache` & `office_cache`: expired TTL rows (`expires_at < now`), backed by their
  `expires_at` indexes.

`run_retention_pass` runs once at server start and then on a schedule (`retention_loop`, started
by the app lifespan).
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

from sqlalchemy import Engine, delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.runtime import api_engine
from db.models import OfficeCache, QueryLog, ToolCache, UsageCounter

log = logging.getLogger(__name__)

QUERY_LOG_RETENTION_DAYS = 30
PURGE_INTERVAL_S = 6 * 3600
"""The scheduled purge runs every 6 hours; startup always runs one pass immediately."""


@dataclass(frozen=True)
class RetentionSummary:
    query_logs: int = 0
    usage_counters: int = 0
    tool_cache: int = 0
    office_cache: int = 0

    @property
    def total(self) -> int:
        return self.query_logs + self.usage_counters + self.tool_cache + self.office_cache


def purge_cutoff(now: datetime, retention_days: int = QUERY_LOG_RETENTION_DAYS) -> datetime:
    return now - timedelta(days=retention_days)


def purge_old_query_logs(
    engine: Engine,
    *,
    now: datetime | None = None,
    retention_days: int = QUERY_LOG_RETENTION_DAYS,
) -> int:
    """Delete `query_logs` rows older than `retention_days`; returns the deleted row count."""
    cutoff = purge_cutoff(now or datetime.now(UTC), retention_days)
    with Session(engine) as session, session.begin():
        result = cast(
            "CursorResult[tuple[Any, ...]]",
            session.execute(delete(QueryLog).where(QueryLog.created_at < cutoff)),
        )
        return int(result.rowcount or 0)


def purge_stale_usage_counters(engine: Engine, *, today: date | None = None) -> int:
    """Delete `usage_counters` rows from past UTC days (`day < today`)."""
    cutoff_day = today or datetime.now(UTC).date()
    with Session(engine) as session, session.begin():
        result = cast(
            "CursorResult[tuple[Any, ...]]",
            session.execute(delete(UsageCounter).where(UsageCounter.day < cutoff_day)),
        )
        return int(result.rowcount or 0)


def purge_expired_caches(engine: Engine, *, now: datetime | None = None) -> tuple[int, int]:
    """Delete expired rows (`expires_at < now`) from `tool_cache` and `office_cache`."""
    cutoff = now or datetime.now(UTC)
    with Session(engine) as session, session.begin():
        tool_res = cast(
            "CursorResult[tuple[Any, ...]]",
            session.execute(delete(ToolCache).where(ToolCache.expires_at < cutoff)),
        )
        office_res = cast(
            "CursorResult[tuple[Any, ...]]",
            session.execute(delete(OfficeCache).where(OfficeCache.expires_at < cutoff)),
        )
        return int(tool_res.rowcount or 0), int(office_res.rowcount or 0)


def run_retention_pass(engine: Engine, *, now: datetime | None = None) -> RetentionSummary:
    """Run all retention purges in sequence and return per-table deleted row counts."""
    ts = now or datetime.now(UTC)
    q_deleted = purge_old_query_logs(engine, now=ts)
    u_deleted = purge_stale_usage_counters(engine, today=ts.date())
    t_deleted, o_deleted = purge_expired_caches(engine, now=ts)
    return RetentionSummary(
        query_logs=q_deleted,
        usage_counters=u_deleted,
        tool_cache=t_deleted,
        office_cache=o_deleted,
    )


async def retention_loop(interval_s: float = PURGE_INTERVAL_S) -> None:
    """Scheduled purge: forever, every `interval_s`, never raising into the lifespan. The
    blocking DELETEs run in a worker thread so the event loop is never stalled."""
    while True:
        try:
            summary = await asyncio.to_thread(run_retention_pass, api_engine())
            if summary.total:
                log.info(
                    "retention purge deleted query_logs=%d usage_counters=%d"
                    " tool_cache=%d office_cache=%d",
                    summary.query_logs,
                    summary.usage_counters,
                    summary.tool_cache,
                    summary.office_cache,
                )
        except Exception:
            log.exception("retention purge failed")
        await asyncio.sleep(interval_s)
