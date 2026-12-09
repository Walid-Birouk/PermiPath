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
    month_spend,
    rates_for_model,
    seconds_to_next_day,
    seconds_to_next_month,
    visitor_hash,
)
from db.models import AnalyticsDaily, QueryLog, UsageCounter

PRICES = Prices(chat_input_per_m=2.0, chat_output_per_m=4.0, embed_input_per_m=1.0)
NOW = datetime(2026, 11, 27, 23, 0, tzinfo=UTC)
TODAY = date(2026, 11, 27)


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
    """D-035/D-041: `deepseek-flash` (direct DeepSeek API, CN) is the default when
    `DEEPSEEK_API_KEY` is set, the Mistral EU ids stay selectable, and the retired
    `mistral-medium-2604` keeps its historical rate so past logs still price right."""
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
def test_daily_limit_counts_per_visitor_and_drops_past_days(migrated_engine: Engine) -> None:
    guard = _guard(migrated_engine)
    with Session(migrated_engine) as session, session.begin():
        session.add(UsageCounter(day=date(2026, 11, 26), visitor="old", questions=9))
    outcomes = [guard.admit("198.51.100.1", NOW).outcome for _ in range(3)]
    assert outcomes == ["ok", "ok", "rate_limited"]
    assert guard.admit("198.51.100.2", NOW).outcome == "ok"
    with Session(migrated_engine) as session:
        rows = session.execute(select(UsageCounter)).scalars().all()
        assert {r.day for r in rows} == {date(2026, 11, 27)}
        assert all("198.51.100" not in r.visitor for r in rows)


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
    assert guard.peek("198.51.100.1", NOW, user_id="user-7") == QuotaSnapshot(
        limit=100, used=0, tier="account"
    )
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
    IP-derived hash."""
    guard = _guard(migrated_engine, limit=2, account_limit=3)
    anonymous = [guard.admit("198.51.100.1", NOW) for _ in range(3)]
    assert [a.outcome for a in anonymous] == ["ok", "ok", "rate_limited"]
    account = [guard.admit("198.51.100.1", NOW, user_id="7") for _ in range(4)]
    assert [a.outcome for a in account] == ["ok", "ok", "ok", "rate_limited"]
    # Admission carries the tier quota back to the response/headers.
    assert account[3].limit == 3 and account[3].used == 4
    assert anonymous[2].limit == 2 and anonymous[2].used == 3
    with Session(migrated_engine) as session:
        rows = session.execute(select(UsageCounter)).scalars().all()
        ip_key = visitor_hash("198.51.100.1", TODAY, b"test-secret")
        account_keys = [r for r in rows if r.visitor != ip_key]
        assert len(account_keys) == 1 and account_keys[0].questions == 4
        # The stored key is exactly the day-salted account HMAC, never the IP-derived hash.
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
    assert guard.admit("198.51.100.2", NOW, user_id="7").outcome == "ok"  # a 3rd distinct visitor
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
