"""`GET /locations`: French commune autocomplete backed by DINUM API Géo.

Proxies `geo.api.gouv.fr/communes` so the frontend city/postal-code picker never makes direct
third-party calls. Results are cached in memory for 24 hours; upstream errors degrade gracefully
to an empty list.
"""

import logging
import threading
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.ask import api_engine
from ingestion.annuaire.client import COMMUNE_CODE_RE, AnnuaireClient, AnnuaireError, Commune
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
