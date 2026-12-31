"""Abuse and cost guardrails for `POST /ask` (D-020): two-tier per-visitor daily limit and
monthly spend cap, with aggregate-only daily analytics.

Two tiers per UTC day: anonymous visitors get `daily_limit` questions, logged-in accounts
`account_limit` — but the account tier also answers to the per-IP visitor ceiling
(`daily_limit`), so N signups from one IP cannot multiply the quota against the global
monthly spend cap (audit H2). The visitor key is `HMAC(daily_key, canonical client IP)`
with `daily_key = HMAC(secret, day)`; an account is keyed the same way as
`HMAC(daily_key, "{brand}:user:{id}")` — day-salted per account, stable within the day,
never linkable to an IP or across days. `canonical_ip` (audit H2) collapses IPv4-mapped
IPv6 to IPv4 and any other IPv6 to its /64 prefix, so address rotation inside a /64 cannot
multiply an anonymous tier. The raw IP and any user text are never stored; counters of past
days are purged periodically by `app.retention` (AGENTS.md, rule 5).

`POST /feedback` (audit H1) is throttled separately: `admit_feedback` counts the visitor in
its OWN counter namespace (`brand="feedback"`) at `daily_limit` per day, with no spend-cap
check (a vote is free) and no analytics bump.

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
import ipaddress
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from ipaddress import IPv6Address
from typing import Literal, Protocol

from sqlalchemy import Engine, Integer, cast, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from db.models import AnalyticsDaily, QueryLog, UsageCounter

Outcome = Literal["ok", "rate_limited", "spend_cap"]
SPEND_CACHE_TTL_S = 60.0
"""In-process TTL for `month_spend` inside `DatabaseGuard.admit`: avoids a full-month JSONB
scan of `query_logs` on every request while keeping the soft monthly budget cap within 60 s."""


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
# `mistral-5-flash` is the Mistral API (EU) model used as the default answerer
# when `MISTRAL_API_KEY` is set. `deepseek-flash` shares the DeepSeek list rates with the
# Mistral-hosted EU variant. `mistral-medium-2604` keeps its historical rate so past
# `query_logs` rows still price correctly; it is no longer selectable (D-035).
MODEL_CHAT_RATES: dict[str, tuple[float, float]] = {
    "mistral-5-flash": (0.21, 0.6),
    "mistral-large-4-0": (0.7, 2.1),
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
    """Questions counted for this visitor today; a quota-refused request is NOT counted."""
    ip_used: int = 0
    """The per-IP visitor counter (audit H2); 0 when the guard refused before it."""
    ip_limit: int = 0
    """The per-IP visitor ceiling; 0 disables the IP cap in `remaining`."""

    @property
    def remaining(self) -> int:
        """Questions still allowed today: the tier's headroom capped by the per-IP
        ceiling, so an account whose shared IP bucket is exhausted reports 0."""
        headroom = max(0, self.limit - self.used)
        if self.ip_limit > 0:
            headroom = min(headroom, max(0, self.ip_limit - self.ip_used))
        return headroom


class Guard(Protocol):
    def admit(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> Admission: ...


class FeedbackGuard(Protocol):
    """`POST /feedback` admission (audit H1): a cheaper, separate throttle so a flood of
    votes can neither write poison thumbs nor eat into the question quotas."""

    def admit_feedback(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "feedback",
    ) -> Admission: ...


@dataclass(frozen=True)
class QuotaSnapshot:
    """Read-only view of one caller's daily counter (`GET /quota`): `peek` never writes it."""

    limit: int
    """The tier limit that applies (anonymous or account)."""
    used: int
    """Questions already counted for this caller today."""
    tier: Literal["anonymous", "account"]
    ip_used: int = 0
    """The per-IP visitor counter (account tier only); feeds `remaining` (audit H2)."""
    ip_limit: int = 0
    """The per-IP visitor ceiling; 0 disables the IP cap in `remaining`."""

    @property
    def remaining(self) -> int:
        """Questions still allowed today: the tier's headroom capped by the per-IP
        ceiling, matching what `admit` actually enforces for an authenticated caller."""
        headroom = max(0, self.limit - self.used)
        if self.ip_limit > 0:
            headroom = min(headroom, max(0, self.ip_limit - self.ip_used))
        return headroom


class QuotaReader(Protocol):
    def peek(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> QuotaSnapshot: ...


def daily_key(secret: bytes, day: date) -> bytes:
    """The per-day HMAC salt shared by the visitor and account counter keys."""
    return hmac.new(secret, day.isoformat().encode(), hashlib.sha256).digest()


def canonical_ip(value: str) -> str:
    """The canonical form of a client-IP candidate, or `"unknown"` when it is not an IP.

    IPv4 passes through. An IPv4-mapped IPv6 address (`::ffff:1.2.3.4`) is collapsed to
    its mapped IPv4 so v4-mapped and plain-v4 callers share one identity. Any other IPv6
    address is reduced to its /64 network address, so rotating inside the customer-side
    /64 (the standard IPv6 allocation) cannot multiply an anonymous tier (audit H2).
    Anything unparseable canonicalizes to `"unknown"` — never a free-form string reaching
    the hash keys."""
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return "unknown"
    if isinstance(ip, IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
    return str(ip)


def visitor_hash(client_ip: str, day: date, secret: bytes, brand: str = "b2c") -> str:
    """`brand` scopes the counter so B2B and B2C traffic never collide (D-030); the IP is
    canonicalized first (`canonical_ip`), so IPv6 rotation inside a /64 shares one counter
    (audit H2). Only the HMAC is stored, never the brand id, the IP or the pair."""
    message = f"{brand}:{canonical_ip(client_ip)}".encode()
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


def resolve_outcome(
    account_count: int, account_limit: int, ip_count: int, ip_limit: int
) -> Outcome:
    """The pure admission decision, extracted so it is unit-testable without a database.
    The counts are the PRE-admission counts (read before any increment), so `ok` only
    when the account counter is still below `account_limit` AND the per-IP visitor
    counter is still below `ip_limit`. The account tier answers to BOTH ceilings (audit
    H2: N signups from one IP must not multiply the quota); the anonymous tier passes its
    single visitor counter as both arguments."""
    if account_count >= account_limit or ip_count >= ip_limit:
        return "rate_limited"
    return "ok"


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
    spend_cache_ttl_s: float = SPEND_CACHE_TTL_S
    clock: Callable[[], float] = field(default=time.monotonic, repr=False)
    _spend_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _spend_cache: tuple[str, float, float] | None = field(default=None, init=False, repr=False)

    def clear_spend_cache(self) -> None:
        """Drop the cached monthly spend (for deterministic unit tests)."""
        with self._spend_lock:
            self._spend_cache = None

    def _current_month_spend(self, now: datetime) -> float:
        """Return cached monthly spend for `now`'s UTC YYYY-MM, or query in a short read
        session outside the admission write transaction on cache miss."""
        ym = now.strftime("%Y-%m")
        if self.spend_cache_ttl_s > 0:
            now_mono = self.clock()
            with self._spend_lock:
                hit = self._spend_cache
                if hit is not None and hit[0] == ym and now_mono < hit[1]:
                    return hit[2]
        with Session(self.engine) as session:
            spend = month_spend(session, now, self.prices)
        if self.spend_cache_ttl_s > 0:
            expires_at = self.clock() + self.spend_cache_ttl_s
            with self._spend_lock:
                self._spend_cache = (ym, expires_at, spend)
        return spend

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
        limit = self.account_limit if user_id is not None else self.daily_limit
        spend = self._current_month_spend(now)
        with Session(self.engine) as session, session.begin():
            if spend >= self.monthly_cap:
                # Refused before the visitor counter: count the refusal only.
                _bump_analytics(session, today, refused=1)
                return Admission("spend_cap", seconds_to_next_month(now), limit=limit, used=0)
            # The per-IP visitor counter always applies (audit H2): for the anonymous tier
            # it IS the quota; for an account it is a second ceiling, so N signups from
            # one IP cannot multiply the quota against the global monthly spend cap.
            ip_key = visitor_hash(client_ip, today, self.secret, brand)
            # Day-salted per account, like the IP keys (rule 5): stable within the
            # day, never linkable to an IP or across days.
            account_key = (
                account_hash(user_id, today, self.secret, brand) if user_id is not None else None
            )
            # Read both counters BEFORE deciding: a request refused by a quota limit must
            # not consume quota, and an IP-ceiling refusal must not touch the account
            # counter either.
            ip_count = _read_counter(session, today, ip_key)
            count = (
                _read_counter(session, today, account_key) if account_key is not None else ip_count
            )
            outcome = resolve_outcome(count, limit, ip_count, self.daily_limit)
            if outcome == "ok":
                # Capped upserts stay race-free: if a concurrent request filled the last
                # slot, this request's own increment is a no-op and it is refused instead.
                ip_count, ip_admitted = _upsert_counter(session, today, ip_key, self.daily_limit)
                if account_key is not None:
                    count, account_admitted = _upsert_counter(session, today, account_key, limit)
                    if not (ip_admitted and account_admitted):
                        outcome = "rate_limited"
                else:
                    count = ip_count
                    if not ip_admitted:
                        outcome = "rate_limited"
            _bump_analytics(
                session,
                today,
                visitors=1 if outcome == "ok" and count == 1 else 0,
                questions=1 if outcome == "ok" else 0,
                refused=1 if outcome == "rate_limited" else 0,
            )
        retry = seconds_to_next_day(now) if outcome == "rate_limited" else 0
        return Admission(
            outcome, retry, limit=limit, used=count, ip_used=ip_count, ip_limit=self.daily_limit
        )

    def admit_feedback(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "feedback",
    ) -> Admission:
        """Feedback throttle (audit H1): the visitor counter in a SEPARATE namespace
        (`brand="feedback"`, so votes never eat into the question quotas), limited at
        `daily_limit` per day. No spend-cap check (a vote is free) and no analytics bump
        (a vote is not a question). A refused vote does not consume quota: the counter is
        read first and only incremented on admission."""
        now = now or datetime.now(UTC)
        today = now.date()
        with Session(self.engine) as session, session.begin():
            key = visitor_hash(client_ip, today, self.secret, brand)
            current = _read_counter(session, today, key)
            if current >= self.daily_limit:
                count, outcome = current, "rate_limited"
            else:
                count, _ = _upsert_counter(session, today, key, self.daily_limit)
                outcome = "ok"
        if outcome == "rate_limited":
            return Admission(
                "rate_limited", seconds_to_next_day(now), limit=self.daily_limit, used=count
            )
        return Admission("ok", 0, limit=self.daily_limit, used=count)

    def peek(
        self,
        client_ip: str,
        now: datetime | None = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> QuotaSnapshot:
        """Read-only daily counter for `GET /quota`: resolves the tier exactly like `admit`
        (same day-salted hash, same proxy-trusted client IP input) but never writes — no
        counter upsert, no analytics bump, no retention purge (rule 5: a read mutates
        nothing). For the account tier the per-IP visitor counter is read too, so
        `remaining` reflects BOTH ceilings the admission answers to (audit H2)."""
        now = now or datetime.now(UTC)
        today = now.date()
        ip_used, ip_limit = 0, 0
        if user_id is None:
            key = visitor_hash(client_ip, today, self.secret, brand)
            limit = self.daily_limit
            tier: Literal["anonymous", "account"] = "anonymous"
        else:
            key = account_hash(user_id, today, self.secret, brand)
            limit = self.account_limit
            tier = "account"
            ip_limit = self.daily_limit
        with Session(self.engine) as session:
            used = _read_counter(session, today, key)
            if user_id is not None:
                ip_used = _read_counter(
                    session, today, visitor_hash(client_ip, today, self.secret, brand)
                )
        return QuotaSnapshot(limit=limit, used=used, tier=tier, ip_used=ip_used, ip_limit=ip_limit)


def _read_counter(session: Session, day: date, visitor: str) -> int:
    """The current count for one visitor key, without writing anything."""
    value = session.execute(
        select(UsageCounter.questions).where(
            UsageCounter.day == day, UsageCounter.visitor == visitor
        )
    ).scalar_one_or_none()
    return int(value or 0)


def _upsert_counter(session: Session, day: date, visitor: str, limit: int) -> tuple[int, bool]:
    """Increment (or create) one visitor counter only while it stays below `limit`, and
    return the resulting count plus whether THIS call performed the increment. The
    conditional upsert keeps the counter race-free under concurrent requests: once the
    counter has reached `limit`, further attempts are no-ops that report the current
    count, so a refused request never consumes quota."""
    new = session.execute(
        insert(UsageCounter)
        .values(day=day, visitor=visitor, questions=1)
        .on_conflict_do_update(
            index_elements=[UsageCounter.day, UsageCounter.visitor],
            set_={"questions": UsageCounter.questions + 1},
            where=UsageCounter.questions < limit,
        )
        .returning(UsageCounter.questions)
    ).scalar_one_or_none()
    if new is not None:
        return int(new), True
    return _read_counter(session, day, visitor), False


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
