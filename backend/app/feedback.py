"""`POST /feedback`: record a thumbs up/down against one `query_logs` row (D-044).

The `/ask` response carries the row's `query_log_id`; the frontend sends it back with the
vote. First vote wins (`feedback` stays once set), so a row can never be flipped — 409
`already_voted` on a repeat, 404 `not_found` on an unknown (or already purged — rows live
30 days, `app/retention`) id. Works for anonymous and account requests alike: the vote is
attached to the log row, not to an identity, and no user id is stored.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

router = APIRouter()

FeedbackValue = Literal["up", "down"]
WriteResult = Literal["stored", "already_voted", "not_found"]
FeedbackWriter = Callable[[int, FeedbackValue], WriteResult]


class FeedbackRequest(BaseModel):
    query_log_id: int = Field(gt=0, description="The `query_log_id` returned by `POST /ask`.")
    feedback: FeedbackValue


class FeedbackOut(BaseModel):
    id: int
    feedback: FeedbackValue


def _write_feedback(query_log_id: int, feedback: FeedbackValue) -> WriteResult:
    from app.ask import api_engine
    from db.models import QueryLog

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


def get_feedback_writer() -> FeedbackWriter:
    return _write_feedback


@router.post("/feedback", response_model=FeedbackOut)
def post_feedback(
    payload: FeedbackRequest,
    writer: Annotated[FeedbackWriter, Depends(get_feedback_writer)],
) -> FeedbackOut:
    result = writer(payload.query_log_id, payload.feedback)
    if result == "not_found":
        raise HTTPException(status_code=404, detail="not_found")
    if result == "already_voted":
        raise HTTPException(status_code=409, detail="already_voted")
    return FeedbackOut(id=payload.query_log_id, feedback=payload.feedback)
