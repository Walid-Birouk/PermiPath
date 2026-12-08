"""Shared runtime primitives for read-only public API tools (D-029).

Enforces the `ai-engineering-workbook` tool and security invariants:
- Pure read-only execution with strict Pydantic input validation (`extra="forbid"`).
- Quarantine & sanitization of all external payloads (`clean_text`, `safe_url` domain allowlist).
- Two-tier TTL cache (bounded in-memory dict + Postgres `tool_cache` surviving serverless starts).
- Dedicated per-tool circuit breaker and graceful degradation to `None` so upstream outages never
  fail `/ask`.
"""

import logging
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlparse

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from db.models import ToolCache

log = logging.getLogger(__name__)

# 5s keeps DINUM Recherche d'Entreprises lookups reliable under peak latency
# without tripping the per-tool circuit breaker on slow-but-successful calls.
DEFAULT_TIMEOUT_S = 5.0
DEFAULT_MEM_CACHE_MAX = 512
ALLOWED_OFFICIAL_SUFFIXES: tuple[str, ...] = (
    ".gouv.fr",
    ".urssaf.fr",
    ".francecompetences.fr",
    ".europa.eu",
    ".service-public.fr",
    "service-public.fr",
    "legifrance.gouv.fr",
    "data.gouv.fr",
)


class ToolError(Exception):
    """Raised internally by a public API client on network, HTTP, or payload errors."""


@dataclass(frozen=True)
class ToolFact:
    """One quarantined, schema-projected fact eligible for `T1..Tn` citation in prose."""

    id: str
    label: str
    value: str
    source_name: str
    source_url: str
    fetched_at: str

    def render(self) -> str:
        return (
            f"{self.label}: {self.value} (source: {self.source_name}, checked: {self.fetched_at})"
        )


@dataclass(frozen=True)
class ToolOutput:
    """Dual-channel output: typed UI card (Channel 1) + quarantined facts (Channel 2)."""

    tool_name: str
    card: dict[str, Any]
    facts: tuple[ToolFact, ...]
    source_name: str
    source_url: str
    fetched_at: str


def clean_text(raw: Any, max_len: int = 200) -> str:
    """Sanitize untrusted external API strings before returning or entering prompt context.

    Strips Unicode control/format chars (`Cc`, `Cf`), removes `<`/`>` tag characters to block XML
    delimiter breakout, collapses whitespace, and truncates to `max_len`.
    """
    if raw is None:
        return ""
    text = unicodedata.normalize("NFKC", str(raw))
    cleaned = "".join(
        ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf") and ch not in "<>"
    )
    collapsed = " ".join(cleaned.split())
    return collapsed[:max_len]


def safe_url(
    raw: Any,
    allowed_suffixes: tuple[str, ...] = ALLOWED_OFFICIAL_SUFFIXES,
) -> str | None:
    """Allow only `https://` URLs whose host matches the official domain allowlist.

    A suffix matches only at a label boundary: the host equals the suffix or ends with
    `"." + suffix`. A plain `endswith` would accept lookalike hosts such as
    `evil-service-public.fr` or `xlegifrance.gouv.fr`.
    """
    if not raw or not isinstance(raw, str):
        return None
    candidate = clean_text(raw, max_len=500)
    parsed = urlparse(candidate)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if any(host == s.lstrip(".") or host.endswith(f".{s.lstrip('.')}") for s in allowed_suffixes):
        return candidate
    return None


class ToolCacheStore(Protocol):
    def get(self, tool_name: str, cache_key: str, now: datetime) -> dict[str, Any] | None: ...

    def put(
        self,
        tool_name: str,
        cache_key: str,
        payload: dict[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> None: ...


class PostgresToolCache:
    """Postgres-backed TTL cache using `tool_cache` (public reference keys only, zero PII)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, tool_name: str, cache_key: str, now: datetime) -> dict[str, Any] | None:
        query = select(ToolCache).where(
            ToolCache.tool_name == tool_name,
            ToolCache.cache_key == cache_key,
            ToolCache.expires_at > now,
        )
        with Session(self._engine) as session:
            row = session.execute(query).scalar_one_or_none()
        if row is None or not isinstance(row.payload, dict):
            return None
        return dict(row.payload)

    def put(
        self,
        tool_name: str,
        cache_key: str,
        payload: dict[str, Any],
        now: datetime,
        expires_at: datetime,
    ) -> None:
        stmt = pg_insert(ToolCache).values(
            tool_name=tool_name,
            cache_key=cache_key,
            payload=payload,
            fetched_at=now,
            expires_at=expires_at,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[ToolCache.tool_name, ToolCache.cache_key],
            set_={"payload": payload, "fetched_at": now, "expires_at": expires_at},
        )
        with Session(self._engine) as session, session.begin():
            session.execute(stmt)


class ToolBreaker:
    """Thread-safe consecutive-failure circuit breaker for an external public API."""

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
class CachedExecutor:
    """Two-tier cached, circuit-broken executor shared by read-only external API tools."""

    tool_name: str
    ttl: timedelta
    cache: ToolCacheStore | None = None
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = time.monotonic
    failure_threshold: int = 5
    recovery_s: float = 60.0
    mem_max: int = DEFAULT_MEM_CACHE_MAX
    _mem: dict[str, tuple[datetime, dict[str, Any]]] = field(default_factory=dict, init=False)
    _mem_lock: threading.Lock = field(default_factory=threading.Lock, init=False)
    _breaker: ToolBreaker = field(init=False)

    def __post_init__(self) -> None:
        self._breaker = ToolBreaker(
            failure_threshold=self.failure_threshold,
            recovery_s=self.recovery_s,
            clock=self.monotonic_fn,
        )

    def run(
        self, cache_key: str, fetch: Callable[[datetime], dict[str, Any] | None]
    ) -> dict[str, Any] | None:
        now = self.now_fn()
        with self._mem_lock:
            hit = self._mem.get(cache_key)
            if hit is not None and hit[0] > now:
                return dict(hit[1])

        if self.cache is not None:
            try:
                db_hit = self.cache.get(self.tool_name, cache_key, now)
            except Exception as exc:
                log.warning("%s cache read failed: %s", self.tool_name, type(exc).__name__)
                db_hit = None
            if db_hit is not None:
                self._store_mem(cache_key, now + self.ttl, db_hit)
                return dict(db_hit)

        if self._breaker.is_open():
            return None

        try:
            payload = fetch(now)
        except ToolError as exc:
            self._breaker.record_failure()
            log.warning("%s upstream failed: %s", self.tool_name, type(exc).__name__)
            return None

        self._breaker.record_success()
        if payload is None:
            return None

        expires_at = now + self.ttl
        self._store_mem(cache_key, expires_at, payload)
        if self.cache is not None:
            try:
                self.cache.put(self.tool_name, cache_key, payload, now, expires_at)
            except Exception as exc:
                log.warning("%s cache write failed: %s", self.tool_name, type(exc).__name__)
        return dict(payload)

    def _store_mem(self, key: str, expires_at: datetime, payload: dict[str, Any]) -> None:
        with self._mem_lock:
            if len(self._mem) >= self.mem_max and key not in self._mem:
                oldest = next(iter(self._mem))
                self._mem.pop(oldest, None)
            self._mem[key] = (expires_at, dict(payload))
