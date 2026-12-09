"""Tests for the 30-day `query_logs` retention purge (`app.retention`, D-044)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.retention import QUERY_LOG_RETENTION_DAYS, purge_cutoff, purge_old_query_logs
from db.models import QueryLog


def test_retention_is_30_days() -> None:
    assert QUERY_LOG_RETENTION_DAYS == 30


def test_purge_cutoff_is_now_minus_retention() -> None:
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    assert purge_cutoff(now) == datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    assert purge_cutoff(now, retention_days=7) == datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.mark.db
def test_purge_deletes_only_rows_older_than_30_days(migrated_engine: Engine) -> None:
    engine = migrated_engine
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        old = QueryLog(tier="anon", outcome="ok", created_at=now - timedelta(days=31))
        recent = QueryLog(
            tier="account", outcome="rate_limited", created_at=now - timedelta(days=29)
        )
        session.add_all([old, recent])
        session.flush()
        old_id, recent_id = old.id, recent.id
    deleted = purge_old_query_logs(engine, now=now)
    assert deleted == 1
    with Session(engine) as session:
        remaining = {row.id for row in session.execute(select(QueryLog)).scalars()}
    assert remaining == {recent_id}
    assert old_id not in remaining


@pytest.mark.db
def test_purge_keeps_rows_at_the_boundary(migrated_engine: Engine) -> None:
    """A row exactly 30 days old is kept: the purge is `created_at < now() - 30 days`
    (strictly older), so the boundary itself survives."""
    engine = migrated_engine
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        boundary = QueryLog(tier="anon", outcome="ok", created_at=now - timedelta(days=30))
        session.add(boundary)
        session.flush()
        boundary_id = boundary.id
    assert purge_old_query_logs(engine, now=now) == 0
    with Session(engine) as session:
        assert session.get(QueryLog, boundary_id) is not None
