"""Tests for the 30-day `query_logs` retention purge (`app.retention`, D-044)."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.retention import (
    QUERY_LOG_RETENTION_DAYS,
    purge_cutoff,
    purge_expired_caches,
    purge_old_query_logs,
    purge_stale_usage_counters,
    run_retention_pass,
)
from db.models import OfficeCache, QueryLog, ToolCache, UsageCounter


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


@pytest.mark.db
def test_purge_stale_usage_counters_and_expired_caches(migrated_engine: Engine) -> None:
    engine = migrated_engine
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    today = date(2026, 12, 15)
    yesterday = date(2026, 12, 14)
    with Session(engine) as session, session.begin():
        session.add_all(
            [
                UsageCounter(day=yesterday, visitor="stale-v", questions=4),
                UsageCounter(day=today, visitor="today-v", questions=2),
                ToolCache(
                    tool_name="employer",
                    cache_key="expired",
                    payload={"ok": True},
                    fetched_at=now - timedelta(days=8),
                    expires_at=now - timedelta(minutes=1),
                ),
                ToolCache(
                    tool_name="employer",
                    cache_key="fresh",
                    payload={"ok": True},
                    fetched_at=now,
                    expires_at=now + timedelta(hours=1),
                ),
                OfficeCache(
                    commune_code="75056",
                    payload={"name": "expired"},
                    fetched_at=now - timedelta(days=8),
                    expires_at=now - timedelta(seconds=10),
                ),
                OfficeCache(
                    commune_code="69123",
                    payload={"name": "fresh"},
                    fetched_at=now,
                    expires_at=now + timedelta(days=1),
                ),
            ]
        )

    assert purge_stale_usage_counters(engine, today=today) == 1
    assert purge_expired_caches(engine, now=now) == (1, 1)

    with Session(engine) as session:
        assert {r.day for r in session.execute(select(UsageCounter)).scalars()} == {today}
        assert {r.cache_key for r in session.execute(select(ToolCache)).scalars()} == {"fresh"}
        assert {r.commune_code for r in session.execute(select(OfficeCache)).scalars()} == {"69123"}


def test_run_retention_pass_combines_all_purges(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import retention as retention_mod

    monkeypatch.setattr(retention_mod, "purge_old_query_logs", lambda _e, now=None: 3)
    monkeypatch.setattr(retention_mod, "purge_stale_usage_counters", lambda _e, today=None: 2)
    monkeypatch.setattr(retention_mod, "purge_expired_caches", lambda _e, now=None: (4, 1))
    summary = run_retention_pass(object())  # type: ignore[arg-type]
    assert (summary.query_logs, summary.usage_counters) == (3, 2)
    assert (summary.tool_cache, summary.office_cache, summary.total) == (4, 1, 10)
