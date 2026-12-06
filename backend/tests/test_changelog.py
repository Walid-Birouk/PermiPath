"""Tests for `GET /changelog` (Phase 3).

The `changelog` table holds only ingestion metadata about official sources (never user
data, AGENTS.md, rule 5), so the fixtures are invented source-change records. The DB
query runs against an in-memory SQLite database (`ChangelogEntry` has no Postgres-specific
columns); the endpoint itself is tested with an overridden provider, like `test_usage.py`.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, create_engine
from sqlalchemy.orm import Session

from app.changelog import (
    MAX_LIMIT,
    ChangelogEntryOut,
    get_changelog_provider,
    query_changelog,
)
from app.main import create_app
from db.models import Base, ChangelogEntry

T0 = datetime(2026, 12, 1, 3, 0, 0, tzinfo=UTC)
ALLOWED_FIELDS = {
    "id",
    "source_type",
    "source_id",
    "chunk_id",
    "change_type",
    "summary",
    "status",
    "detected_at",
    "reviewed_at",
}


def make_engine() -> Engine:
    engine = create_engine("sqlite://")
    tables: list[Table] = [ChangelogEntry.__table__]  # type: ignore[list-item]
    Base.metadata.create_all(engine, tables=tables)
    return engine


def add_entry(
    engine: Engine,
    *,
    id: int,
    source_type: str = "fact_sheet",
    source_id: str = "F1",
    chunk_id: str | None = "F1:0",
    change_type: str = "modified",
    status: str = "pending",
    detected_at: datetime,
    reviewed_at: datetime | None = None,
) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            ChangelogEntry(
                id=id,
                source_type=source_type,
                source_id=source_id,
                chunk_id=chunk_id,
                change_type=change_type,
                old_hash="fake-old",
                new_hash="fake-new",
                summary=f"Fake change on {source_id}",
                status=status,
                detected_at=detected_at,
                reviewed_at=reviewed_at,
            )
        )


def seeded_engine() -> Engine:
    engine = make_engine()
    add_entry(
        engine,
        id=1,
        detected_at=T0,
        change_type="added",
        status="reviewed",
        reviewed_at=T0 + timedelta(days=1),
    )
    add_entry(
        engine,
        id=2,
        detected_at=T0 + timedelta(hours=2),
        source_type="law",
        source_id="LEGIX",
        chunk_id=None,
        change_type="removed",
    )
    add_entry(
        engine,
        id=3,
        detected_at=T0 + timedelta(hours=1),
        status="reviewed",
        reviewed_at=T0 + timedelta(hours=3),
    )
    return engine


def test_query_orders_most_recent_first() -> None:
    rows = query_changelog(seeded_engine(), limit=50, status=None, source_type=None)
    assert [r.source_id for r in rows] == ["LEGIX", "F1", "F1"]  # newest first
    assert rows[0].change_type == "removed" and rows[0].chunk_id is None
    assert rows[2].change_type == "added" and rows[2].reviewed_at is not None


def test_query_limit_is_bounded() -> None:
    rows = query_changelog(seeded_engine(), limit=MAX_LIMIT + 50, status=None, source_type=None)
    assert len(rows) == 3  # only 3 rows exist; the limit can never exceed MAX_LIMIT


def test_query_filters_by_status_and_source_type() -> None:
    engine = seeded_engine()
    pending = query_changelog(engine, limit=50, status="pending", source_type=None)
    assert all(r.status == "pending" for r in pending) and len(pending) == 1
    laws = query_changelog(engine, limit=50, status=None, source_type="law")
    assert [r.source_id for r in laws] == ["LEGIX"]
    none = query_changelog(engine, limit=50, status="rejected", source_type="treaty")
    assert none == []


def _provider(entries: list[ChangelogEntryOut]) -> Any:
    return lambda: lambda limit, status, source_type: entries


def test_endpoint_returns_only_source_metadata() -> None:
    sample = [
        ChangelogEntryOut(
            id=1,
            source_type="fact_sheet",
            source_id="F1",
            chunk_id="F1:0",
            change_type="modified",
            summary="Fake change on F1",
            status="pending",
            detected_at=T0,
            reviewed_at=None,
        )
    ]
    app = create_app()
    app.dependency_overrides[get_changelog_provider] = _provider(sample)
    client = TestClient(app)

    res = client.get("/changelog")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 1 and len(body["entries"]) == 1
    entry: dict[str, Any] = body["entries"][0]
    assert set(entry) == ALLOWED_FIELDS  # no hashes, never any user text
    assert entry["source_id"] == "F1" and entry["status"] == "pending"
    assert entry["detected_at"] == "2026-12-01T03:00:00Z"

    # The filters reach the provider unchanged.
    seen: list[tuple[int, str | None, str | None]] = []

    def recording(
        limit: int, status: str | None, source_type: str | None
    ) -> list[ChangelogEntryOut]:
        seen.append((limit, status, source_type))
        return []

    app.dependency_overrides[get_changelog_provider] = lambda: recording
    assert client.get("/changelog").status_code == 200
    assert client.get("/changelog", params={"limit": 5}).status_code == 200
    assert (
        client.get("/changelog", params={"status": "reviewed", "source_type": "law"}).status_code
        == 200
    )
    assert seen == [(50, None, None), (5, None, None), (50, "reviewed", "law")]


@pytest.mark.parametrize("limit", [0, -1, MAX_LIMIT + 1])
def test_endpoint_rejects_out_of_range_limit(limit: int) -> None:
    app = create_app()
    app.dependency_overrides[get_changelog_provider] = _provider([])
    client = TestClient(app)
    assert client.get("/changelog", params={"limit": limit}).status_code == 422
