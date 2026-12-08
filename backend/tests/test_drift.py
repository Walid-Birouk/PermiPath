"""Unit tests for Phase 5 regulatory drift monitor (`ingestion/drift.py`, D-029)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2

from ingestion.__main__ import main as ingestion_main
from ingestion.drift import (
    DEFAULT_SMIC_BASELINE_EUR,
    SMIC_TOLERANCE_EUR,
    DriftReport,
    RuleDriftAlert,
    SmicDriftAlert,
    detect_rule_drift,
    detect_smic_drift,
    render_drift_markdown,
)
from ingestion.rules import load_rules_file
from tools.salary import PublicodesClient

NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)


def _mock_publicodes(smic: float | None) -> PublicodesClient:
    def handler(_: httpx2.Request) -> httpx2.Response:
        if smic is None:
            return httpx2.Response(500)
        return httpx2.Response(
            200,
            json={
                "evaluate": [
                    {"nodeValue": smic, "unit": "€/mois"},
                    {"nodeValue": 1426.3, "unit": "€/mois"},
                ]
            },
        )

    http = httpx2.Client(
        base_url="https://mon-entreprise.urssaf.fr",
        transport=httpx2.MockTransport(handler),
    )
    return PublicodesClient(http=http)


def test_detect_smic_drift_flags_revalorisation_and_ignores_minor_rounding() -> None:
    rules = load_rules_file()

    live, alert, err = detect_smic_drift(
        _mock_publicodes(1801.80), rules, expected_smic_monthly_eur=1801.80, now=NOW
    )
    assert err is None
    assert live == 1801.80
    assert alert is None

    live2, alert2, err2 = detect_smic_drift(
        _mock_publicodes(1845.50), rules, expected_smic_monthly_eur=1801.80, now=NOW
    )
    assert err2 is None
    assert live2 == 1845.50
    assert alert2 is not None
    assert alert2.delta_eur == 43.70
    assert len(alert2.affected_rule_ids) > 0

    live3, alert3, err3 = detect_smic_drift(
        _mock_publicodes(None), rules, expected_smic_monthly_eur=1801.80, now=NOW
    )
    assert live3 is None
    assert alert3 is None
    assert err3 is not None and "Publicodes" in err3


def test_detect_rule_drift_catches_quote_invalidation_and_changelog_mutations(
    monkeypatch: Any,
) -> None:
    rules = load_rules_file()
    first_rule = rules.rules[0]
    src_type, src_id = first_rule.source.split(":", 1)

    # Return empty text for the first rule's source so its verbatim quote fails verification.
    monkeypatch.setattr("ingestion.drift.indexed_sources", lambda _s, _refs: {})

    fake_changelog_row = SimpleNamespace(
        source_type=src_type,
        source_id=src_id,
        chunk_id=f"{first_rule.source}:0",
        change_type="modified",
        old_hash="aaa",
        new_hash="bbb",
        detected_at=NOW - timedelta(hours=1),
    )

    class FakeScalarResult:
        def all(self) -> list[Any]:
            return [fake_changelog_row]

    class FakeSession:
        def scalars(self, _stmt: Any) -> FakeScalarResult:
            return FakeScalarResult()

    alerts = detect_rule_drift(
        FakeSession(),  # type: ignore[arg-type]
        rules,
        since=NOW - timedelta(hours=24),
        now=NOW,
    )
    reasons = {(a.rule_id, a.reason) for a in alerts}
    assert (first_rule.id, "quote_invalidated") in reasons
    assert (first_rule.id, "source_modified") in reasons


def test_default_smic_baseline_matches_live_publicodes_without_alert() -> None:
    """The shipped baseline is the live URSSAF Publicodes SMIC: no alert at equality,
    an alert as soon as the drift exceeds `SMIC_TOLERANCE_EUR`."""
    assert DEFAULT_SMIC_BASELINE_EUR == 1897.35
    rules = load_rules_file()

    live, alert, err = detect_smic_drift(_mock_publicodes(1897.35), rules, now=NOW)
    assert err is None
    assert live == 1897.35
    assert alert is None

    drifted = round(1897.35 + SMIC_TOLERANCE_EUR + 0.01, 2)
    live2, alert2, err2 = detect_smic_drift(_mock_publicodes(drifted), rules, now=NOW)
    assert err2 is None
    assert live2 == drifted
    assert alert2 is not None
    assert alert2.delta_eur > SMIC_TOLERANCE_EUR
    assert len(alert2.affected_rule_ids) > 0


def test_detect_rule_drift_filters_changelog_mutations_on_pending_status(
    monkeypatch: Any,
) -> None:
    """Only `pending` changelog entries alert: reviewed/dismissed changes are triaged."""
    rules = load_rules_file()
    monkeypatch.setattr("ingestion.drift.indexed_sources", lambda _s, _refs: {})

    captured: dict[str, Any] = {}

    class FakeScalarResult:
        def all(self) -> list[Any]:
            return []

    class FakeSession:
        def scalars(self, stmt: Any) -> FakeScalarResult:
            captured["stmt"] = stmt
            return FakeScalarResult()

    alerts = detect_rule_drift(
        FakeSession(),  # type: ignore[arg-type]
        rules,
        since=NOW - timedelta(hours=24),
        now=NOW,
    )
    assert all(a.reason == "quote_invalidated" for a in alerts)
    sql = str(captured["stmt"].compile(compile_kwargs={"literal_binds": True}))
    assert "status" in sql
    assert "'pending'" in sql
    assert "'modified'" in sql and "'removed'" in sql


def test_render_drift_markdown_formats_ok_and_needs_review() -> None:
    ok_md = render_drift_markdown(
        DriftReport(checked_at=NOW.isoformat(), live_smic_monthly_eur=1801.80)
    )
    assert "(OK)" in ok_md
    assert "SMIC Revalorisation Detected" not in ok_md

    alert_report = DriftReport(
        checked_at=NOW.isoformat(),
        live_smic_monthly_eur=1850.00,
        rule_alerts=(
            RuleDriftAlert(
                rule_id="student-work-hours",
                source="fact_sheet:F2713",
                reason="source_modified",
                detail="fact_sheet:F2713 modified: aaa -> bbb",
                detected_at=NOW.isoformat(),
            ),
        ),
        smic_alert=SmicDriftAlert(
            live_smic_monthly_eur=1850.00,
            expected_smic_monthly_eur=1801.80,
            delta_eur=48.20,
            affected_rule_ids=("student-resources",),
            checked_at=NOW.isoformat(),
        ),
    )
    assert alert_report.needs_review is True
    md = render_drift_markdown(alert_report)
    assert "(NEEDS REVIEW)" in md
    assert "SMIC Revalorisation Detected" in md
    assert "student-work-hours" in md


def test_import_tension_cli_dry_run(tmp_path: Path, capsys: Any) -> None:
    csv_file = tmp_path / "tension.csv"
    csv_file.write_text(
        "region_code,region_name,rome_code,fap_code,job_label\n"
        "11,Île-de-France,M1805,M2Z90,Études et développement informatique\n",
        encoding="utf-8",
    )
    code = ingestion_main(["import-tension", str(csv_file), "--dry-run"])
    assert code == 0
    assert "1 valid rows parsed" in capsys.readouterr().out
