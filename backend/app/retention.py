"""30-day rolling retention purge for `query_logs` (AGENTS.md rule 5, D-044).

Query logs hold the question text and retrieval diagnostics for product debugging, so they
are auto-purged after 30 days: `purge_old_query_logs` runs once at server start and then on
a schedule (`retention_loop`, started by the app lifespan). The purge is a plain
`DELETE FROM query_logs WHERE created_at < now() - interval '30 days'`.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import Engine, delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from db.models import QueryLog

log = logging.getLogger(__name__)

QUERY_LOG_RETENTION_DAYS = 30
PURGE_INTERVAL_S = 6 * 3600
"""The scheduled purge runs every 6 hours; startup always runs one pass immediately."""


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


async def retention_loop(interval_s: float = PURGE_INTERVAL_S) -> None:
    """Scheduled purge: forever, every `interval_s`, never raising into the lifespan. The
    blocking DELETE runs in a worker thread so the event loop is never stalled."""
    from app.ask import api_engine

    while True:
        try:
            deleted = await asyncio.to_thread(purge_old_query_logs, api_engine())
            if deleted:
                log.info("query_logs retention purge deleted %d rows older than 30 days", deleted)
        except Exception:
            log.exception("query_logs retention purge failed")
        await asyncio.sleep(interval_s)
