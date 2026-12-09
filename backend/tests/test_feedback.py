"""Tests for `POST /feedback` (thumbs up/down on a `query_logs` row, D-044)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.feedback import get_feedback_writer
from app.main import create_app


@pytest.fixture
def store() -> dict[int, str | None]:
    return {1: None, 2: "up"}


@pytest.fixture
def client(store: dict[int, str | None]) -> TestClient:
    app = create_app()

    def writer(query_log_id: int, feedback: Any) -> Any:
        if query_log_id not in store:
            return "not_found"
        if store[query_log_id] is None:
            store[query_log_id] = feedback
            return "stored"
        # Re-voting the same value is idempotent; a different value conflicts.
        return "stored" if store[query_log_id] == feedback else "already_voted"

    app.dependency_overrides[get_feedback_writer] = lambda: writer
    return TestClient(app)


def test_feedback_route_is_mounted(client: TestClient) -> None:
    # 422 (validation) proves the route is mounted: a missing route would be 404/405.
    assert client.post("/feedback", json={}).status_code == 422


def test_first_vote_is_stored(client: TestClient, store: dict[int, str | None]) -> None:
    response = client.post("/feedback", json={"query_log_id": 1, "feedback": "up"})
    assert response.status_code == 200
    assert response.json() == {"id": 1, "feedback": "up"}
    assert store[1] == "up"


def test_second_vote_is_rejected_with_409(client: TestClient) -> None:
    response = client.post("/feedback", json={"query_log_id": 2, "feedback": "down"})
    assert response.status_code == 409
    assert response.json() == {"detail": "already_voted"}


def test_repeating_the_same_vote_is_idempotent(client: TestClient) -> None:
    """A retried first vote (same value) returns 200, not 409."""
    response = client.post("/feedback", json={"query_log_id": 2, "feedback": "up"})
    assert response.status_code == 200
    assert response.json() == {"id": 2, "feedback": "up"}


def test_unknown_query_log_is_404(client: TestClient) -> None:
    response = client.post("/feedback", json={"query_log_id": 999, "feedback": "up"})
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


@pytest.mark.parametrize(
    "payload",
    [
        {"query_log_id": 1, "feedback": "maybe"},
        {"query_log_id": 0, "feedback": "up"},
        {"query_log_id": -3, "feedback": "down"},
        {"feedback": "up"},
        {"query_log_id": 1},
        {},
    ],
)
def test_invalid_feedback_payloads_are_422(client: TestClient, payload: dict[str, Any]) -> None:
    assert client.post("/feedback", json=payload).status_code == 422


@pytest.mark.db
def test_write_feedback_against_real_query_logs(
    migrated_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real writer: first vote stored, repeat -> already_voted, unknown id -> not_found."""
    from app.feedback import _write_feedback
    from db.models import QueryLog

    monkeypatch.setattr("app.ask.api_engine", lambda: migrated_engine)
    with Session(migrated_engine) as session, session.begin():
        row = QueryLog(tier="anon", outcome="ok", question_text="Une question ?")
        session.add(row)
        session.flush()
        row_id = row.id
    assert _write_feedback(row_id, "up") == "stored"
    assert _write_feedback(row_id, "up") == "stored"  # same vote again: idempotent
    assert _write_feedback(row_id, "down") == "already_voted"
    assert _write_feedback(row_id + 999, "up") == "not_found"
    with Session(migrated_engine) as session:
        stored = session.execute(select(QueryLog).where(QueryLog.id == row_id)).scalar_one()
    assert stored.feedback == "up"
