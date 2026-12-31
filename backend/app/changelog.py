"""`GET /changelog`: read-only feed of detected changes in official sources (D-003).

The `changelog` table records what the ingestion pipeline detected in official sources
(added / modified / removed chunks) and whether a human reviewed it; it never holds user
data. The endpoint returns only that source metadata (`id`, `source_type`, `source_id`,
`chunk_id`, `change_type`, `summary`, `status`, `detected_at`, `reviewed_at`) with a
bounded `limit` and optional `status` / `source_type` filters — no user text can appear
(AGENTS.md, rule 5), and the endpoint is strictly read-only (rule 10).
"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import Engine, Select, select
from sqlalchemy.orm import Session

from app.runtime import api_engine
from db.models import ChangelogEntry

router = APIRouter()

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class ChangelogEntryOut(BaseModel):
    id: int
    source_type: str
    source_id: str
    chunk_id: str | None = None
    change_type: str
    summary: str | None = None
    status: str
    detected_at: datetime
    reviewed_at: datetime | None = None


class ChangelogResponse(BaseModel):
    entries: list[ChangelogEntryOut] = Field(
        description="Detected source changes, most recent first."
    )
    count: int = Field(description="Number of returned entries (`<= limit`).")


ChangelogProvider = Callable[[int, str | None, str | None], list[ChangelogEntryOut]]


def query_changelog(
    engine: Engine, limit: int, status: str | None, source_type: str | None
) -> list[ChangelogEntryOut]:
    """Most recent reviewed-or-pending source changes, newest first, capped at `limit`."""
    stmt: Select[ChangelogEntry] = select(ChangelogEntry).order_by(
        ChangelogEntry.detected_at.desc(), ChangelogEntry.id.desc()
    )
    if status is not None:
        stmt = stmt.where(ChangelogEntry.status == status)
    if source_type is not None:
        stmt = stmt.where(ChangelogEntry.source_type == source_type)
    with Session(engine) as session:
        rows = session.execute(stmt.limit(min(limit, MAX_LIMIT))).scalars().all()
    return [
        ChangelogEntryOut(
            id=row.id,
            source_type=row.source_type,
            source_id=row.source_id,
            chunk_id=row.chunk_id,
            change_type=row.change_type,
            summary=row.summary,
            status=row.status,
            detected_at=row.detected_at,
            reviewed_at=row.reviewed_at,
        )
        for row in rows
    ]


def get_changelog_provider() -> ChangelogProvider:
    return lambda limit, status, source_type: query_changelog(
        api_engine(), limit, status, source_type
    )


@router.get("/changelog", response_model=ChangelogResponse)
def changelog(
    provider: Annotated[ChangelogProvider, Depends(get_changelog_provider)],
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    status: Annotated[str | None, Query(description="Filter by review status.")] = None,
    source_type: Annotated[str | None, Query(description="Filter by source type.")] = None,
) -> ChangelogResponse:
    entries = provider(limit, status, source_type)
    return ChangelogResponse(entries=entries, count=len(entries))
