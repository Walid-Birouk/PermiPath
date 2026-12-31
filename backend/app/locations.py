"""`GET /locations`: French commune autocomplete backed by DINUM API Géo.

Proxies `geo.api.gouv.fr/communes` so the frontend city/postal-code picker never makes direct
third-party calls. Pure location types and matching live in `rag.locations`; shared runtime
factories live in `app.runtime` (re-exported here for backwards compatibility).
"""

from functools import cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.runtime import api_engine, get_location_searcher
from ingestion.annuaire.client import COMMUNE_CODE_RE, AnnuaireClient
from rag.local_office import (
    LocalOfficeLookup,
    LocalOfficeTool,
    PostgresOfficeCache,
    office_to_dict,
)
from rag.locations import (
    DEPARTMENT_TO_REGION,
    LocationSearcher,
    ResolvedLocation,
    match_region_in_text,
    resolve_location_text,
)

__all__ = [
    "DEPARTMENT_TO_REGION",
    "CommuneOut",
    "LocationSearcher",
    "ResolvedLocation",
    "get_location_office",
    "get_location_searcher",
    "get_office_lookup",
    "match_region_in_text",
    "resolve_location_text",
    "router",
    "search_locations",
]

router = APIRouter()


class CommuneOut(BaseModel):
    code: str
    name: str
    department: str
    postal_codes: list[str]
    region_code: str | None = None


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
