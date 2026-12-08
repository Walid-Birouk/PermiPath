"""URSSAF Mon-Entreprise Publicodes salary & permit-threshold verification tool (D-029).

Calls the zero-auth URSSAF Publicodes REST API (`POST https://mon-entreprise.urssaf.fr/api/v1/evaluate`)
to retrieve the live statutory SMIC and compute exact gross-to-net salary, then compares the offer
deterministically against verified residence-permit salary thresholds.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field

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

# Verified regulatory floors (sources/rules.yaml & F16922 / F17319); callers may inject live DB
# rules overrides at construction time.
DEFAULT_RECE_MONTHLY_GROSS = 2846.02
DEFAULT_TALENT_ANNUAL_GROSS = 39582.0
DEFAULT_BLUE_CARD_ANNUAL_GROSS = 59373.0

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


class SalaryThresholdInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    gross_amount: float = Field(gt=0, le=5_000_000)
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

    def evaluate_salary(self, monthly_gross_eur: float, cadre: bool = False) -> dict[str, float]:
        situation: dict[str, Any] = {
            "salarié . contrat . salaire brut": f"{monthly_gross_eur:.2f} €/mois",
        }
        if cadre:
            situation["salarié . contrat . statut cadre"] = "oui"
        payload = {
            "expressions": ["SMIC", "salarié . rémunération . net . à payer avant impôt"],
            "situation": situation,
        }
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
        if not isinstance(evaluated, list) or len(evaluated) < 2:
            raise ToolError("publicodes returned malformed evaluate array")
        smic_val = _extract_number(evaluated[0])
        net_val = _extract_number(evaluated[1])
        if smic_val is None or net_val is None or smic_val <= 0 or net_val <= 0:
            raise ToolError("publicodes returned non-numeric salary values")
        return {
            "smic_monthly_gross_eur": round(smic_val, 2),
            "estimated_monthly_net_eur": round(net_val, 2),
        }


def _extract_number(entry: Any) -> float | None:
    if not isinstance(entry, dict):
        return None
    raw = entry.get("nodeValue")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


@dataclass
class SalaryThresholdTool:
    """Cached, circuit-broken deterministic salary & permit-threshold checker."""

    client: PublicodesClient = field(default_factory=PublicodesClient)
    cache: ToolCacheStore | None = None
    ttl: timedelta = SALARY_CACHE_TTL
    rece_monthly_gross: float = DEFAULT_RECE_MONTHLY_GROSS
    talent_annual_gross: float = DEFAULT_TALENT_ANNUAL_GROSS
    blue_card_annual_gross: float = DEFAULT_BLUE_CARD_ANNUAL_GROSS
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
        meets_smic = monthly_gross >= smic_monthly
        meets_rece = monthly_gross >= self.rece_monthly_gross
        meets_talent = annual_gross >= self.talent_annual_gross
        meets_blue_card = annual_gross >= self.blue_card_annual_gross

        card: dict[str, Any] = {
            "tool": "compute_salary_thresholds",
            "monthly_gross_eur": monthly_gross,
            "annual_gross_eur": annual_gross,
            "estimated_monthly_net_eur": net_monthly,
            "smic_monthly_gross_eur": smic_monthly,
            "cadre": params.cadre,
            "thresholds": {
                "smic_salarie": {
                    "required_monthly_eur": smic_monthly,
                    "meets": meets_smic,
                    "applicable": _is_threshold_applicable("smic_salarie", regime),
                },
                "rece_master_exemption": {
                    "required_monthly_eur": self.rece_monthly_gross,
                    "meets": meets_rece,
                    "applicable": _is_threshold_applicable("rece_master_exemption", regime),
                },
                "talent_salarie_qualifie": {
                    "required_annual_eur": self.talent_annual_gross,
                    "meets": meets_talent,
                    "applicable": _is_threshold_applicable("talent_salarie_qualifie", regime),
                },
                "carte_bleue_europeenne": {
                    "required_annual_eur": self.blue_card_annual_gross,
                    "meets": meets_blue_card,
                    "applicable": _is_threshold_applicable("carte_bleue_europeenne", regime),
                },
            },
            "source_name": PUBLICODES_SOURCE_NAME,
            "source_url": PUBLICODES_SOURCE_URL,
            "fetched_at": fetched_at,
        }

        def _yn(ok: bool) -> str:
            return "oui" if ok else "non"

        parts = [f"SMIC={_yn(meets_smic)}"]
        if _is_threshold_applicable("rece_master_exemption", regime):
            parts.append(f"RECE/dispense ({self.rece_monthly_gross:.2f} €/mois)={_yn(meets_rece)}")
        if _is_threshold_applicable("talent_salarie_qualifie", regime):
            parts.append(f"Talent ({self.talent_annual_gross:.0f} €/an)={_yn(meets_talent)}")
        if _is_threshold_applicable("carte_bleue_europeenne", regime):
            parts.append(
                f"Carte bleue UE ({self.blue_card_annual_gross:.0f} €/an)={_yn(meets_blue_card)}"
            )
        threshold_summary = ", ".join(parts)
        facts = (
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
            ToolFact(
                id="salary:thresholds",
                label=f"Comparaison seuils pour {annual_gross:.2f} € brut/an",
                value=threshold_summary,
                source_name=PUBLICODES_SOURCE_NAME,
                source_url=PUBLICODES_SOURCE_URL,
                fetched_at=fetched_at,
            ),
        )
        return ToolOutput(
            tool_name="compute_salary_thresholds",
            card=card,
            facts=facts,
            source_name=PUBLICODES_SOURCE_NAME,
            source_url=PUBLICODES_SOURCE_URL,
            fetched_at=fetched_at,
        )
