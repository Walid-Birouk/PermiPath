"""MESR Open Data & RNCP diploma accreditation lookup tool (D-029).

Calls the zero-auth MESR Explore API v2.1 (`data.enseignementsup-recherche.gouv.fr`) to check
whether a French higher-education diploma or programme matches an accredited national diploma
(Master, Diplôme d'ingénieur / CTI, Licence professionnelle), and surfaces the CESEDA D422-13
eligibility indicator for RECE and Talent - salarié qualifié.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
from pydantic import BaseModel, ConfigDict, Field

from tools.runtime import (
    DEFAULT_TIMEOUT_S,
    CachedExecutor,
    ToolCacheStore,
    ToolError,
    ToolFact,
    ToolOutput,
    clean_text,
)

MESR_BASE_URL = "https://data.enseignementsup-recherche.gouv.fr"
MESR_DATASET = "fr-esr-principaux-diplomes-et-formations-prepares-etablissements-publics"
MESR_SOURCE_NAME = "MESR Open Data (Diplômes accrédités)"
MESR_SOURCE_URL = (
    "https://data.enseignementsup-recherche.gouv.fr/explore/dataset/"
    "fr-esr-principaux-diplomes-et-formations-prepares-etablissements-publics/"
)
RNCP_SHEET_URL = "https://www.francecompetences.fr/recherche/rncp/{code}/"
DIPLOMA_CACHE_TTL = timedelta(days=30)

_RNCP_RE = re.compile(r"^(?:RNCP)?(\d{4,6})$", re.IGNORECASE)
_RECE_ELIGIBLE_TYPES = ("master", "licence professionnelle", "diplôme d'ingénieur", "ingénieur")


class DiplomaLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=2, max_length=140)


class MesrDiplomaClient:
    """Thin `httpx2` client for the zero-auth MESR OpenDataSoft Explore v2.1 API."""

    def __init__(
        self,
        base_url: str = MESR_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http: httpx2.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._http = http

    def search_diploma(self, query: str) -> dict[str, Any] | None:
        client = self._http or httpx2.Client(base_url=self._base_url, timeout=self._timeout_s)
        safe_q = clean_text(query, max_len=120).replace('"', " ")
        try:
            response = client.get(
                f"/api/explore/v2.1/catalog/datasets/{MESR_DATASET}/records",
                params={"where": f'search("{safe_q}")', "limit": 3},
            )
            response.raise_for_status()
            body = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            raise ToolError(f"mesr diploma lookup failed: {type(exc).__name__}") from exc
        finally:
            if self._http is None:
                client.close()

        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list) or not results:
            return None
        top = results[0]
        if not isinstance(top, dict):
            return None
        diploma_label = clean_text(top.get("diplome_lib") or top.get("libelle_intitule_1"), 160)
        degree_type = clean_text(top.get("typ_diplome_lib") or top.get("diplome_rgp"), 80)
        institution = clean_text(top.get("etablissement_lib") or top.get("uo_lib"), 140)
        level = clean_text(top.get("niveau_lib") or top.get("cursus_lmd"), 40)
        if not diploma_label:
            return None
        lower_type = f"{degree_type} {diploma_label}".lower()
        confers_master_or_rece = any(marker in lower_type for marker in _RECE_ELIGIBLE_TYPES)
        return {
            "kind": "mesr_diploma",
            "diploma_label": diploma_label,
            "degree_type": degree_type or None,
            "institution": institution or None,
            "level": level or None,
            "rece_d422_13_match": confers_master_or_rece,
            "source_url": MESR_SOURCE_URL,
        }


@dataclass
class DiplomaLookupTool:
    """Cached, circuit-broken MESR diploma & RNCP code eligibility helper."""

    client: MesrDiplomaClient = field(default_factory=MesrDiplomaClient)
    cache: ToolCacheStore | None = None
    ttl: timedelta = DIPLOMA_CACHE_TTL
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = lambda: __import__("time").monotonic()
    _executor: CachedExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._executor = CachedExecutor(
            tool_name="lookup_diploma_rncp",
            ttl=self.ttl,
            cache=self.cache,
            now_fn=self.now_fn,
            monotonic_fn=self.monotonic_fn,
        )

    def execute(self, params: DiplomaLookupInput) -> ToolOutput | None:
        cleaned = clean_text(params.query, max_len=140)
        if len(cleaned) < 2:
            return None
        now = self.now_fn()
        fetched_at = now.date().isoformat()

        # Direct RNCP code (e.g. "RNCP34091" or "34091"): deterministic France Compétences link
        # + D422-13 warning without requiring a third-party scraper.
        rncp_match = _RNCP_RE.match(cleaned.replace(" ", ""))
        if rncp_match:
            code = rncp_match.group(1)
            url = RNCP_SHEET_URL.format(code=code)
            card: dict[str, Any] = {
                "tool": "lookup_diploma_rncp",
                "kind": "rncp_code",
                "rncp_code": f"RNCP{code}",
                "d422_13_note": (
                    "Un titre RNCP de niveau 7 seul n'ouvre droit à la carte RECE (CESEDA D422-13) "
                    "que s'il confère le grade de master ou bénéficie du label CGE."
                ),
                "source_name": "France Compétences (RNCP)",
                "source_url": url,
                "fetched_at": fetched_at,
            }
            facts = (
                ToolFact(
                    id=f"diploma:RNCP{code}",
                    label=f"Fiche RNCP{code} (France Compétences)",
                    value=(
                        "vérifier sur la fiche officielle si le titre confère le grade de master "
                        "ou le label CGE (exigé par CESEDA D422-13 pour RECE)"
                    ),
                    source_name="France Compétences (RNCP)",
                    source_url=url,
                    fetched_at=fetched_at,
                ),
            )
            return ToolOutput(
                tool_name="lookup_diploma_rncp",
                card=card,
                facts=facts,
                source_name="France Compétences (RNCP)",
                source_url=url,
                fetched_at=fetched_at,
            )

        cache_key = f"mesr:{cleaned.lower()}"

        def _fetch(ts: datetime) -> dict[str, Any] | None:
            record = self.client.search_diploma(cleaned)
            if record is None:
                return None
            return {**record, "fetched_at": ts.date().isoformat()}

        data = self._executor.run(cache_key, _fetch)
        if data is None:
            return None

        source_url = str(data["source_url"])
        ts_str = str(data["fetched_at"])
        card = {"tool": "lookup_diploma_rncp", **data, "source_name": MESR_SOURCE_NAME}
        facts = (
            ToolFact(
                id="diploma:mesr_match",
                label=f"Diplôme MESR : {data['diploma_label']}",
                value=(
                    f"type={data['degree_type'] or 'n/a'}, "
                    f"établissement={data['institution'] or 'n/a'}, "
                    f"éligible_D422_13={'oui' if data['rece_d422_13_match'] else 'à vérifier'}"
                ),
                source_name=MESR_SOURCE_NAME,
                source_url=source_url,
                fetched_at=ts_str,
            ),
        )
        return ToolOutput(
            tool_name="lookup_diploma_rncp",
            card=card,
            facts=facts,
            source_name=MESR_SOURCE_NAME,
            source_url=source_url,
            fetched_at=ts_str,
        )
