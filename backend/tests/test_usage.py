from datetime import date

from fastapi.testclient import TestClient

from app.main import create_app
from app.usage import (
    CostBreakdownOut,
    DailyUsageOut,
    PeriodUsageOut,
    PricingOut,
    UsageResponse,
    get_usage_provider,
)


def test_usage_endpoint_returns_aggregate_cost_summary() -> None:
    sample = UsageResponse(
        model="mistral-medium-2604",
        embed_model="mistral-embed",
        prompt_version="answer.v7",
        pricing=PricingOut(chat_input_per_m=1.5, chat_output_per_m=7.5, embed_input_per_m=0.1),
        monthly_cap_eur=5.0,
        daily_question_limit=10,
        account_daily_question_limit=100,
        cap_used_pct=2.5,
        estimated_queries_remaining=487,
        month=PeriodUsageOut(
            period="2026-12",
            queries=13,
            prompt_tokens=56069,
            completion_tokens=5490,
            embedding_tokens=285,
            avg_latency_ms=3438,
            cost_usd=0.125307,
            cost_breakdown=CostBreakdownOut(
                input_usd=0.084104, output_usd=0.041175, embed_usd=0.000029
            ),
            avg_cost_per_query_usd=0.009639,
        ),
        all_time=PeriodUsageOut(
            period="all_time",
            queries=13,
            prompt_tokens=56069,
            completion_tokens=5490,
            embedding_tokens=285,
            avg_latency_ms=3438,
            cost_usd=0.125307,
            cost_breakdown=CostBreakdownOut(
                input_usd=0.084104, output_usd=0.041175, embed_usd=0.000029
            ),
            avg_cost_per_query_usd=0.009639,
        ),
        today=DailyUsageOut(day=date(2026, 12, 8), visitors=9, questions=21, refused=2),
        last_30_days=[
            DailyUsageOut(day=date(2026, 11, 27), visitors=5, questions=18, refused=1),
            DailyUsageOut(day=date(2026, 12, 8), visitors=9, questions=21, refused=2),
        ],
    )
    app = create_app()
    app.dependency_overrides[get_usage_provider] = lambda: lambda: sample
    client = TestClient(app)

    res = client.get("/usage")
    assert res.status_code == 200
    body = res.json()
    assert body["model"] == "mistral-medium-2604"
    assert body["month"]["queries"] == 13
    assert body["month"]["cost_usd"] == 0.125307
    assert body["estimated_queries_remaining"] == 487
    # Two-tier limits and aggregate-only daily counters (D-020).
    assert body["daily_question_limit"] == 10
    assert body["account_daily_question_limit"] == 100
    assert body["today"] == {
        "day": "2026-12-08",
        "visitors": 9,
        "questions": 21,
        "refused": 2,
    }
    assert [d["day"] for d in body["last_30_days"]] == ["2026-11-27", "2026-12-08"]
    assert body["last_30_days"][-1] == body["today"]


def test_cached_usage_hits_expires_clears_and_respects_engine_identity(
    monkeypatch: object,
) -> None:
    import pytest

    from app import usage as usage_mod
    from app.usage import cached_usage, clear_usage_cache

    assert isinstance(monkeypatch, pytest.MonkeyPatch)

    class _DummyEngine:
        pass

    sample_period = PeriodUsageOut(
        period="2026-12",
        queries=1,
        prompt_tokens=10,
        completion_tokens=5,
        embedding_tokens=2,
        avg_latency_ms=100,
        cost_usd=0.001,
        cost_breakdown=CostBreakdownOut(input_usd=0.0005, output_usd=0.0004, embed_usd=0.0001),
        avg_cost_per_query_usd=0.001,
    )

    def _make_resp(queries: int) -> UsageResponse:
        return UsageResponse(
            model="mistral-5-flash",
            embed_model="mistral-embed",
            prompt_version="answer.v7",
            pricing=PricingOut(chat_input_per_m=0.21, chat_output_per_m=0.6, embed_input_per_m=0.1),
            monthly_cap_eur=5.0,
            daily_question_limit=10,
            account_daily_question_limit=100,
            cap_used_pct=0.02,
            estimated_queries_remaining=4999,
            month=sample_period.model_copy(update={"queries": queries}),
            all_time=sample_period.model_copy(update={"queries": queries}),
            today=None,
            last_30_days=[],
        )

    now_mono = [50.0]
    calls = 0

    def fake_compute(_engine: object) -> UsageResponse:
        nonlocal calls
        calls += 1
        return _make_resp(calls)

    monkeypatch.setattr(usage_mod, "compute_usage", fake_compute)
    clear_usage_cache()
    try:
        eng_a = _DummyEngine()
        eng_b = _DummyEngine()

        first = cached_usage(eng_a, ttl_s=60.0, clock=lambda: now_mono[0])  # type: ignore[arg-type]
        assert first.month.queries == 1 and calls == 1

        # Within TTL on same engine: cache hit.
        now_mono[0] = 109.0
        assert cached_usage(eng_a, ttl_s=60.0, clock=lambda: now_mono[0]) is first  # type: ignore[arg-type]
        assert calls == 1

        # Different engine misses even within TTL.
        second = cached_usage(eng_b, ttl_s=60.0, clock=lambda: now_mono[0])  # type: ignore[arg-type]
        assert second.month.queries == 2 and calls == 2

        # Expired TTL refreshes.
        now_mono[0] = 170.0
        third = cached_usage(eng_b, ttl_s=60.0, clock=lambda: now_mono[0])  # type: ignore[arg-type]
        assert third.month.queries == 3 and calls == 3

        # Explicit clear forces immediate recompute.
        clear_usage_cache()
        fourth = cached_usage(eng_b, ttl_s=60.0, clock=lambda: now_mono[0])  # type: ignore[arg-type]
        assert fourth.month.queries == 4 and calls == 4
    finally:
        clear_usage_cache()
