"""DINUM API Recherche d'Entreprises lookup tool (D-029).

Calls the zero-auth open-data endpoint (`GET https://recherche-entreprises.api.gouv.fr/search`)
to verify an employer's SIREN active status, Jeune Entreprise Innovante (JEI) flag, NAF code,
and collective bargaining agreement IDs (IDCC). Strictly projects allowlisted fields and
sanitizes all strings to prevent indirect prompt injection.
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

ENTREPRISES_BASE_URL = "https://recherche-entreprises.api.gouv.fr"
ENTREPRISES_SOURCE_NAME = "DINUM API Recherche d'Entreprises (INSEE Sirene)"
ANNUAIRE_ENTREPRISE_URL = "https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}"
EMPLOYER_CACHE_TTL = timedelta(days=7)
_DIGITS_RE = re.compile(r"^\d{9}(\d{5})?$")


class EmployerLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=2, max_length=120)


class EntreprisesClient:
    """Thin `httpx2` client for `https://recherche-entreprises.api.gouv.fr`."""

    def __init__(
        self,
        base_url: str = ENTREPRISES_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http: httpx2.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._http = http

    def search_one(self, query: str) -> dict[str, Any] | None:
        client = self._http or httpx2.Client(base_url=self._base_url, timeout=self._timeout_s)
        try:
            response = client.get("/search", params={"q": query, "per_page": 1})
            response.raise_for_status()
            body = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            raise ToolError(f"recherche-entreprises failed: {type(exc).__name__}") from exc
        finally:
            if self._http is None:
                client.close()

        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list) or not results:
            return None
        top = results[0]
        if not isinstance(top, dict):
            return None
        siren = clean_text(top.get("siren"), max_len=16)
        if not re.fullmatch(r"\d{9}", siren):
            return None
        raw_complements = top.get("complements")
        complements: dict[str, Any] = raw_complements if isinstance(raw_complements, dict) else {}
        raw_siege = top.get("siege")
        siege: dict[str, Any] = raw_siege if isinstance(raw_siege, dict) else {}
        raw_idccs = siege.get("liste_idcc") or complements.get("liste_idcc") or []
        idccs = sorted(
            {
                clean_text(code, max_len=10)
                for code in raw_idccs
                if isinstance(code, (str, int)) and re.fullmatch(r"\d{1,5}", str(code).strip())
            }
        )
        etat = clean_text(top.get("etat_administratif"), max_len=4).upper()
        return {
            "siren": siren,
            "nom_complet": clean_text(top.get("nom_complet"), max_len=140),
            "etat_administratif": etat or "?",
            "is_active": etat == "A",
            "naf_code": clean_text(top.get("activite_principale"), max_len=16) or None,
            "is_jei": bool(complements.get("est_jei", False)),
            "is_ess": bool(complements.get("est_ess", False)),
            "idcc_list": idccs,
            "tranche_effectif": clean_text(top.get("tranche_effectif_salarie"), max_len=16) or None,
            "siege_commune": clean_text(siege.get("libelle_commune"), max_len=80) or None,
            "source_url": ANNUAIRE_ENTREPRISE_URL.format(siren=siren),
        }


def _normalise_query(raw: str) -> str:
    cleaned = clean_text(raw, max_len=120)
    compact = re.sub(r"\s+", "", cleaned)
    if _DIGITS_RE.match(compact):
        return compact[:9]  # SIREN canonical key
    return cleaned


@dataclass
class EmployerLookupTool:
    """Cached, circuit-broken employer SIREN/JEI/IDCC lookup tool."""

    client: EntreprisesClient = field(default_factory=EntreprisesClient)
    cache: ToolCacheStore | None = None
    ttl: timedelta = EMPLOYER_CACHE_TTL
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = lambda: __import__("time").monotonic()
    _executor: CachedExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._executor = CachedExecutor(
            tool_name="lookup_employer",
            ttl=self.ttl,
            cache=self.cache,
            now_fn=self.now_fn,
            monotonic_fn=self.monotonic_fn,
        )

    def execute(self, params: EmployerLookupInput) -> ToolOutput | None:
        normalised = _normalise_query(params.query)
        if len(normalised) < 2:
            return None
        cache_key = f"q:{normalised.lower()}"

        def _fetch(now: datetime) -> dict[str, Any] | None:
            record = self.client.search_one(normalised)
            if record is None:
                # HTTP 200 with no matching record: a valid negative lookup, cached like
                # any other result. A transport/HTTP/JSON error raises `ToolError`
                # instead, so an outage never masquerades as "not in Sirene".
                return {
                    "found": False,
                    "query": normalised,
                    "siren": normalised if len(normalised) == 9 and normalised.isdigit() else None,
                    "fetched_at": now.date().isoformat(),
                }
            return {**record, "found": True, "fetched_at": now.date().isoformat()}

        data = self._executor.run(cache_key, _fetch)
        if data is None:
            # `None` only on a too-short query, a `ToolError` (HTTP/transport/JSON) or an
            # open breaker: a genuine outage, surfaced as `unavailable` downstream.
            return None

        if data.get("found") is False:
            # Valid HTTP 200, no SIRENE match: no facts to cite, and the registry search
            # URL (not a company fiche) is the only linkable source.
            card = {
                "tool": "lookup_employer",
                "found": False,
                "query": data["query"],
                "source_url": ENTREPRISES_BASE_URL,
                "source_name": ENTREPRISES_SOURCE_NAME,
                "fetched_at": data["fetched_at"],
            }
            if data.get("siren") is not None:
                card["siren"] = data["siren"]
            return ToolOutput(
                tool_name="lookup_employer",
                card=card,
                facts=(),
                source_name=ENTREPRISES_SOURCE_NAME,
                source_url=ENTREPRISES_BASE_URL,
                fetched_at=str(data["fetched_at"]),
            )

        siren = str(data["siren"])
        source_url = str(data["source_url"])
        fetched_at = str(data["fetched_at"])
        idcc_str = ", ".join(data["idcc_list"]) if data["idcc_list"] else "non renseigné"
        card = {
            "tool": "lookup_employer",
            "found": True,
            **data,
            "source_name": ENTREPRISES_SOURCE_NAME,
        }
        facts = (
            ToolFact(
                id=f"employer:{siren}:status",
                label=f"Entreprise SIREN {siren} ({data['nom_complet']})",
                value=(
                    f"statut={'active' if data['is_active'] else 'cessée'}, "
                    f"JEI={'oui' if data['is_jei'] else 'non'}, "
                    f"IDCC={idcc_str}"
                ),
                source_name=ENTREPRISES_SOURCE_NAME,
                source_url=source_url,
                fetched_at=fetched_at,
            ),
        )
        return ToolOutput(
            tool_name="lookup_employer",
            card=card,
            facts=facts,
            source_name=ENTREPRISES_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )
