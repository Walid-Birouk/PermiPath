"""Abuse and cost guardrails for `POST /ask` (D-020): two-tier per-visitor daily limit and
monthly spend cap, with aggregate-only daily analytics.

Two tiers per UTC day: anonymous visitors get `daily_limit` questions, logged-in accounts
`account_limit`. The visitor key is `HMAC(daily_key, client IP)` with
`daily_key = HMAC(secret, day)`; an account is keyed the same way as
`HMAC(daily_key, "{brand}:user:{id}")` — day-salted per account, stable within the day,
never linkable to an IP or across days. The raw IP and any user text are never stored;
counters of past days are deleted on every write (AGENTS.md, rule 5).

Spend: tokens of the current month in `query_logs` (prompt, completion and query-embedding
tokens) times the configured list prices. Prices are in USD and counted 1:1 as EUR, which
overestimates spend while 1 USD is worth less than 1 EUR. Requests refused by a guardrail call
no model and cost nothing.

Analytics: every admission also upserts `analytics_daily` for today — `visitors` on the
visitor's first question of the day, `questions` on `ok`, `refused` on `rate_limited` and
`spend_cap`. Aggregates only; no visitor hash, IP or account id lands in that table (rule 5).
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol

from sqlalchemy import Engine, Integer, cast, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from db.models import AnalyticsDaily, QueryLog, UsageCounter

Outcome = Literal["ok", "rate_limited", "spend_cap"]


@dataclass(frozen=True)
class Prices:
    chat_input_per_m: float
    chat_output_per_m: float
    embed_input_per_m: float

    def cost(self, prompt: int, completion: int, embedding: int) -> float:
        return (
            prompt * self.chat_input_per_m
            + completion * self.chat_output_per_m
            + embedding * self.embed_input_per_m
        ) / 1_000_000


# Verified API list rates (USD per 1M tokens) for selectable and retired models.
# `deepseek-flash` is the direct DeepSeek API (CN) model used as the default answerer
# when `DEEPSEEK_API_KEY` is set; it shares the DeepSeek list rates with the Mistral-hosted
# EU variant. `mistral-medium-2604` keeps its historical rate so past `query_logs` rows
# still price correctly; it is no longer selectable (D-035).
MODEL_CHAT_RATES: dict[str, tuple[float, float]] = {
    "zai-glm-5-3": (1.4, 4.4),
    "deepseek-v4-1-flash-1017": (0.3, 1.2),
    "deepseek-flash": (0.3, 1.2),
    "mistral-medium-2604": (1.5, 7.5),
}


def rates_for_model(model: str | None, default: Prices) -> tuple[float, float]:
    """Return `(input_per_m, output_per_m)` for `model`, falling back to `default`."""
    if model and model in MODEL_CHAT_RATES:
        return MODEL_CHAT_RATES[model]
    return default.chat_input_per_m, default.chat_output_per_m


@dataclass(frozen=True)
class Admission:
    outcome: Outcome
    retry_after_s: int = 0
    limit: int = 0
    """The tier limit that applied (anonymous or account)."""
    used: int = 0
    """Questions already counted for this visitor today (0 when the guard refused early)."""


class Guard(Protocol):
    def admit(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> Admission: ...


def daily_key(secret: bytes, day: date) -> bytes:
    """The per-day HMAC salt shared by the visitor and account counter keys."""
    return hmac.new(secret, day.isoformat().encode(), hashlib.sha256).digest()


def visitor_hash(client_ip: str, day: date, secret: bytes, brand: str = "b2c") -> str:
    """`brand` scopes the counter so B2B and B2C traffic never collide (D-030); only the
    HMAC is stored, never the brand id, the IP or the pair."""
    message = f"{brand}:{client_ip}".encode()
    return hmac.new(daily_key(secret, day), message, hashlib.sha256).hexdigest()


def account_hash(user_id: str, day: date, secret: bytes, brand: str = "b2c") -> str:
    """The logged-in account's counter key: day-salted exactly like `visitor_hash` (same
    `daily_key`), so it is stable within the day and never linkable to an IP or across
    days (rule 5) — an account id can never be correlated with a visitor hash. `user_id` is
    the Supabase Auth `sub` (a UUID), verified from the Bearer JWT (D-044)."""
    return hmac.new(
        daily_key(secret, day), f"{brand}:user:{user_id}".encode(), hashlib.sha256
    ).hexdigest()


def month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def seconds_to_next_day(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((tomorrow - now).total_seconds())


def seconds_to_next_month(now: datetime) -> int:
    start = month_start(now)
    following = (start + timedelta(days=32)).replace(day=1)
    return int((following - now).total_seconds())


def month_spend(session: Session, now: datetime, prices: Prices) -> float:
    embedding = cast(QueryLog.eval_flags["embedding_tokens"].astext, Integer)
    model_col = QueryLog.eval_flags["model"].astext
    rows = session.execute(
        select(
            model_col,
            func.coalesce(func.sum(QueryLog.prompt_tokens), 0),
            func.coalesce(func.sum(QueryLog.completion_tokens), 0),
            func.coalesce(func.sum(embedding), 0),
        )
        .where(QueryLog.created_at >= month_start(now))
        .group_by(model_col)
    ).all()
    total = 0.0
    for model_name, prompt, completion, embed in rows:
        in_rate, out_rate = rates_for_model(model_name, prices)
        total += (
            int(prompt or 0) * in_rate
            + int(completion or 0) * out_rate
            + int(embed or 0) * prices.embed_input_per_m
        ) / 1_000_000
    return total


@dataclass
class DatabaseGuard:
    engine: Engine
    daily_limit: int
    monthly_cap: float
    prices: Prices
    secret: bytes
    account_limit: int

    def admit(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> Admission:
        now = now or datetime.now(UTC)
        today = now.date()
        with Session(self.engine) as session, session.begin():
            if user_id is None:
                visitor = visitor_hash(client_ip, today, self.secret, brand)
                limit = self.daily_limit
            else:
                # Day-salted per account, like the IP keys (rule 5): stable within the
                # day, never linkable to an IP or across days.
                visitor = account_hash(user_id, today, self.secret, brand)
                limit = self.account_limit
            if month_spend(session, now, self.prices) >= self.monthly_cap:
                # Refused before the visitor counter: count the refusal only.
                _bump_analytics(session, today, refused=1)
                return Admission("spend_cap", seconds_to_next_month(now), limit=limit, used=0)
            session.execute(delete(UsageCounter).where(UsageCounter.day < today))
            count = session.execute(
                insert(UsageCounter)
                .values(day=today, visitor=visitor, questions=1)
                .on_conflict_do_update(
                    index_elements=[UsageCounter.day, UsageCounter.visitor],
                    set_={"questions": UsageCounter.questions + 1},
                )
                .returning(UsageCounter.questions)
            ).scalar_one()
            outcome: Outcome = "ok" if count <= limit else "rate_limited"
            _bump_analytics(
                session,
                today,
                visitors=1 if count == 1 else 0,
                questions=1 if outcome == "ok" else 0,
                refused=1 if outcome == "rate_limited" else 0,
            )
        retry = seconds_to_next_day(now) if outcome == "rate_limited" else 0
        return Admission(outcome, retry, limit=limit, used=count)


def _bump_analytics(
    session: Session, day: date, visitors: int = 0, questions: int = 0, refused: int = 0
) -> None:
    """Upsert today's aggregate-only `analytics_daily` row (never any visitor identity)."""
    session.execute(
        insert(AnalyticsDaily)
        .values(day=day, visitors=visitors, questions=questions, refused=refused)
        .on_conflict_do_update(
            index_elements=[AnalyticsDaily.day],
            set_={
                "visitors": AnalyticsDaily.visitors + visitors,
                "questions": AnalyticsDaily.questions + questions,
                "refused": AnalyticsDaily.refused + refused,
            },
        )
    )
