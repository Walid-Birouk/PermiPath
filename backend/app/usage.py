"""`GET /usage`: aggregate token usage, estimated spend and daily analytics counters.

Privacy (AGENTS.md, rule 5): returns only aggregate counts, token totals, average latency and
cost estimates. The daily counters come from `analytics_daily` (distinct visitors, questions,
refusals per day) — never individual requests, visitor hashes or question text.
"""

import threading
import time
import weakref
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Engine, Integer, cast, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.limits import Prices, month_start, rates_for_model
from app.models import default_model_id
from app.runtime import api_engine
from db.models import AnalyticsDaily, QueryLog
from rag.answer import PROMPT_VERSION
from rag.embeddings import EMBEDDING_MODEL

router = APIRouter()


class PricingOut(BaseModel):
    chat_input_per_m: float
    chat_output_per_m: float
    embed_input_per_m: float


class CostBreakdownOut(BaseModel):
    input_usd: float
    output_usd: float
    embed_usd: float


class PeriodUsageOut(BaseModel):
    period: str
    queries: int
    prompt_tokens: int
    completion_tokens: int
    embedding_tokens: int
    avg_latency_ms: int | None
    cost_usd: float
    cost_breakdown: CostBreakdownOut
    avg_cost_per_query_usd: float | None


class DailyUsageOut(BaseModel):
    """Aggregate-only counters for one UTC day (no visitor hash ever leaves the guard)."""

    day: date
    visitors: int
    questions: int
    refused: int


class UsageResponse(BaseModel):
    model: str
    embed_model: str
    prompt_version: str
    pricing: PricingOut
    monthly_cap_eur: float
    daily_question_limit: int
    account_daily_question_limit: int
    cap_used_pct: float
    estimated_queries_remaining: int | None
    month: PeriodUsageOut
    all_time: PeriodUsageOut
    today: DailyUsageOut | None
    last_30_days: list[DailyUsageOut]


UsageProvider = Callable[[], UsageResponse]


def _aggregate(
    session: Session,
    prices: Prices,
    period: str,
    since: datetime | None = None,
) -> PeriodUsageOut:
    embedding = cast(QueryLog.eval_flags["embedding_tokens"].astext, Integer)
    model_col = QueryLog.eval_flags["model"].astext
    stmt = select(
        model_col,
        func.count(QueryLog.id),
        func.coalesce(func.sum(QueryLog.prompt_tokens), 0),
        func.coalesce(func.sum(QueryLog.completion_tokens), 0),
        func.coalesce(func.sum(embedding), 0),
        func.coalesce(func.sum(QueryLog.latency_ms), 0),
        func.count(QueryLog.latency_ms),
    ).group_by(model_col)
    if since is not None:
        stmt = stmt.where(QueryLog.created_at >= since)
    rows = session.execute(stmt).all()

    queries = 0
    prompt_tok = 0
    comp_tok = 0
    embed_tok = 0
    latency_sum = 0.0
    latency_count = 0
    input_usd = 0.0
    output_usd = 0.0
    embed_usd = 0.0

    for model_name, q_count, p_tok, c_tok, e_tok, lat_sum, lat_cnt in rows:
        q = int(q_count or 0)
        p = int(p_tok or 0)
        c = int(c_tok or 0)
        e = int(e_tok or 0)
        queries += q
        prompt_tok += p
        comp_tok += c
        embed_tok += e
        latency_sum += float(lat_sum or 0)
        latency_count += int(lat_cnt or 0)
        in_rate, out_rate = rates_for_model(model_name, prices)
        input_usd += p * in_rate / 1_000_000
        output_usd += c * out_rate / 1_000_000
        embed_usd += e * prices.embed_input_per_m / 1_000_000

    avg_ms = round(latency_sum / latency_count) if latency_count > 0 else None
    total_usd = input_usd + output_usd + embed_usd
    avg_cost = (total_usd / queries) if queries > 0 else None

    return PeriodUsageOut(
        period=period,
        queries=queries,
        prompt_tokens=prompt_tok,
        completion_tokens=comp_tok,
        embedding_tokens=embed_tok,
        avg_latency_ms=avg_ms,
        cost_usd=round(total_usd, 6),
        cost_breakdown=CostBreakdownOut(
            input_usd=round(input_usd, 6),
            output_usd=round(output_usd, 6),
            embed_usd=round(embed_usd, 6),
        ),
        avg_cost_per_query_usd=round(avg_cost, 6) if avg_cost is not None else None,
    )


def compute_usage(engine: Engine, now: datetime | None = None) -> UsageResponse:
    settings = get_settings()
    prices = Prices(
        settings.price_chat_input_per_m,
        settings.price_chat_output_per_m,
        settings.price_embed_input_per_m,
    )
    now = now or datetime.now(UTC)
    start = month_start(now)
    since = (now - timedelta(days=29)).date()
    with Session(engine) as session:
        month = _aggregate(session, prices, now.strftime("%Y-%m"), since=start)
        all_time = _aggregate(session, prices, "all_time", since=None)
        stmt = (
            select(AnalyticsDaily).where(AnalyticsDaily.day >= since).order_by(AnalyticsDaily.day)
        )
        rows = session.execute(stmt).scalars().all()
    days = [
        DailyUsageOut(day=r.day, visitors=r.visitors, questions=r.questions, refused=r.refused)
        for r in rows
    ]
    today = next((d for d in days if d.day == now.date()), None)

    cap = settings.monthly_spend_cap_eur
    cap_used_pct = min(100.0, round((month.cost_usd / cap) * 100, 2)) if cap > 0 else 0.0
    unit_cost = month.avg_cost_per_query_usd or all_time.avg_cost_per_query_usd
    remaining_budget = max(0.0, cap - month.cost_usd)
    est_remaining = int(remaining_budget / unit_cost) if unit_cost and unit_cost > 0 else None

    return UsageResponse(
        model=default_model_id(),
        embed_model=EMBEDDING_MODEL,
        prompt_version=PROMPT_VERSION,
        pricing=PricingOut(
            chat_input_per_m=prices.chat_input_per_m,
            chat_output_per_m=prices.chat_output_per_m,
            embed_input_per_m=prices.embed_input_per_m,
        ),
        monthly_cap_eur=cap,
        daily_question_limit=settings.daily_question_limit,
        account_daily_question_limit=settings.account_daily_question_limit,
        cap_used_pct=cap_used_pct,
        estimated_queries_remaining=est_remaining,
        month=month,
        all_time=all_time,
        today=today,
        last_30_days=days,
    )


USAGE_CACHE_TTL_S = 60.0
"""In-process TTL for `GET /usage` so repeated hits on the public metrics page do not
re-scan `query_logs` with per-row JSONB extraction on every request."""

_usage_lock = threading.Lock()
_usage_cache: tuple[weakref.ReferenceType[Engine], float, UsageResponse] | None = None


def clear_usage_cache() -> None:
    """Drop the cached `GET /usage` response (for deterministic unit tests)."""
    global _usage_cache
    with _usage_lock:
        _usage_cache = None


def cached_usage(
    engine: Engine,
    *,
    ttl_s: float = USAGE_CACHE_TTL_S,
    clock: Callable[[], float] = time.monotonic,
) -> UsageResponse:
    """Return a cached `UsageResponse` for `engine` while within `ttl_s`, keyed via a
    `weakref.ref(engine)` identity check so GC'd test engines can never collide."""
    global _usage_cache
    if ttl_s > 0:
        now_mono = clock()
        with _usage_lock:
            hit = _usage_cache
            if hit is not None and hit[0]() is engine and now_mono < hit[1]:
                return hit[2]
    result = compute_usage(engine)
    if ttl_s > 0:
        expires_at = clock() + ttl_s
        engine_ref = weakref.ref(engine)
        with _usage_lock:
            _usage_cache = (engine_ref, expires_at, result)
    return result


def get_usage_provider() -> UsageProvider:
    return lambda: cached_usage(api_engine())


@router.get("/usage", response_model=UsageResponse)
def usage(provider: Annotated[UsageProvider, Depends(get_usage_provider)]) -> UsageResponse:
    return provider()
