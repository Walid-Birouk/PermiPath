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
