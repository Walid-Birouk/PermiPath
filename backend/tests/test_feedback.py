"""Tests for `POST /feedback` (thumbs up/down on a `query_logs` row, D-044): the write is
throttled per IP and bound to the caller by the HMAC `feedback_token` from `/ask`
(audit H1) — an id alone is useless, so 200/409-vs-404 is no longer an enumeration oracle."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.feedback import (
    get_feedback_guard,
    get_feedback_writer,
    make_feedback_token,
    verify_feedback_token,
)
from app.limits import Admission
from app.main import create_app


@pytest.fixture(autouse=True)
def _fixed_secret(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fixed IP_HASH_SECRET so tokens are computable and stable across the process."""
    monkeypatch.setenv("IP_HASH_SECRET", "feedback-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class AllowAllFeedback:
    """Fake FeedbackGuard: every vote is admitted."""

    def admit_feedback(
        self, client_ip: str, now: Any = None, *, brand: str = "feedback"
    ) -> Admission:
        return Admission("ok")


class RefuseFeedback:
    """Fake FeedbackGuard simulating an over-limit visitor (audit H1 throttle)."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def admit_feedback(
        self, client_ip: str, now: Any = None, *, brand: str = "feedback"
    ) -> Admission:
        self.seen.append(client_ip)
        return Admission("rate_limited", 3600, limit=10, used=11)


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
    app.dependency_overrides[get_feedback_guard] = lambda: AllowAllFeedback()
    return TestClient(app)


def vote(query_log_id: int, feedback: str, token: str | None = None) -> dict[str, Any]:
    """A vote payload with a valid token by default (tokens are required, audit H1)."""
    return {
        "query_log_id": query_log_id,
        "feedback": feedback,
        "feedback_token": token if token is not None else make_feedback_token(query_log_id),
    }


def test_feedback_route_is_mounted(client: TestClient) -> None:
    # 422 (validation) proves the route is mounted: a missing route would be 404/405.
    assert client.post("/feedback", json={}).status_code == 422


def test_first_vote_is_stored(client: TestClient, store: dict[int, str | None]) -> None:
    response = client.post("/feedback", json=vote(1, "up"))
    assert response.status_code == 200
    assert response.json() == {"id": 1, "feedback": "up"}
    assert store[1] == "up"


def test_second_vote_is_rejected_with_409(client: TestClient) -> None:
    response = client.post("/feedback", json=vote(2, "down"))
    assert response.status_code == 409
    assert response.json() == {"detail": "already_voted"}


def test_repeating_the_same_vote_is_idempotent(client: TestClient) -> None:
    """A retried first vote (same value) returns 200, not 409."""
    response = client.post("/feedback", json=vote(2, "up"))
    assert response.status_code == 200
    assert response.json() == {"id": 2, "feedback": "up"}


def test_unknown_query_log_is_404_with_a_valid_token(client: TestClient) -> None:
    response = client.post("/feedback", json=vote(999, "up"))
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


@pytest.mark.parametrize(
    "payload",
    [
        {"query_log_id": 1, "feedback": "maybe"},
        {"query_log_id": 0, "feedback": "up"},
        {"query_log_id": -3, "feedback": "down"},
        {"query_log_id": 1, "feedback": "up", "feedback_token": ""},  # empty token
        {"feedback": "up"},
        {"query_log_id": 1},
        {},
    ],
)
def test_invalid_feedback_payloads_are_422(client: TestClient, payload: dict[str, Any]) -> None:
    assert client.post("/feedback", json=payload).status_code == 422


def test_missing_feedback_token_is_422(client: TestClient) -> None:
    """The token is required (audit H1): without it the request never reaches the writer."""
    response = client.post("/feedback", json={"query_log_id": 1, "feedback": "up"})
    assert response.status_code == 422


def test_wrong_token_is_401(client: TestClient, store: dict[int, str | None]) -> None:
    """Audit H1: an id without its matching HMAC token is refused — sequential row ids are
    no longer an enumeration/write key."""
    response = client.post("/feedback", json=vote(1, "up", token="f" * 64))
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_feedback_token"}
    assert store[1] is None  # nothing was written


def test_non_ascii_token_is_401_not_500(client: TestClient) -> None:
    """A non-ASCII token is a plain 401 mismatch (bytes compare), never a TypeError 500."""
    response = client.post("/feedback", json=vote(1, "up", token="clé-sécrète"))
    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_feedback_token"}


def test_writer_failure_returns_503(client: TestClient) -> None:
    """Any writer error surfaces as a 503 JSON, never an unhandled 500 (audit H1)."""

    def broken(query_log_id: int, feedback: Any) -> Any:
        raise RuntimeError("db down")

    client.app.dependency_overrides[get_feedback_writer] = lambda: broken  # type: ignore[attr-defined]
    response = client.post("/feedback", json=vote(1, "up"))
    assert response.status_code == 503
    assert response.json() == {"detail": "feedback_unavailable"}


def test_rate_limited_guard_returns_429_with_retry_after(
    client: TestClient, store: dict[int, str | None]
) -> None:
    """Audit H1: the per-IP feedback throttle refuses before the token check and the write."""
    guard = RefuseFeedback()
    client.app.dependency_overrides[get_feedback_guard] = lambda: guard  # type: ignore[attr-defined]
    response = client.post("/feedback", json=vote(1, "up"))
    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    assert response.headers["retry-after"] == "3600"
    assert store[1] is None  # nothing was written
    # The guard ran on the canonicalized caller IP (TestClient's peer host is not an IP).
    assert guard.seen == ["unknown"]


def test_feedback_tokens_are_hmacs_over_the_row_id() -> None:
    """Tokens are deterministic per id, differ across ids, and verify only for their id."""
    token = make_feedback_token(42)
    assert token == make_feedback_token(42)
    assert token != make_feedback_token(43)
    assert verify_feedback_token(42, token)
    assert not verify_feedback_token(43, token)
    assert not verify_feedback_token(42, "0" * 64)


def test_write_feedback_maps_db_errors_to_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real writer maps SQLAlchemy errors to 503 feedback_unavailable (audit H1)."""
    from app.feedback import _write_feedback

    class _BrokenSession:
        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

        def __enter__(self) -> Any:
            raise SQLAlchemyError("database unavailable")

        def __exit__(self, *args: Any) -> None: ...

    monkeypatch.setattr("app.feedback.Session", _BrokenSession)
    with pytest.raises(HTTPException) as excinfo:
        _write_feedback(1, "up")
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == "feedback_unavailable"


def test_get_feedback_guard_is_the_cached_ask_guard() -> None:
    """The feedback guard is the same cached DatabaseGuard as /ask (one engine, one pool),
    exercising its separate `admit_feedback` counter namespace."""
    from app import runtime

    runtime._default_guard.cache_clear()
    try:
        assert get_feedback_guard() is runtime._default_guard()
    finally:
        runtime._default_guard.cache_clear()


@pytest.mark.db
def test_write_feedback_against_real_query_logs(
    migrated_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real writer: first vote stored, repeat -> already_voted, unknown id -> not_found."""
    from app.feedback import _write_feedback
    from db.models import QueryLog

    monkeypatch.setattr("app.runtime.api_engine", lambda: migrated_engine)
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
