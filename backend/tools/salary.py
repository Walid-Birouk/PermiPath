"""URSSAF Mon-Entreprise Publicodes salary & permit-threshold verification tool (D-029).

Calls the zero-auth URSSAF Publicodes REST API (`POST https://mon-entreprise.urssaf.fr/api/v1/evaluate`)
to retrieve the live statutory SMIC and compute exact gross-to-net salary, then compares the offer
deterministically against residence-permit salary thresholds loaded from the sourced `rules`
table (no hardcoded figures; AGENTS.md rule 6).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from db.models import Rule
from rag.precedence import RegimeSpec, get_regime
from tools.runtime import (
    DEFAULT_TIMEOUT_S,
    CachedExecutor,
    ToolCacheStore,
    ToolError,
    ToolFact,
    ToolOutput,
)

PUBLICODES_BASE_URL = "https://mon-entreprise.urssaf.fr"
PUBLICODES_SOURCE_NAME = "URSSAF Mon-Entreprise (Publicodes)"
PUBLICODES_SOURCE_URL = "https://mon-entreprise.urssaf.fr/simulateurs/salaire-brut-net"
SALARY_CACHE_TTL = timedelta(hours=24)

# Rule ids in `sources/rules.yaml` that carry the sourced permit salary thresholds.
RECE_SALARY_RULE_ID = "rece-salary"
TALENT_SALARY_RULE_ID = "talent-salary"
BLUE_CARD_SALARY_RULE_ID = "blue-card-salary"

_EURO_AMOUNT = re.compile(r"([\d\s\u00a0\u202f]+(?:[.,]\d+)?)\s*€")

# Data-driven applicability (`sources/regimes.yaml`): a threshold tied to a CESEDA permit the
# regime's agreement does not provide is not applicable (e.g. RECE or passeport talent for an
# Algerian national); EU/EEA/Swiss free movement suspends every non-SMIC threshold.
_THRESHOLD_PERMITS: dict[str, tuple[str, ...]] = {
    "rece_master_exemption": ("rece",),
    "talent_salarie_qualifie": ("talent_salarie_qualifie", "talent"),
    "carte_bleue_europeenne": ("carte_bleue_europeenne",),
}


def _is_threshold_applicable(key: str, regime: RegimeSpec) -> bool:
    if key == "smic_salarie":
        return True
    if regime.exclusivity == "eu_free_movement":
        return False
    permits = _THRESHOLD_PERMITS.get(key, ())
    return not any(p in regime.non_applicable_permits for p in permits)


@dataclass(frozen=True)
class SourcedThreshold:
    """A salary threshold amount plus the citation of the sourced rule that carries it."""

    amount: float
    source_name: str
    source_url: str


@dataclass(frozen=True)
class SalaryThresholds:
    """The three permit salary thresholds injected from the sourced `rules` table.

    A `None` field means the rule row was missing from the DB: the tool fails closed and
    omits that threshold from its output instead of falling back to a hardcoded number.
    """

    rece_monthly_gross: SourcedThreshold | None = None
    talent_annual_gross: SourcedThreshold | None = None
    blue_card_annual_gross: SourcedThreshold | None = None


def _parse_euro_amount(value: str) -> float | None:
    """Extract the euro-denominated figure from a rule `value` string (e.g. `2 846,02 €`)."""
    match = _EURO_AMOUNT.search(value)
    if match is None:
        return None
    raw = match.group(1).replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def load_salary_thresholds(engine: Engine) -> SalaryThresholds | None:
    """Load the three permit salary thresholds from the verified `rules` table.

    Returns `None` when none of the three rule rows are present (fail closed: the tool
    will omit every non-SMIC threshold). Individual missing rows become `None` fields.
    """
    rule_ids = (RECE_SALARY_RULE_ID, TALENT_SALARY_RULE_ID, BLUE_CARD_SALARY_RULE_ID)
    with Session(engine) as session:
        rows = list(
            session.execute(
                select(Rule).where(Rule.id.in_(rule_ids), Rule.verified_at.is_not(None))
            ).scalars()
        )
    by_id = {r.id: r for r in rows}
    if not by_id:
        return None

    def _sourced(rule_id: str) -> SourcedThreshold | None:
        row = by_id.get(rule_id)
        if row is None:
            return None
        amount = _parse_euro_amount(row.value)
        if amount is None:
            return None
        return SourcedThreshold(amount=amount, source_name=row.source_title, source_url=row.url)

    return SalaryThresholds(
        rece_monthly_gross=_sourced(RECE_SALARY_RULE_ID),
        talent_annual_gross=_sourced(TALENT_SALARY_RULE_ID),
        blue_card_annual_gross=_sourced(BLUE_CARD_SALARY_RULE_ID),
    )


class SalaryThresholdInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    gross_amount: float | None = Field(default=None, gt=0, le=5_000_000)
    """`None` = reference mode: no user amount to compare, the tool returns the live SMIC
    plus the applicable sourced thresholds (a « quel est le salaire minimum ? » question)."""
    period: Literal["monthly", "annual"] = "annual"
    cadre: bool = False
    regime_id: str = "general"


class PublicodesClient:
    """Thin `httpx2` client for URSSAF Mon-Entreprise Publicodes (`/api/v1/evaluate`)."""

    def __init__(
        self,
        base_url: str = PUBLICODES_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http: httpx2.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._http = http

    def _evaluate(self, expressions: list[str], situation: dict[str, Any]) -> list[Any]:
        """POST `/api/v1/evaluate` and return the raw `evaluate` array (one entry per
        expression); raises `ToolError` on any transport/payload failure."""
        payload = {"expressions": expressions, "situation": situation}
        client = self._http or httpx2.Client(base_url=self._base_url, timeout=self._timeout_s)
        try:
            response = client.post("/api/v1/evaluate", json=payload)
            response.raise_for_status()
            body = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            raise ToolError(f"publicodes request failed: {type(exc).__name__}") from exc
        finally:
            if self._http is None:
                client.close()
        evaluated = body.get("evaluate") if isinstance(body, dict) else None
        if not isinstance(evaluated, list) or not evaluated:
            raise ToolError("publicodes returned malformed evaluate array")
        return evaluated

    def evaluate_salary(self, monthly_gross_eur: float, cadre: bool = False) -> dict[str, float]:
        situation: dict[str, Any] = {
            "salarié . contrat . salaire brut": f"{monthly_gross_eur:.2f} €/mois",
        }
        if cadre:
            situation["salarié . contrat . statut cadre"] = "oui"
        evaluated = self._evaluate(
            ["SMIC", "salarié . rémunération . net . à payer avant impôt"], situation
        )
        if len(evaluated) < 2:
            raise ToolError("publicodes returned malformed evaluate array")
        smic_val = _extract_number(evaluated[0])
        net_val = _extract_number(evaluated[1])
        if smic_val is None or net_val is None or smic_val <= 0 or net_val <= 0:
            raise ToolError("publicodes returned non-numeric salary values")
        return {
            "smic_monthly_gross_eur": round(smic_val, 2),
            "estimated_monthly_net_eur": round(net_val, 2),
        }

    def evaluate_smic_reference(self) -> dict[str, float | None]:
        """Live statutory SMIC with no salary situation (reference mode): monthly gross, plus
        hourly gross when the Publicodes model exposes it. Never a hardcoded figure."""
        evaluated = self._evaluate(["SMIC", "SMIC horaire"], {})
        smic_val = _extract_number(evaluated[0])
        if smic_val is None or smic_val <= 0:
            raise ToolError("publicodes returned non-numeric SMIC")
        result: dict[str, float | None] = {"smic_monthly_gross_eur": round(smic_val, 2)}
        hourly = _extract_number(evaluated[1]) if len(evaluated) > 1 else None
        if hourly is not None and hourly > 0:
            result["smic_hourly_gross_eur"] = round(hourly, 2)
        return result


def _extract_number(entry: Any) -> float | None:
    if not isinstance(entry, dict):
        return None
    raw = entry.get("nodeValue")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


@dataclass
class SalaryThresholdTool:
    """Cached, circuit-broken deterministic salary & permit-threshold checker.

    Permit thresholds come from `thresholds` (loaded from the sourced `rules` table); when a
    threshold is `None` the corresponding check is omitted from the card and facts (fail
    closed). SMIC and net estimates always come from the live Publicodes API.
    """

    client: PublicodesClient = field(default_factory=PublicodesClient)
    cache: ToolCacheStore | None = None
    ttl: timedelta = SALARY_CACHE_TTL
    thresholds: SalaryThresholds | None = None
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = lambda: __import__("time").monotonic()
    _executor: CachedExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._executor = CachedExecutor(
            tool_name="compute_salary_thresholds",
            ttl=self.ttl,
            cache=self.cache,
            now_fn=self.now_fn,
            monotonic_fn=self.monotonic_fn,
        )

    def execute(self, params: SalaryThresholdInput) -> ToolOutput | None:
        if params.gross_amount is None:
            return self._execute_reference(params)
        monthly_gross = (
            round(params.gross_amount, 2)
            if params.period == "monthly"
            else round(params.gross_amount / 12.0, 2)
        )
        # An annual input is compared against annual thresholds as given: the
        # annual -> monthly -> annual round trip can drift by a few cents and flip
        # the verdict at a threshold boundary.
        annual_gross = (
            round(params.gross_amount, 2)
            if params.period == "annual"
            else round(monthly_gross * 12.0, 2)
        )
        cache_key = f"gross:{monthly_gross:.2f}:cadre:{int(params.cadre)}"

        def _fetch(now: datetime) -> dict[str, Any]:
            values = self.client.evaluate_salary(monthly_gross, cadre=params.cadre)
            return {**values, "fetched_at": now.date().isoformat()}

        data = self._executor.run(cache_key, _fetch)
        if data is None:
            return None

        smic_monthly = float(data["smic_monthly_gross_eur"])
        net_monthly = float(data["estimated_monthly_net_eur"])
        fetched_at = str(data["fetched_at"])
        regime = get_regime(params.regime_id)
        t = self.thresholds
        meets_smic = monthly_gross >= smic_monthly
        rece = t.rece_monthly_gross if t is not None else None
        talent = t.talent_annual_gross if t is not None else None
        blue_card = t.blue_card_annual_gross if t is not None else None
        meets_rece = rece is not None and monthly_gross >= rece.amount
        meets_talent = talent is not None and annual_gross >= talent.amount
        meets_blue_card = blue_card is not None and annual_gross >= blue_card.amount

        thresholds_card: dict[str, Any] = {
            "smic_salarie": {
                "required_monthly_eur": smic_monthly,
                "meets": meets_smic,
                "applicable": _is_threshold_applicable("smic_salarie", regime),
            },
        }
        if rece is not None:
            thresholds_card["rece_master_exemption"] = {
                "required_monthly_eur": rece.amount,
                "meets": meets_rece,
                "applicable": _is_threshold_applicable("rece_master_exemption", regime),
            }
        if talent is not None:
            thresholds_card["talent_salarie_qualifie"] = {
                "required_annual_eur": talent.amount,
                "meets": meets_talent,
                "applicable": _is_threshold_applicable("talent_salarie_qualifie", regime),
            }
        if blue_card is not None:
            thresholds_card["carte_bleue_europeenne"] = {
                "required_annual_eur": blue_card.amount,
                "meets": meets_blue_card,
                "applicable": _is_threshold_applicable("carte_bleue_europeenne", regime),
            }

        card: dict[str, Any] = {
            "tool": "compute_salary_thresholds",
            "monthly_gross_eur": monthly_gross,
            "annual_gross_eur": annual_gross,
            "estimated_monthly_net_eur": net_monthly,
            "smic_monthly_gross_eur": smic_monthly,
            "cadre": params.cadre,
            "thresholds": thresholds_card,
            "source_name": PUBLICODES_SOURCE_NAME,
            "source_url": PUBLICODES_SOURCE_URL,
            "fetched_at": fetched_at,
        }

        def _yn(ok: bool) -> str:
            return "oui" if ok else "non"

        parts = [f"SMIC={_yn(meets_smic)}"]
        if rece is not None and _is_threshold_applicable("rece_master_exemption", regime):
            parts.append(f"RECE/dispense ({rece.amount:.2f} €/mois)={_yn(meets_rece)}")
        if talent is not None and _is_threshold_applicable("talent_salarie_qualifie", regime):
            parts.append(f"Talent ({talent.amount:.0f} €/an)={_yn(meets_talent)}")
        if blue_card is not None and _is_threshold_applicable("carte_bleue_europeenne", regime):
            parts.append(f"Carte bleue UE ({blue_card.amount:.0f} €/an)={_yn(meets_blue_card)}")
        card["threshold_summary"] = ", ".join(parts)
        # SMIC and net estimate come from Publicodes; each permit threshold cites its own
        # sourced rule (Service-Public fact sheet), never Publicodes.
        facts = [
            ToolFact(
                id="salary:smic",
                label="SMIC mensuel brut (Publicodes)",
                value=f"{smic_monthly:.2f} €",
                source_name=PUBLICODES_SOURCE_NAME,
                source_url=PUBLICODES_SOURCE_URL,
                fetched_at=fetched_at,
            ),
            ToolFact(
                id="salary:net_estimate",
                label=f"Salaire net mensuel estimé pour {monthly_gross:.2f} € brut/mois",
                value=f"{net_monthly:.2f} €",
                source_name=PUBLICODES_SOURCE_NAME,
                source_url=PUBLICODES_SOURCE_URL,
                fetched_at=fetched_at,
            ),
        ]
        if rece is not None:
            rece_label = (
                f"Seuil RECE/dispense pour {annual_gross:.2f} € brut/an : "
                f"{rece.amount:.2f} €/mois requis ({_yn(meets_rece)})"
            )
            facts.append(
                ToolFact(
                    id="salary:threshold:rece",
                    label=rece_label,
                    value=f"{rece.amount:.2f} €/mois",
                    source_name=rece.source_name,
                    source_url=rece.source_url,
                    fetched_at=fetched_at,
                )
            )
        if talent is not None:
            talent_label = (
                f"Seuil Talent salarié qualifié pour {annual_gross:.2f} € brut/an : "
                f"{talent.amount:.0f} €/an requis ({_yn(meets_talent)})"
            )
            facts.append(
                ToolFact(
                    id="salary:threshold:talent",
                    label=talent_label,
                    value=f"{talent.amount:.0f} €/an",
                    source_name=talent.source_name,
                    source_url=talent.source_url,
                    fetched_at=fetched_at,
                )
            )
        if blue_card is not None:
            blue_label = (
                f"Seuil Carte bleue UE pour {annual_gross:.2f} € brut/an : "
                f"{blue_card.amount:.0f} €/an requis ({_yn(meets_blue_card)})"
            )
            facts.append(
                ToolFact(
                    id="salary:threshold:blue_card",
                    label=blue_label,
                    value=f"{blue_card.amount:.0f} €/an",
                    source_name=blue_card.source_name,
                    source_url=blue_card.source_url,
                    fetched_at=fetched_at,
                )
            )
        return ToolOutput(
            tool_name="compute_salary_thresholds",
            card=card,
            facts=tuple(facts),
            source_name=PUBLICODES_SOURCE_NAME,
            source_url=PUBLICODES_SOURCE_URL,
            fetched_at=fetched_at,
        )

    def _execute_reference(self, params: SalaryThresholdInput) -> ToolOutput | None:
        """Reference mode (no user amount): the live SMIC from URSSAF Publicodes paired with
        the sourced permit thresholds that apply under `regime_id`, so a « quel est le
        salaire minimum ? » question gets grounded live figures. Fails closed (None) when
        Publicodes is unreachable; threshold rules still cite their own sourced rule."""
        cache_key = "reference:smic"

        def _fetch(now: datetime) -> dict[str, Any]:
            values = self.client.evaluate_smic_reference()
            return {**values, "fetched_at": now.date().isoformat()}

        data = self._executor.run(cache_key, _fetch)
        if data is None:
            return None

        smic_monthly = float(data["smic_monthly_gross_eur"])
        smic_hourly_raw = data.get("smic_hourly_gross_eur")
        smic_hourly = float(smic_hourly_raw) if smic_hourly_raw is not None else None
        fetched_at = str(data["fetched_at"])
        regime = get_regime(params.regime_id)
        t = self.thresholds
        rece = t.rece_monthly_gross if t is not None else None
        talent = t.talent_annual_gross if t is not None else None
        blue_card = t.blue_card_annual_gross if t is not None else None

        thresholds_card: dict[str, Any] = {
            "smic_salarie": {
                "required_monthly_eur": smic_monthly,
                "meets": None,
                "applicable": True,
            },
        }
        if rece is not None:
            thresholds_card["rece_master_exemption"] = {
                "required_monthly_eur": rece.amount,
                "meets": None,
                "applicable": _is_threshold_applicable("rece_master_exemption", regime),
            }
        if talent is not None:
            thresholds_card["talent_salarie_qualifie"] = {
                "required_annual_eur": talent.amount,
                "meets": None,
                "applicable": _is_threshold_applicable("talent_salarie_qualifie", regime),
            }
        if blue_card is not None:
            thresholds_card["carte_bleue_europeenne"] = {
                "required_annual_eur": blue_card.amount,
                "meets": None,
                "applicable": _is_threshold_applicable("carte_bleue_europeenne", regime),
            }

        card: dict[str, Any] = {
            "tool": "compute_salary_thresholds",
            "mode": "reference",
            "regime_id": regime.id,
            "gross_amount_eur": None,
            "smic_monthly_gross_eur": smic_monthly,
            "smic_hourly_gross_eur": smic_hourly,
            "cadre": params.cadre,
            "thresholds": thresholds_card,
            "source_name": PUBLICODES_SOURCE_NAME,
            "source_url": PUBLICODES_SOURCE_URL,
            "fetched_at": fetched_at,
        }

        facts: list[ToolFact] = [
            ToolFact(
                id="salary:smic:reference",
                label="SMIC mensuel brut en vigueur (Publicodes)",
                value=f"{smic_monthly:.2f} €/mois",
                source_name=PUBLICODES_SOURCE_NAME,
                source_url=PUBLICODES_SOURCE_URL,
                fetched_at=fetched_at,
            )
        ]
        if smic_hourly is not None:
            facts.append(
                ToolFact(
                    id="salary:smic:hourly",
                    label="SMIC horaire brut en vigueur (Publicodes)",
                    value=f"{smic_hourly:.2f} €/heure",
                    source_name=PUBLICODES_SOURCE_NAME,
                    source_url=PUBLICODES_SOURCE_URL,
                    fetched_at=fetched_at,
                )
            )
        summary = [f"SMIC={smic_monthly:.2f} €/mois"]
        # Only the thresholds applicable under the regime are exposed as citable facts;
        # each cites its own sourced rule (Service-Public fact sheet), never Publicodes.
        if rece is not None and _is_threshold_applicable("rece_master_exemption", regime):
            facts.append(
                ToolFact(
                    id="salary:threshold:reference:rece",
                    label="Seuil mensuel brut requis (RECE / dispense master)",
                    value=f"{rece.amount:.2f} €/mois",
                    source_name=rece.source_name,
                    source_url=rece.source_url,
                    fetched_at=fetched_at,
                )
            )
            summary.append(f"RECE/dispense={rece.amount:.2f} €/mois")
        if talent is not None and _is_threshold_applicable("talent_salarie_qualifie", regime):
            facts.append(
                ToolFact(
                    id="salary:threshold:reference:talent",
                    label="Seuil annuel brut requis (Talent salarié qualifié)",
                    value=f"{talent.amount:.0f} €/an",
                    source_name=talent.source_name,
                    source_url=talent.source_url,
                    fetched_at=fetched_at,
                )
            )
            summary.append(f"Talent={talent.amount:.0f} €/an")
        if blue_card is not None and _is_threshold_applicable("carte_bleue_europeenne", regime):
            facts.append(
                ToolFact(
                    id="salary:threshold:reference:blue_card",
                    label="Seuil annuel brut requis (Carte bleue européenne)",
                    value=f"{blue_card.amount:.0f} €/an",
                    source_name=blue_card.source_name,
                    source_url=blue_card.source_url,
                    fetched_at=fetched_at,
                )
            )
            summary.append(f"Carte bleue UE={blue_card.amount:.0f} €/an")
        card["threshold_summary"] = ", ".join(summary)
        return ToolOutput(
            tool_name="compute_salary_thresholds",
            card=card,
            facts=tuple(facts),
            source_name=PUBLICODES_SOURCE_NAME,
            source_url=PUBLICODES_SOURCE_URL,
            fetched_at=fetched_at,
        )
