"""Regulatory drift monitor for nightly CI (`python -m ingestion check-drift`, D-029).

Detects two classes of regulatory drift before stale legal figures reach users:
1. **Rule-source drift**: a chunk referenced by `sources/rules.yaml` was modified or removed in
   `changelog` within the lookback window, or a rule's verbatim quote no longer matches the
   currently indexed text.
2. **SMIC drift**: the live monthly gross SMIC returned by URSSAF Mon-Entreprise Publicodes
   differs from the expected baseline, flagging all SMIC-indexed thresholds (`salarié`, `rece`,
   `talent_salarie_qualifie`, `carte_bleue_europeenne`, `stage`) for human verification.
"""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import ChangelogEntry
from ingestion.rules import RULES_PATH, RulesFile, check_rules, indexed_sources, load_rules_file
from tools.runtime import ToolError
from tools.salary import PublicodesClient

# Live URSSAF Mon-Entreprise Publicodes value verified 2026-12-06 (consistent with
# `rece-salary` = 2 846,02 EUR): monthly gross SMIC for 35h/week until the next
# official revalorisation.
DEFAULT_SMIC_BASELINE_EUR = 1897.35

SMIC_TOLERANCE_EUR = 0.50
SMIC_AFFECTED_TOPICS = frozenset({"salary_threshold", "internship", "resources"})


@dataclass(frozen=True)
class RuleDriftAlert:
    rule_id: str
    source: str
    reason: str
    detail: str
    detected_at: str


@dataclass(frozen=True)
class SmicDriftAlert:
    live_smic_monthly_eur: float
    expected_smic_monthly_eur: float
    delta_eur: float
    affected_rule_ids: tuple[str, ...]
    checked_at: str


@dataclass(frozen=True)
class DriftReport:
    checked_at: str
    rule_alerts: tuple[RuleDriftAlert, ...] = ()
    smic_alert: SmicDriftAlert | None = None
    live_smic_monthly_eur: float | None = None
    errors: tuple[str, ...] = field(default_factory=tuple)

    @property
    def needs_review(self) -> bool:
        return bool(self.rule_alerts or self.smic_alert)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked_at": self.checked_at,
            "needs_review": self.needs_review,
            "live_smic_monthly_eur": self.live_smic_monthly_eur,
            "rule_alerts": [asdict(a) for a in self.rule_alerts],
            "smic_alert": asdict(self.smic_alert) if self.smic_alert else None,
            "errors": list(self.errors),
        }


def detect_rule_drift(
    session: Session,
    rules: RulesFile,
    *,
    since: datetime,
    now: datetime | None = None,
) -> tuple[RuleDriftAlert, ...]:
    """Flag rules whose cited source changed in `changelog` or whose quote no longer matches."""
    ts = (now or datetime.now(UTC)).isoformat()
    by_source: dict[str, list[str]] = {}
    for rule in rules.rules:
        by_source.setdefault(rule.source, []).append(rule.id)

    alerts: list[RuleDriftAlert] = []
    seen: set[tuple[str, str]] = set()

    # 1. Verify every rule quote against the live indexed chunks.
    sources = indexed_sources(session, set(by_source))
    for err in check_rules(rules, sources):
        rule_id = err.split(":", 1)[0].strip()
        src = next((r.source for r in rules.rules if r.id == rule_id), "unknown")
        key = (rule_id, "quote_invalidated")
        if key not in seen:
            seen.add(key)
            alerts.append(
                RuleDriftAlert(
                    rule_id=rule_id,
                    source=src,
                    reason="quote_invalidated",
                    detail=err,
                    detected_at=ts,
                )
            )

    # 2. Check recent changelog mutations on any source referenced by rules.yaml.
    #    Only `pending` entries count: a reviewed/dismissed change was already triaged
    #    by a human, so re-alerting on it would be noise.
    rows = session.scalars(
        select(ChangelogEntry)
        .where(ChangelogEntry.detected_at >= since)
        .where(ChangelogEntry.change_type.in_(("modified", "removed")))
        .where(ChangelogEntry.status == "pending")
        .order_by(ChangelogEntry.detected_at.desc())
    ).all()
    for row in rows:
        ref = f"{row.source_type}:{row.source_id}"
        for rule_id in by_source.get(ref, ()):
            reason = f"source_{row.change_type}"
            key = (rule_id, reason)
            if key not in seen:
                seen.add(key)
                detail = (
                    f"{ref} ({row.chunk_id or 'source'}) {row.change_type}: "
                    f"{row.old_hash or '-'} -> {row.new_hash or '-'}"
                )
                alerts.append(
                    RuleDriftAlert(
                        rule_id=rule_id,
                        source=ref,
                        reason=reason,
                        detail=detail,
                        detected_at=row.detected_at.isoformat(),
                    )
                )

    return tuple(alerts)


def detect_smic_drift(
    client: PublicodesClient,
    rules: RulesFile,
    *,
    expected_smic_monthly_eur: float = DEFAULT_SMIC_BASELINE_EUR,
    tolerance_eur: float = SMIC_TOLERANCE_EUR,
    now: datetime | None = None,
) -> tuple[float | None, SmicDriftAlert | None, str | None]:
    """Poll live SMIC from Publicodes and return `(live_smic, alert_or_none, error_or_none)`."""
    ts = (now or datetime.now(UTC)).isoformat()
    try:
        ev = client.evaluate_salary(expected_smic_monthly_eur, cadre=False)
    except ToolError as exc:
        return None, None, f"Publicodes SMIC check failed: {exc}"

    live = round(ev["smic_monthly_gross_eur"], 2)
    delta = round(live - expected_smic_monthly_eur, 2)
    if abs(delta) <= tolerance_eur:
        return live, None, None

    affected = tuple(sorted(r.id for r in rules.rules if r.topic in SMIC_AFFECTED_TOPICS))
    return (
        live,
        SmicDriftAlert(
            live_smic_monthly_eur=live,
            expected_smic_monthly_eur=expected_smic_monthly_eur,
            delta_eur=delta,
            affected_rule_ids=affected,
            checked_at=ts,
        ),
        None,
    )


def run_drift_check(
    *,
    session: Session | None = None,
    publicodes: PublicodesClient | None = None,
    rules_path: Path = RULES_PATH,
    since_hours: int = 24,
    expected_smic_monthly_eur: float = DEFAULT_SMIC_BASELINE_EUR,
    now: datetime | None = None,
) -> DriftReport:
    """Execute enabled drift checks and return a unified `DriftReport`."""
    current = now or datetime.now(UTC)
    rules = load_rules_file(rules_path)
    rule_alerts: tuple[RuleDriftAlert, ...] = ()
    errors: list[str] = []

    if session is not None:
        since = current - timedelta(hours=since_hours)
        rule_alerts = detect_rule_drift(session, rules, since=since, now=current)

    live_smic: float | None = None
    smic_alert: SmicDriftAlert | None = None
    if publicodes is not None:
        live_smic, smic_alert, err = detect_smic_drift(
            publicodes,
            rules,
            expected_smic_monthly_eur=expected_smic_monthly_eur,
            now=current,
        )
        if err:
            errors.append(err)

    return DriftReport(
        checked_at=current.isoformat(),
        rule_alerts=rule_alerts,
        smic_alert=smic_alert,
        live_smic_monthly_eur=live_smic,
        errors=tuple(errors),
    )


def render_drift_markdown(report: DriftReport) -> str:
    """Render a concise Markdown summary suitable for GitHub Actions job summaries or issues."""
    status = "NEEDS REVIEW" if report.needs_review else "OK"
    lines = [
        f"# Regulatory Drift Report ({status})",
        "",
        f"- Checked at: `{report.checked_at}`",
        f"- Live monthly gross SMIC: `{report.live_smic_monthly_eur}` EUR",
        f"- Rule alerts: `{len(report.rule_alerts)}`",
        f"- SMIC drift alert: `{'yes' if report.smic_alert else 'no'}`",
    ]
    if report.smic_alert:
        a = report.smic_alert
        lines.extend(
            [
                "",
                "## SMIC Revalorisation Detected",
                (
                    f"Live SMIC (`{a.live_smic_monthly_eur:.2f}` EUR) differs from baseline "
                    f"(`{a.expected_smic_monthly_eur:.2f}` EUR, delta `{a.delta_eur:+.2f}` EUR)."
                ),
                f"Affected rules to verify: {', '.join(f'`{r}`' for r in a.affected_rule_ids)}",
            ]
        )
    if report.rule_alerts:
        lines.extend(
            [
                "",
                "## Rule Source Alerts",
                "",
                "| Rule ID | Source | Reason | Detail |",
                "|---|---|---|---|",
            ]
        )
        for alert in report.rule_alerts:
            detail = alert.detail.replace("|", "\\|")
            lines.append(f"| `{alert.rule_id}` | `{alert.source}` | `{alert.reason}` | {detail} |")
    if report.errors:
        lines.extend(["", "## Check Errors", ""])
        for err in report.errors:
            lines.append(f"- {err}")
    return "\n".join(lines) + "\n"
