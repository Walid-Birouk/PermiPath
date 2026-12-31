"""Two-tier daily limit, spend cap and daily analytics. Token counts and prices are fictive."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.limits import (
    DatabaseGuard,
    Prices,
    QuotaSnapshot,
    account_hash,
    canonical_ip,
    month_spend,
    rates_for_model,
    resolve_outcome,
    seconds_to_next_day,
    seconds_to_next_month,
    visitor_hash,
)
from db.models import AnalyticsDaily, QueryLog, UsageCounter

PRICES = Prices(chat_input_per_m=2.0, chat_output_per_m=4.0, embed_input_per_m=1.0)
NOW = datetime(2026, 11, 27, 23, 0, tzinfo=UTC)
TODAY = date(2026, 11, 27)


# -------------------------------------------------------------------------------------------
# canonical_ip (audit H2): validation + /64 aggregation before hashing
# -------------------------------------------------------------------------------------------


def test_canonical_ip_passes_ipv4_through() -> None:
    assert canonical_ip("1.2.3.4") == "1.2.3.4"
    assert canonical_ip("  203.0.113.7 ") == "203.0.113.7"  # stripped


def test_canonical_ip_collapses_ipv4_mapped_ipv6() -> None:
    assert canonical_ip("::ffff:1.2.3.4") == "1.2.3.4"


def test_canonical_ip_aggregates_ipv6_to_its_64_prefix() -> None:
    assert canonical_ip("2001:db8:aa:bb::1") == canonical_ip("2001:db8:aa:bb::ffff:7")
    assert canonical_ip("2001:db8:aa:bb::1") != canonical_ip("2001:db8:aa:bc::1")


def test_canonical_ip_maps_garbage_to_unknown() -> None:
    assert canonical_ip("not-an-ip") == "unknown"
    assert canonical_ip("") == "unknown"
    assert canonical_ip("1.2.3.4.5") == "unknown"
    assert canonical_ip("203.0.113.7, 9.9.9.9") == "unknown"  # a whole XFF list is not an IP


def test_visitor_hash_aggregates_ipv6_inside_a_64_prefix() -> None:
    """Rotation inside a /64 shares one anonymous counter (audit H2); a different /64 is
    a different visitor. Only the HMAC is stored, never the address."""
    day, secret = date(2026, 11, 27), b"s"
    same_prefix = visitor_hash("2001:db8:aa:bb::1", day, secret)
    assert same_prefix == visitor_hash("2001:db8:aa:bb::2", day, secret)
    assert same_prefix != visitor_hash("2001:db8:aa:bc::1", day, secret)
    # IPv4-mapped IPv6 and the plain IPv4 are one identity.
    assert visitor_hash("::ffff:203.0.113.7", day, secret) == visitor_hash(
        "203.0.113.7", day, secret
    )


def test_resolve_outcome_applies_the_account_and_ip_ceilings() -> None:
    """Pure decision (audit H2): the account tier answers to BOTH the account counter and
    the per-IP visitor ceiling; ok only when both are within their limits."""
    assert resolve_outcome(1, 100, 5, 10) == "ok"
    assert resolve_outcome(1, 100, 11, 10) == "rate_limited"  # IP over, account fine
    assert resolve_outcome(101, 100, 1, 10) == "rate_limited"  # account over
    assert resolve_outcome(101, 100, 11, 10) == "rate_limited"  # both over
    # Counts are pre-admission: exactly at the limit is already refused.
    assert resolve_outcome(99, 100, 9, 10) == "ok"
    assert resolve_outcome(100, 100, 10, 10) == "rate_limited"


def test_visitor_hash_is_stable_within_a_day_and_unlinkable_across_days() -> None:
    a = visitor_hash("203.0.113.7", date(2026, 11, 27), b"s")
    assert a == visitor_hash("203.0.113.7", date(2026, 11, 27), b"s")
    assert a != visitor_hash("203.0.113.7", date(2026, 11, 28), b"s")
    assert a != visitor_hash("203.0.113.8", date(2026, 11, 27), b"s")
    assert a != visitor_hash("203.0.113.7", date(2026, 11, 27), b"other secret")
    assert "203.0.113.7" not in a


def test_account_key_is_day_salted_and_never_ip_derived() -> None:
    """Privacy consistency (rule 5): the account counter key is day-salted like the IP
    keys — stable within a day, different across days, and never equal to the
    IP-derived hash of any plausible client IP."""
    secret = b"test-secret"
    day, next_day = date(2026, 11, 27), date(2026, 11, 28)
    key = account_hash("7", day, secret)
    assert key == account_hash("7", day, secret)
    assert key != account_hash("7", next_day, secret)  # day-salted, like the IP keys
    assert key != account_hash("8", day, secret)
    assert key != account_hash("7", day, secret, brand="acme")
    ip_derived = {visitor_hash(ip, day, secret) for ip in ("198.51.100.1", "7.7.7.7", "user", "7")}
    assert key not in ip_derived
    assert "user" not in key and "198.51" not in key


def test_prices_and_retry_delays() -> None:
    assert PRICES.cost(1_000_000, 500_000, 2_000_000) == pytest.approx(2.0 + 2.0 + 2.0)
    assert seconds_to_next_day(NOW) == 3600
    assert seconds_to_next_month(datetime(2026, 12, 31, 23, 0, tzinfo=UTC)) == 3600


def test_rates_for_model_covers_selectable_and_retired_models() -> None:
    """`mistral-5-flash` (Mistral API, EU) is the default when `MISTRAL_API_KEY` is set,
    `deepseek-flash` (direct DeepSeek API, CN) and the other Mistral EU ids stay selectable,
    and the retired `mistral-medium-2604` keeps its historical rate so past logs still price
    right."""
    assert rates_for_model("mistral-5-flash", PRICES) == (0.21, 0.6)
    assert rates_for_model("mistral-large-4-0", PRICES) == (0.7, 2.1)
    assert rates_for_model("zai-glm-5-3", PRICES) == (1.4, 4.4)
    assert rates_for_model("deepseek-v4-1-flash-1017", PRICES) == (0.3, 1.2)
    assert rates_for_model("deepseek-flash", PRICES) == (0.3, 1.2)
    assert rates_for_model("mistral-medium-2604", PRICES) == (1.5, 7.5)
    assert rates_for_model("unknown-model", PRICES) == (2.0, 4.0)
    assert rates_for_model(None, PRICES) == (2.0, 4.0)


pytestmark_db = pytest.mark.db


def _guard(
    engine: Engine, limit: int = 2, cap: float = 1.0, account_limit: int = 2
) -> DatabaseGuard:
    return DatabaseGuard(engine, limit, cap, PRICES, b"test-secret", account_limit=account_limit)


@pytestmark_db
def test_daily_limit_counts_per_visitor_and_ignores_past_days(migrated_engine: Engine) -> None:
    """Past-day `usage_counters` rows do not affect today's quota; stale-row cleanup lives in
    `app.retention.purge_stale_usage_counters` rather than the hot admission path."""
    guard = _guard(migrated_engine)
    with Session(migrated_engine) as session, session.begin():
        session.add(UsageCounter(day=date(2026, 11, 26), visitor="old", questions=9))
    outcomes = [guard.admit("198.51.100.1", NOW).outcome for _ in range(3)]
    assert outcomes == ["ok", "ok", "rate_limited"]
    assert guard.admit("198.51.100.2", NOW).outcome == "ok"
    with Session(migrated_engine) as session:
        today_rows = (
            session.execute(select(UsageCounter).where(UsageCounter.day == date(2026, 11, 27)))
            .scalars()
            .all()
        )
        assert len(today_rows) == 2
        assert all("198.51.100" not in r.visitor for r in today_rows)


@pytestmark_db
def test_peek_is_read_only_and_resolves_the_tier(migrated_engine: Engine) -> None:
    """`GET /quota` (peek) reports the counters without incrementing them and without
    touching analytics or retention: repeated peeks return the same snapshot."""
    guard = _guard(migrated_engine, limit=10, account_limit=100)
    assert guard.peek("198.51.100.1", NOW) == QuotaSnapshot(limit=10, used=0, tier="anonymous")
    guard.admit("198.51.100.1", NOW)
    guard.admit("198.51.100.1", NOW)
    first = guard.peek("198.51.100.1", NOW)
    assert first == QuotaSnapshot(limit=10, used=2, tier="anonymous")
    assert guard.peek("198.51.100.1", NOW) == first  # a read changes nothing
    # The account-tier peek also reads the per-IP counter (audit H2): with 2 anonymous
    # questions already counted from this IP, remaining is capped by the IP ceiling.
    account_peek = guard.peek("198.51.100.1", NOW, user_id="user-7")
    assert account_peek == QuotaSnapshot(limit=100, used=0, tier="account", ip_used=2, ip_limit=10)
    assert account_peek.remaining == 8  # min(100 - 0, 10 - 2), not 100
    guard.admit("198.51.100.1", NOW, user_id="user-7")
    assert guard.peek("198.51.100.1", NOW, user_id="user-7").used == 1
    with Session(migrated_engine) as session:
        # Only the three admissions bumped analytics; the peeks added nothing.
        row = session.execute(
            select(AnalyticsDaily).where(AnalyticsDaily.day == TODAY)
        ).scalar_one()
        assert row.visitors == 2 and row.questions == 3 and row.refused == 0


@pytestmark_db
def test_spend_cap_uses_this_months_tokens_only(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session, session.begin():
        session.add_all(
            [
                QueryLog(
                    created_at=datetime(2026, 11, 2, tzinfo=UTC),
                    prompt_tokens=300_000,
                    completion_tokens=0,
                    eval_flags={"embedding_tokens": 0},
                ),
                QueryLog(
                    created_at=datetime(2026, 10, 30, tzinfo=UTC),
                    prompt_tokens=9_000_000,
                    completion_tokens=0,
                    eval_flags={},
                ),
            ]
        )
    with Session(migrated_engine) as session:
        assert month_spend(session, NOW, PRICES) == pytest.approx(0.6)
    assert _guard(migrated_engine, cap=1.0).admit("192.0.2.1", NOW).outcome == "ok"
    refused = _guard(migrated_engine, cap=0.5).admit("192.0.2.1", NOW)
    assert refused.outcome == "spend_cap" and refused.retry_after_s > 0


@pytestmark_db
def test_daily_limit_is_scoped_per_brand(migrated_engine: Engine) -> None:
    """B2B and B2C traffic never collide (D-030): the same IP exhausts its B2C counter while
    the B2B brand's counter starts at zero, and no brand id or IP is stored raw."""
    guard = _guard(migrated_engine)
    b2c = [guard.admit("198.51.100.9", NOW).outcome for _ in range(3)]
    assert b2c == ["ok", "ok", "rate_limited"]
    assert guard.admit("198.51.100.9", NOW, brand="acme").outcome == "ok"
    # The brand key only exists as an HMAC input: counters hold no "acme" or IP string.
    with Session(migrated_engine) as session:
        visitors = {r.visitor for r in session.execute(select(UsageCounter)).scalars()}
        assert len(visitors) == 2
        assert all("acme" not in v and "198.51.100" not in v for v in visitors)


def _analytics(session: Session, day: date = TODAY) -> AnalyticsDaily | None:
    stmt = select(AnalyticsDaily).where(AnalyticsDaily.day == day)
    return session.execute(stmt).scalar_one_or_none()


@pytestmark_db
def test_logged_in_accounts_get_the_account_limit(migrated_engine: Engine) -> None:
    """Two tiers (D-020): an account is limited at `account_limit`, not the anonymous
    `daily_limit`; its counter key is the day-salted per-account HMAC, never an
    IP-derived hash. The anonymous and account admissions use different IPs so the shared
    per-IP ceiling (audit H2) does not interfere — it has its own test below."""
    guard = _guard(migrated_engine, limit=4, account_limit=3)
    anonymous = [guard.admit("198.51.100.1", NOW) for _ in range(5)]
    assert [a.outcome for a in anonymous] == ["ok", "ok", "ok", "ok", "rate_limited"]
    account = [guard.admit("198.51.100.2", NOW, user_id="7") for _ in range(4)]
    assert [a.outcome for a in account] == ["ok", "ok", "ok", "rate_limited"]
    # Admission carries the tier quota back to the response/headers; the refused request
    # is not counted, so `used` stays at the limit.
    assert account[3].limit == 3 and account[3].used == 3
    assert anonymous[4].limit == 4 and anonymous[4].used == 4
    with Session(migrated_engine) as session:
        rows = session.execute(select(UsageCounter)).scalars().all()
        ip_keys = {
            visitor_hash(ip, TODAY, b"test-secret") for ip in ("198.51.100.1", "198.51.100.2")
        }
        account_keys = [r for r in rows if r.visitor not in ip_keys]
        assert len(account_keys) == 1 and account_keys[0].questions == 3
        # The stored key is exactly the day-salted account HMAC, never an IP-derived hash.
        assert account_keys[0].visitor == account_hash("7", TODAY, b"test-secret")
        assert all("198.51.100" not in r.visitor and "user" not in r.visitor for r in account_keys)


@pytestmark_db
def test_analytics_daily_counts_visitors_questions_and_refusals(migrated_engine: Engine) -> None:
    """Aggregate-only analytics (rule 5): one row per day, one `visitors` per distinct
    visitor on their first question, `questions` on ok, `refused` on over-limit."""
    guard = _guard(migrated_engine, limit=1)
    assert guard.admit("198.51.100.1", NOW).outcome == "ok"
    assert guard.admit("198.51.100.1", NOW).outcome == "rate_limited"
    assert guard.admit("198.51.100.2", NOW).outcome == "ok"
    # A fresh IP for the account-tier call: the per-IP ceiling (audit H2) does not apply,
    # so this is a 3rd distinct visitor reaching its first question of the day.
    assert guard.admit("198.51.100.3", NOW, user_id="7").outcome == "ok"
    with Session(migrated_engine) as session:
        row = _analytics(session)
    assert row is not None
    assert (row.visitors, row.questions, row.refused) == (3, 3, 1)


@pytestmark_db
def test_spend_cap_refusal_only_counts_refused(migrated_engine: Engine) -> None:
    """A spend-cap refusal happens before the visitor counter, so `analytics_daily` gets a
    `refused` increment and nothing else."""
    with Session(migrated_engine) as session, session.begin():
        session.add(
            QueryLog(
                created_at=datetime(2026, 11, 2, tzinfo=UTC),
                prompt_tokens=300_000,
                completion_tokens=0,
                eval_flags={"embedding_tokens": 0},
            )
        )
    refused = _guard(migrated_engine, cap=0.5).admit("192.0.2.1", NOW)
    assert refused.outcome == "spend_cap" and refused.limit == 2 and refused.used == 0
    with Session(migrated_engine) as session:
        row = _analytics(session)
        counters = session.execute(select(UsageCounter)).scalars().all()
    assert row is not None
    assert (row.visitors, row.questions, row.refused) == (0, 0, 1)
    assert counters == []  # the visitor never reached its counter


@pytestmark_db
def test_account_tier_is_also_capped_by_the_ip_ceiling(migrated_engine: Engine) -> None:
    """Audit H2: N signups from one IP cannot multiply the quota against the global spend
    cap — once the shared per-IP visitor counter is past the anonymous `daily_limit`, even
    the account tier is refused, while the same account from a fresh IP is admitted."""
    guard = _guard(migrated_engine, limit=2, account_limit=100)
    assert [guard.admit("198.51.100.1", NOW).outcome for _ in range(2)] == ["ok", "ok"]
    refused = guard.admit("198.51.100.1", NOW, user_id="fresh-account")
    assert refused.outcome == "rate_limited"
    # The account tier still reports its own quota; the IP-ceiling refusal did NOT
    # increment the account counter (used stays 0) and reports remaining 0.
    assert refused.limit == 100 and refused.used == 0
    assert refused.remaining == 0
    assert guard.admit("198.51.100.2", NOW, user_id="fresh-account").outcome == "ok"
    with Session(migrated_engine) as session:
        row = _analytics(session)
    assert row is not None
    assert row.refused == 1  # the IP-ceiling refusal counted, nothing else did


@pytestmark_db
def test_refused_requests_do_not_consume_quota(migrated_engine: Engine) -> None:
    """A quota-refused request must not increment any counter: repeated refusals leave the
    visitor counter at the limit, so the day's quota is only spent on admitted questions."""
    guard = _guard(migrated_engine, limit=2, account_limit=100)
    assert [guard.admit("198.51.100.1", NOW).outcome for _ in range(4)] == [
        "ok",
        "ok",
        "rate_limited",
        "rate_limited",
    ]
    with Session(migrated_engine) as session:
        key = visitor_hash("198.51.100.1", TODAY, b"test-secret")
        rows = session.execute(select(UsageCounter)).scalars().all()
    assert [(r.visitor, r.questions) for r in rows] == [(key, 2)]
    # The account tier from the same (now exhausted) IP is refused without its own
    # counter being created, and peek reports remaining 0 instead of the account headroom.
    refused = guard.admit("198.51.100.1", NOW, user_id="user-9")
    assert refused.outcome == "rate_limited" and refused.remaining == 0
    snap = guard.peek("198.51.100.1", NOW, user_id="user-9")
    assert snap.remaining == 0 and snap.used == 0  # min(100 - 0, 2 - 2)
    with Session(migrated_engine) as session:
        rows = session.execute(select(UsageCounter)).scalars().all()
    assert len(rows) == 1  # the account counter was never written


@pytestmark_db
def test_admit_feedback_throttles_in_a_separate_namespace(migrated_engine: Engine) -> None:
    """Audit H1: feedback votes count in their OWN visitor namespace (brand `"feedback"`),
    limited at `daily_limit`, with no spend-cap check (a vote is free) and no analytics
    bump; the question quotas are untouched by the votes."""
    with Session(migrated_engine) as session, session.begin():
        session.add(
            QueryLog(
                created_at=datetime(2026, 11, 2, tzinfo=UTC),
                prompt_tokens=9_000_000,
                completion_tokens=0,
                eval_flags={"embedding_tokens": 0},
            )
        )
    guard = _guard(migrated_engine, limit=1, cap=0.5)  # month spend ~18 EUR >> 0.5 cap
    assert guard.admit("203.0.113.1", NOW).outcome == "spend_cap"  # /ask is capped
    assert guard.admit_feedback("203.0.113.1", NOW).outcome == "ok"  # a vote is free
    second = guard.admit_feedback("203.0.113.1", NOW)
    assert second.outcome == "rate_limited"
    assert second.retry_after_s == seconds_to_next_day(NOW)
    with Session(migrated_engine) as session:
        feedback_key = visitor_hash("203.0.113.1", TODAY, b"test-secret", "feedback")
        rows = session.execute(select(UsageCounter)).scalars().all()
        # The refused second vote was not counted: the counter stays at 1.
        assert [r.questions for r in rows if r.visitor == feedback_key] == [1]
        # No b2c question counter was created (the only /ask call was refused pre-counter),
        # and the two feedback votes bumped no analytics — only the /ask spend-cap refusal
        # did (refused=1).
        assert all(r.visitor != visitor_hash("203.0.113.1", TODAY, b"test-secret") for r in rows)
        row = _analytics(session)
    assert row is not None
    assert (row.visitors, row.questions, row.refused) == (0, 0, 1)


@pytestmark_db
def test_admit_feedback_aggregates_ipv6_inside_a_64_prefix(migrated_engine: Engine) -> None:
    """The feedback throttle inherits `visitor_hash`'s canonicalization (audit H2): two
    addresses inside one IPv6 /64 share the feedback counter."""
    guard = _guard(migrated_engine, limit=1)
    assert guard.admit_feedback("2001:db8:aa:bb::1", NOW).outcome == "ok"
    assert guard.admit_feedback("2001:db8:aa:bb::2", NOW).outcome == "rate_limited"


def test_month_spend_cache_hits_expires_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DatabaseGuard._current_month_spend` caches monthly spend for `spend_cache_ttl_s`,
    refreshes on TTL expiry or month rollover, and resets via `clear_spend_cache()`."""
    from contextlib import nullcontext
    from typing import Any

    from app import limits as limits_mod

    now_mono = [100.0]
    calls = 0
    returned = [1.25]

    def fake_month_spend(_session: Any, _now: Any, _prices: Any) -> float:
        nonlocal calls
        calls += 1
        return returned[0]

    monkeypatch.setattr(limits_mod, "Session", lambda _engine: nullcontext())
    monkeypatch.setattr(limits_mod, "month_spend", fake_month_spend)

    guard = DatabaseGuard(
        engine=object(),  # type: ignore[arg-type]
        daily_limit=10,
        monthly_cap=5.0,
        prices=PRICES,
        secret=b"test-secret",
        account_limit=100,
        spend_cache_ttl_s=60.0,
        clock=lambda: now_mono[0],
    )
    assert guard._current_month_spend(NOW) == 1.25
    assert calls == 1

    # Within TTL: cache hit, no extra DB query.
    returned[0] = 9.99
    now_mono[0] = 159.0
    assert guard._current_month_spend(NOW) == 1.25
    assert calls == 1

    # Past TTL: cache miss, refreshes value.
    now_mono[0] = 160.1
    assert guard._current_month_spend(NOW) == 9.99
    assert calls == 2

    # Explicit clear forces immediate recompute.
    returned[0] = 2.5
    guard.clear_spend_cache()
    assert guard._current_month_spend(NOW) == 2.5
    assert calls == 3

    # Month rollover misses even within TTL.
    next_month = datetime(2026, 12, 1, 0, 1, tzinfo=UTC)
    returned[0] = 0.0
    assert guard._current_month_spend(next_month) == 0.0
    assert calls == 4
