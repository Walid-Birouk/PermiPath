"""`POST /feedback`: record a thumbs up/down against one `query_logs` row (D-044).

The `/ask` response carries the row's `query_log_id` plus an HMAC `feedback_token` over it;
the frontend sends both back with the vote. Because the token is an unforgeable HMAC
(`IP_HASH_SECRET`, else a random per-process secret), an id alone is useless — the
200/409-vs-404 existence oracle on sequential ids is gone (audit H1) — and the write is
throttled by the per-IP feedback guard (`app.limits.FeedbackGuard`, own counter namespace).
First vote wins (`feedback` stays once set), so a row can never be flipped — 409
`already_voted` on a repeat, 404 `not_found` on an unknown (or already purged — rows live
30 days, `app/retention`) id, 503 `feedback_unavailable` when the database write fails.
Works for anonymous and account requests alike: the vote is attached to the log row, not to
an identity, and no user id is stored.
"""

import hashlib
import hmac
import secrets
from collections.abc import Callable
from typing import Annotated, Any, Literal, cast

import sqlalchemy.exc
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.limits import FeedbackGuard

router = APIRouter()

FeedbackValue = Literal["up", "down"]
WriteResult = Literal["stored", "already_voted", "not_found"]
FeedbackWriter = Callable[[int, FeedbackValue], WriteResult]

_FALLBACK_SECRET: bytes | None = None
"""Per-process fallback when `IP_HASH_SECRET` is unset (same pattern as `app.ask._default_guard`):
counts reset on restart, tokens issued before the restart stop verifying — set the secret in
production."""


def _feedback_secret() -> bytes:
    from app.config import get_settings

    secret = get_settings().ip_hash_secret
    if secret is not None:
        return secret.get_secret_value().encode()
    global _FALLBACK_SECRET
    if _FALLBACK_SECRET is None:
        _FALLBACK_SECRET = secrets.token_bytes(32)
    return _FALLBACK_SECRET


def make_feedback_token(query_log_id: int) -> str:
    """The unforgeable per-row feedback token: `HMAC(secret, "feedback:<id>")`. Sent back by
    `POST /ask` and required by `POST /feedback`, so votes can only target ids the caller
    actually received (audit H1)."""
    return hmac.new(
        _feedback_secret(), f"feedback:{query_log_id}".encode(), hashlib.sha256
    ).hexdigest()


def verify_feedback_token(query_log_id: int, token: str) -> bool:
    """Constant-time token check. BYTES, not str: a non-ASCII `feedback_token` is a plain
    mismatch, never a `TypeError` (same latin-1 lesson as audit H3)."""
    return hmac.compare_digest(make_feedback_token(query_log_id).encode(), token.encode("utf-8"))


class FeedbackRequest(BaseModel):
    query_log_id: int = Field(gt=0, description="The `query_log_id` returned by `POST /ask`.")
    feedback: FeedbackValue
    feedback_token: str = Field(
        min_length=1,
        description="The `feedback_token` returned by `POST /ask` for this `query_log_id`.",
    )


class FeedbackOut(BaseModel):
    id: int
    feedback: FeedbackValue


def _write_feedback(query_log_id: int, feedback: FeedbackValue) -> WriteResult:
    from app.ask import api_engine
    from db.models import QueryLog

    try:
        with Session(api_engine()) as session, session.begin():
            # One atomic statement: the `feedback IS NULL` predicate makes the first vote win
            # even under concurrent requests (no read-then-write race), and re-voting the SAME
            # value stays idempotent (200) while a different value is a 409.
            result = cast(
                "CursorResult[tuple[Any, ...]]",
                session.execute(
                    update(QueryLog)
                    .where(QueryLog.id == query_log_id, QueryLog.feedback.is_(None))
                    .values(feedback=feedback)
                ),
            )
            if result.rowcount:
                return "stored"
            row = session.execute(
                select(QueryLog.feedback).where(QueryLog.id == query_log_id)
            ).scalar_one_or_none()
            if row is None:
                return "not_found"
            return "stored" if row == feedback else "already_voted"
    except sqlalchemy.exc.SQLAlchemyError as exc:
        # The database write must surface as a 503, never an unhandled 500 (audit H1).
        raise HTTPException(status_code=503, detail="feedback_unavailable") from exc


def get_feedback_writer() -> FeedbackWriter:
    return _write_feedback


def get_feedback_guard() -> FeedbackGuard:
    """The same cached guard as `/ask` (`DatabaseGuard` implements `admit_feedback`); the
    import is lazy because `app.ask` imports this module at load time."""
    from app.ask import _default_guard

    return _default_guard()


@router.post(
    "/feedback",
    response_model=FeedbackOut,
    responses={
        401: {"description": "Missing or invalid `feedback_token`."},
        429: {"description": "Feedback rate limit reached for this visitor (`Retry-After`)."},
        503: {"description": "The feedback write failed (`feedback_unavailable`)."},
    },
)
def post_feedback(
    payload: FeedbackRequest,
    http_request: Request,
    writer: Annotated[FeedbackWriter, Depends(get_feedback_writer)],
    guard: Annotated[FeedbackGuard, Depends(get_feedback_guard)],
) -> FeedbackOut:
    from app.ask import client_ip

    admission = guard.admit_feedback(client_ip(http_request))
    if admission.outcome != "ok":
        raise HTTPException(
            status_code=429,
            detail="rate_limited",
            headers={"Retry-After": str(admission.retry_after_s)},
        )
    if not verify_feedback_token(payload.query_log_id, payload.feedback_token):
        # No id without its token: the sequential row id alone is useless (audit H1).
        raise HTTPException(status_code=401, detail="invalid_feedback_token")
    try:
        result = writer(payload.query_log_id, payload.feedback)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="feedback_unavailable") from exc
    if result == "not_found":
        raise HTTPException(status_code=404, detail="not_found")
    if result == "already_voted":
        raise HTTPException(status_code=409, detail="already_voted")
    return FeedbackOut(id=payload.query_log_id, feedback=payload.feedback)
