"""`GET /locations`: French commune autocomplete backed by DINUM API Géo.

Proxies `geo.api.gouv.fr/communes` so the frontend city/postal-code picker never makes direct
third-party calls. Results are cached in memory for 24 hours; upstream errors degrade gracefully
to an empty list.
"""

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ask import api_engine
from ingestion.annuaire.client import (
    COMMUNE_CODE_RE,
    FRENCH_REGIONS,
    REGION_CODE_RE,
    AnnuaireClient,
    AnnuaireError,
    Commune,
    _normalize_region_key,
)
from rag.local_office import (
    LocalOfficeLookup,
    LocalOfficeTool,
    PostgresOfficeCache,
    office_to_dict,
)

log = logging.getLogger(__name__)
router = APIRouter()

_AUTOCOMPLETE_TTL = timedelta(hours=24)
_CACHE_MAX = 512


class CommuneOut(BaseModel):
    code: str
    name: str
    department: str
    postal_codes: list[str]
    region_code: str | None = None


# INSEE department code (2 digits, or 2A/2B for Corsica) -> region code. Metropolitan France
# plus the five overseas departments.
DEPARTMENT_TO_REGION: dict[str, str] = {
    **{d: "84" for d in ("01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74")},
    **{d: "32" for d in ("02", "59", "60", "62", "80")},
    **{d: "44" for d in ("08", "10", "51", "52", "54", "55", "57", "67", "68", "88")},
    **{d: "28" for d in ("14", "27", "50", "61", "76")},
    **{d: "24" for d in ("18", "28", "36", "37", "41", "45")},
    **{d: "75" for d in ("16", "17", "19", "23", "24", "33", "40", "47", "64", "79", "86", "87")},
    **{d: "27" for d in ("21", "25", "39", "58", "70", "71", "89", "90")},
    **{d: "53" for d in ("22", "29", "35", "56")},
    **{d: "52" for d in ("44", "49", "53", "72", "85")},
    **{
        d: "76"
        for d in ("09", "11", "12", "30", "31", "32", "34", "46", "48", "65", "66", "81", "82")
    },
    **{d: "93" for d in ("04", "05", "06", "13", "83", "84")},
    "2A": "94",
    "2B": "94",
    **{d: "11" for d in ("75", "77", "78", "91", "92", "93", "94", "95")},
    "971": "01",
    "972": "02",
    "973": "03",
    "974": "04",
    "976": "06",
}


@dataclass(frozen=True)
class ResolvedLocation:
    """Deterministic resolution of a free-text location mention (zero LLM calls)."""

    commune_code: str | None
    department: str | None
    region_code: str | None
    region_name: str | None


class LocationSearcher:
    def __init__(self, client: AnnuaireClient) -> None:
        self._client = client
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[datetime, list[Commune]]] = {}

    def search(self, query: str, *, limit: int = 5) -> list[Commune]:
        key = f"{query.strip().lower()}:{limit}"
        now = datetime.now(UTC)
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None and hit[0] > now:
                return hit[1]
        try:
            communes = self._client.search_communes(query, limit=limit)
        except AnnuaireError as exc:
            log.warning("geo communes search failed: %s", type(exc).__name__)
            return []
        with self._lock:
            if len(self._cache) >= _CACHE_MAX and key not in self._cache:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (now + _AUTOCOMPLETE_TTL, communes)
        return communes


def match_region_in_text(text: str) -> tuple[str, str] | None:
    """Longest normalized region alias found in free text -> `(region_code, canonical_name)`.

    Deterministic fallback for the LLM extractor: pure dict lookup, no network, no model call.
    """
    normalized = _normalize_region_key(text)
    if not normalized:
        return None
    for key in sorted(FRENCH_REGIONS, key=len, reverse=True):
        if key in normalized:
            return FRENCH_REGIONS[key]
    return None


def resolve_location_text(query: str, searcher: LocationSearcher) -> ResolvedLocation | None:
    """Resolve a user-typed place name, postal code or region name to INSEE codes.

    Region names/aliases match `FRENCH_REGIONS` directly (commune stays unknown); otherwise the
    first API Géo commune hit wins and its `region_code` (or `DEPARTMENT_TO_REGION` fallback)
    is returned.
    """
    cleaned = (query or "").strip()
    if not cleaned:
        return None
    region_hit = FRENCH_REGIONS.get(_normalize_region_key(cleaned))
    if region_hit is not None:
        hit_code, hit_name = region_hit
        return ResolvedLocation(
            commune_code=None, department=None, region_code=hit_code, region_name=hit_name
        )
    communes = searcher.search(cleaned, limit=1)
    if not communes:
        return None
    commune = communes[0]
    region_code = commune.region_code or DEPARTMENT_TO_REGION.get(commune.department)
    region_name: str | None = None
    if region_code is not None:
        for code, canonical in FRENCH_REGIONS.values():
            if code == region_code:
                region_name = canonical
                break
    return ResolvedLocation(
        commune_code=commune.code,
        department=commune.department,
        region_code=region_code if region_code and REGION_CODE_RE.match(region_code) else None,
        region_name=region_name,
    )


@cache
def _default_searcher() -> LocationSearcher:
    return LocationSearcher(AnnuaireClient(timeout_s=2.0))


def get_location_searcher() -> LocationSearcher:
    return _default_searcher()


@cache
def _default_office_lookup() -> LocalOfficeTool:
    return LocalOfficeTool(AnnuaireClient(timeout_s=2.0), PostgresOfficeCache(api_engine()))


def get_office_lookup() -> LocalOfficeLookup:
    return _default_office_lookup()


@router.get("/locations", response_model=list[CommuneOut])
def search_locations(
    q: Annotated[str, Query(min_length=2, max_length=80, description="Postal code or city name")],
    searcher: Annotated[LocationSearcher, Depends(get_location_searcher)],
) -> list[CommuneOut]:
    communes = searcher.search(q, limit=5)
    return [
        CommuneOut(
            code=c.code,
            name=c.name,
            department=c.department,
            postal_codes=list(c.postal_codes),
            region_code=c.region_code,
        )
        for c in communes
    ]


@router.get("/locations/{commune_code}/office")
def get_location_office(
    commune_code: str,
    office_lookup: Annotated[LocalOfficeLookup, Depends(get_office_lookup)],
) -> dict[str, Any]:
    """Deterministic prefecture/sous-préfecture lookup (zero LLM or RAG tokens)."""
    code = commune_code.strip().upper()
    if not COMMUNE_CODE_RE.match(code):
        raise HTTPException(422, "invalid_commune_code")
    office = office_lookup.lookup(code)
    if office is None:
        raise HTTPException(404, "office_not_found")
    return office_to_dict(office)
