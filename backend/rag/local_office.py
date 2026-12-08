"""Read-only local prefecture lookup tool backed by DINUM API Géo + API Annuaire.

Provides a deterministic, cached, fault-isolated lookup (`LocalOfficeLookup`) for `rag.graph`.
External failures open a dedicated circuit breaker and degrade gracefully to `None` so an
upstream DINUM outage never fails `/ask`.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from db.models import OfficeCache
from ingestion.annuaire.client import (
    COMMUNE_CODE_RE,
    AnnuaireClient,
    AnnuaireError,
    LocalOffice,
    OfficeFallback,
    OfficeType,
)

log = logging.getLogger(__name__)

CACHE_TTL = timedelta(days=7)
_MEM_CACHE_MAX = 512


class LocalOfficeLookup(Protocol):
    def lookup(self, commune_code: str) -> LocalOffice | None: ...


class OfficeCacheStore(Protocol):
    def get(self, commune_code: str, now: datetime) -> LocalOffice | None: ...

    def put(self, office: LocalOffice, now: datetime, expires_at: datetime) -> None: ...


def office_to_dict(office: LocalOffice) -> dict[str, Any]:
    return {
        "commune_code": office.commune_code,
        "commune_name": office.commune_name,
        "department": office.department,
        "office_id": office.office_id,
        "office_name": office.office_name,
        "office_type": office.office_type,
        "address": office.address,
        "opening_hours": list(office.opening_hours),
        "opening_hours_note": office.opening_hours_note,
        "phone": office.phone,
        "website_url": office.website_url,
        "appointment_url": office.appointment_url,
        "contact_form_url": office.contact_form_url,
        "service_public_url": office.service_public_url,
        "source_updated_at": office.source_updated_at,
        "fetched_at": office.fetched_at,
        "fallback_prefecture": (
            {
                "name": office.fallback_prefecture.name,
                "service_public_url": office.fallback_prefecture.service_public_url,
            }
            if office.fallback_prefecture
            else None
        ),
    }


def _office_type(value: Any) -> OfficeType:
    if value in ("prefecture", "sous_prefecture", "prefecture_police"):
        t: Literal["prefecture", "sous_prefecture", "prefecture_police"] = value
        return t
    return "prefecture"


def office_from_dict(data: dict[str, Any]) -> LocalOffice | None:
    try:
        fb_raw = data.get("fallback_prefecture")
        fallback = (
            OfficeFallback(
                name=str(fb_raw["name"]),
                service_public_url=str(fb_raw["service_public_url"]),
            )
            if isinstance(fb_raw, dict) and fb_raw.get("name") and fb_raw.get("service_public_url")
            else None
        )
        return LocalOffice(
            commune_code=str(data["commune_code"]),
            commune_name=str(data["commune_name"]),
            department=str(data["department"]),
            office_id=str(data["office_id"]),
            office_name=str(data["office_name"]),
            office_type=_office_type(data.get("office_type")),
            address=data.get("address"),
            opening_hours=tuple(str(h) for h in (data.get("opening_hours") or ())),
            opening_hours_note=data.get("opening_hours_note"),
            phone=data.get("phone"),
            website_url=data.get("website_url"),
            appointment_url=data.get("appointment_url"),
            contact_form_url=data.get("contact_form_url"),
            service_public_url=str(data["service_public_url"]),
            source_updated_at=data.get("source_updated_at"),
            fetched_at=str(data["fetched_at"]),
            fallback_prefecture=fallback,
        )
    except (KeyError, TypeError, ValueError):
        return None


class PostgresOfficeCache:
    """Postgres-backed TTL cache using `office_cache` (survives serverless cold starts)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, commune_code: str, now: datetime) -> LocalOffice | None:
        query = select(OfficeCache).where(
            OfficeCache.commune_code == commune_code,
            OfficeCache.expires_at > now,
        )
        with Session(self._engine) as session:
            row = session.execute(query).scalar_one_or_none()
        if row is None or not isinstance(row.payload, dict):
            return None
        return office_from_dict(row.payload)

    def put(self, office: LocalOffice, now: datetime, expires_at: datetime) -> None:
        payload = office_to_dict(office)
        stmt = pg_insert(OfficeCache).values(
            commune_code=office.commune_code,
            payload=payload,
            fetched_at=now,
            expires_at=expires_at,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[OfficeCache.commune_code],
            set_={
                "payload": payload,
                "fetched_at": now,
                "expires_at": expires_at,
            },
        )
        with Session(self._engine) as session, session.begin():
            session.execute(stmt)


class _Breaker:
    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._recovery_s = recovery_s
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_until = 0.0

    def is_open(self) -> bool:
        with self._lock:
            return self._clock() < self._opened_until

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_until = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._threshold:
                self._opened_until = self._clock() + self._recovery_s


@dataclass
class LocalOfficeTool:
    """Cached, circuit-broken local prefecture lookup for `rag.graph`."""

    client: AnnuaireClient
    cache: OfficeCacheStore | None = None
    ttl: timedelta = CACHE_TTL
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = time.monotonic
    failure_threshold: int = 5
    recovery_s: float = 60.0
    _mem: dict[str, tuple[datetime, LocalOffice]] = field(default_factory=dict, init=False)
    _mem_lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _breaker: _Breaker = field(init=False)

    def __post_init__(self) -> None:
        self._breaker = _Breaker(
            failure_threshold=self.failure_threshold,
            recovery_s=self.recovery_s,
            clock=self.monotonic_fn,
        )

    def lookup(self, commune_code: str) -> LocalOffice | None:
        code = commune_code.strip().upper()
        if not COMMUNE_CODE_RE.match(code):
            return None
        now = self.now_fn()

        with self._mem_lock:
            cached_mem = self._mem.get(code)
            if cached_mem is not None and cached_mem[0] > now:
                return cached_mem[1]

        if self.cache is not None:
            try:
                cached_db = self.cache.get(code, now)
            except Exception as exc:
                log.warning("office_cache read failed: %s", type(exc).__name__)
                cached_db = None
            if cached_db is not None:
                self._store_mem(code, now + self.ttl, cached_db)
                return cached_db

        if self._breaker.is_open():
            return None

        try:
            office = self.client.resolve_local_office(code, fetched_at=now.date().isoformat())
        except AnnuaireError as exc:
            self._breaker.record_failure()
            log.warning("annuaire lookup failed: %s", type(exc).__name__)
            return None

        self._breaker.record_success()
        if office is None:
            return None

        expires_at = now + self.ttl
        self._store_mem(code, expires_at, office)
        if self.cache is not None:
            try:
                self.cache.put(office, now, expires_at)
            except Exception as exc:
                log.warning("office_cache write failed: %s", type(exc).__name__)
        return office

    def _store_mem(self, code: str, expires_at: datetime, office: LocalOffice) -> None:
        with self._mem_lock:
            if len(self._mem) >= _MEM_CACHE_MAX and code not in self._mem:
                self._mem.pop(next(iter(self._mem)))
            self._mem[code] = (expires_at, office)
