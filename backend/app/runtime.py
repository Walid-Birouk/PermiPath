"""Shared API runtime infrastructure: DB engine, rate-limit guard, circuit breaker,
client IP resolution, query logging, location searcher, and unified RAG dependency factory.

Every route module (`app.ask`, `app.eligibility`, `app.feedback`, `app.locations`,
`app.usage`, `app.changelog`, `app.retention`, `app.main`) imports shared infrastructure
from here instead of `app.ask`, keeping the dependency graph strictly one-way.
"""

import hmac
import logging
import math
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal

from fastapi import Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import config as app_config
from app.limits import Admission, DatabaseGuard, Guard, Prices, QuotaReader, canonical_ip
from app.tracing import OFF, Tracing
from db.models import QueryLog
from db.session import make_engine
from ingestion.annuaire.client import AnnuaireClient
from rag.answer import ANSWER_MODEL, Answerer, DeepSeekAnswerer, MistralAnswerer
from rag.embeddings import MistralEmbedder
from rag.local_office import LocalOfficeTool, PostgresOfficeCache
from rag.locations import LocationSearcher
from rag.retrieval import HybridRetriever
from rag.rules import RulesTool
from rag.tracing import TracedEmbedder
from tools.employer import EmployerLookupTool
from tools.runtime import PostgresToolCache
from tools.salary import SalaryThresholdTool, load_salary_thresholds
from tools.tension import JobTensionTool, PostgresTensionStore

log = logging.getLogger(__name__)

_UNSET: Any = object()
"""Sentinel for factory overrides: distinct from None, which disables the component."""

QueryLogger = Callable[[dict[str, Any]], int | None]
"""Appends one `query_logs` row and returns its id (None when the write fails)."""

LogOutcome = Literal["ok", "refused", "rate_limited", "error"]


@dataclass(frozen=True)
class CoreRagDeps:
    """Shared RAG building blocks used by both `POST /ask` (`rag.graph.Deps`) and
    `POST /eligibility/check` (`app.eligibility.EligibilityDeps`)."""

    retriever: HybridRetriever
    answerer: Answerer
    fallback_answerer: Answerer | None
    rules: RulesTool | None
    salary_tool: SalaryThresholdTool
    employer_tool: EmployerLookupTool
    tension_tool: JobTensionTool
    local_office: LocalOfficeTool
    location_searcher: LocationSearcher


@cache
def api_engine() -> Engine:
    """The API process's single database engine, shared by the agent, the guard and the query
    log: one connection pool, reused across requests, instead of one per component (or, for
    the query log, a new connection per request)."""
    settings = app_config.get_settings()
    return make_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        statement_timeout_ms=settings.db_statement_timeout_ms,
        idle_in_transaction_timeout_ms=settings.db_idle_in_transaction_timeout_ms,
    )


@cache
def _default_searcher() -> LocationSearcher:
    return LocationSearcher(AnnuaireClient(timeout_s=2.0))


def get_location_searcher() -> LocationSearcher:
    return _default_searcher()


def default_answerer() -> Any:
    """The default answerer: `MistralAnswerer` on `ANSWER_MODEL` (`mistral-5-flash`) when
    `MISTRAL_API_KEY` is set, else `DeepSeekAnswerer` when `DEEPSEEK_API_KEY` is set. Raises
    for a missing key only when neither provider is configured."""
    settings = app_config.get_settings()
    if settings.mistral_api_key is not None:
        return MistralAnswerer(settings.mistral_api_key.get_secret_value(), model=ANSWER_MODEL)
    if settings.deepseek_api_key is not None:
        return DeepSeekAnswerer(
            settings.deepseek_api_key.get_secret_value(), model=settings.deepseek_model
        )
    raise RuntimeError("MISTRAL_API_KEY and DEEPSEEK_API_KEY are both unset")


def build_rag_deps(
    *,
    engine: Engine | None = None,
    rules: Literal["verified", "all", "none"] = "verified",
    tracing: Tracing | None = None,
    answerer: Any = None,
    embedder: Any = _UNSET,
) -> CoreRagDeps:
    """Assemble the 9 shared RAG dependencies for both `/ask` and `/eligibility/check`."""
    active_tracing = tracing or OFF
    settings = app_config.get_settings()
    if settings.mistral_api_key is None:
        # The hybrid retriever's embedder runs on Mistral (`mistral-embed`), so the key
        # is required regardless of which answerer/extractor is selected.
        raise RuntimeError("MISTRAL_API_KEY is not set")
    key = settings.mistral_api_key.get_secret_value()
    db_engine = engine or make_engine(settings.database_url)
    resolved_embedder = (
        TracedEmbedder(MistralEmbedder(key), active_tracing.tracer)
        if embedder is _UNSET
        else embedder
    )
    retriever = HybridRetriever(db_engine, resolved_embedder)
    rules_tool = (
        None if rules == "none" else RulesTool(db_engine, include_unverified=rules == "all")
    )
    office_tool = LocalOfficeTool(AnnuaireClient(), cache=PostgresOfficeCache(db_engine))
    tool_cache = PostgresToolCache(db_engine)
    fallback_answerer: Answerer | None = None
    if settings.fallback_answer_model == "deepseek" and settings.deepseek_api_key is not None:
        fallback_answerer = DeepSeekAnswerer(settings.deepseek_api_key.get_secret_value())
    return CoreRagDeps(
        retriever=retriever,
        answerer=answerer or default_answerer(),
        fallback_answerer=fallback_answerer,
        rules=rules_tool,
        salary_tool=SalaryThresholdTool(
            cache=tool_cache, thresholds=load_salary_thresholds(db_engine)
        ),
        employer_tool=EmployerLookupTool(cache=tool_cache),
        tension_tool=JobTensionTool(store=PostgresTensionStore(db_engine), cache=tool_cache),
        local_office=office_tool,
        location_searcher=get_location_searcher(),
    )


def _write_log(entry: dict[str, Any]) -> int | None:
    with Session(api_engine()) as session, session.begin():
        row = QueryLog(**entry)
        session.add(row)
        session.flush()
        return row.id


def get_query_logger() -> QueryLogger:
    return _write_log


def _log_safely(query_logger: QueryLogger, entry: dict[str, Any]) -> int | None:
    """Logging must never fail the answer (or the refusal): return the row id, or None."""
    try:
        return query_logger(entry)
    except Exception:
        log.exception("query log write failed")
        return None


def log_entry(
    state: dict[str, Any] | None,
    stage: str | None,
    latency_ms: int,
    *,
    question_text: str | None = None,
    tier: Literal["anon", "account"] = "anon",
    outcome: LogOutcome = "ok",
) -> dict[str, Any]:
    """One `query_logs` row (30-day rolling retention, rule 5 / D-044). `state` is None on
    refusals and upstream errors, where only the request-side fields are known."""
    entry: dict[str, Any] = {
        "tier": tier,
        "outcome": outcome,
        "question_text": question_text,
        "rewritten_query": None,
        "top_score": None,
        "cited_sources": [],
        "journey_stage": stage,
        "retrieved_chunk_ids": [],
        "latency_ms": latency_ms,
        "prompt_tokens": None,
        "completion_tokens": None,
        "eval_flags": {},
    }
    if state is not None:
        response = state["response"]
        found = state.get("search")
        draft = state.get("draft")
        checked = state.get("checked")
        chunks = list(found.chunks) if found else []
        entry.update(
            {
                "retrieved_chunk_ids": [c.id for c in chunks],
                "prompt_tokens": draft.prompt_tokens if draft else None,
                "completion_tokens": draft.completion_tokens if draft else None,
                "rewritten_query": state.get("search_query_fr"),
                "top_score": max((c.score for c in chunks), default=None),
                "cited_sources": [
                    {
                        "n": s.get("n"),
                        "ref": s.get("ref"),
                        "title": s.get("title"),
                        "url": s.get("url"),
                    }
                    for s in response.get("sources", [])
                ],
                "eval_flags": {
                    "kind": response["kind"],
                    "model": response.get("model"),
                    "abstain_reason": response.get("abstain_reason"),
                    "removed_sentences": len(checked.dropped) if checked else 0,
                    "governing": response.get("governing"),
                    "embedding_tokens": found.embedding_tokens if found else 0,
                    "local_office_hit": bool(response.get("local_office")),
                    "tools_invoked": list(state.get("tools_invoked") or []),
                },
            }
        )
    return entry


@cache
def _default_guard() -> DatabaseGuard:
    settings = app_config.get_settings()
    secret = (
        settings.ip_hash_secret.get_secret_value().encode()
        if settings.ip_hash_secret
        else secrets.token_bytes(32)
    )
    prices = Prices(
        settings.price_chat_input_per_m,
        settings.price_chat_output_per_m,
        settings.price_embed_input_per_m,
    )
    return DatabaseGuard(
        api_engine(),
        settings.daily_question_limit,
        settings.monthly_spend_cap_eur,
        prices,
        secret,
        account_limit=settings.account_daily_question_limit,
    )


def get_guard() -> Guard:
    return _default_guard()


def get_quota_reader() -> QuotaReader:
    """The same cached guard instance as `/ask` (DatabaseGuard implements read-only `peek`)."""
    return _default_guard()


class CircuitBreaker:
    """Thread-safe consecutive-failure circuit breaker for upstream provider/database calls."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._recovery_s = recovery_s
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_until = 0.0

    def retry_after(self) -> int:
        """Seconds remaining while open (0 when closed or ready for a half-open probe)."""
        with self._lock:
            remaining = self._opened_until - self._clock()
            return max(1, math.ceil(remaining)) if remaining > 0 else 0

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_until = 0.0

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._opened_until = self._clock() + self._recovery_s


@cache
def _default_breaker() -> CircuitBreaker:
    return CircuitBreaker()


def get_breaker() -> CircuitBreaker:
    return _default_breaker()


def client_ip(http_request: Request) -> str:
    # Trust model (D-044): `X-Client-IP` is honoured ONLY from the Next.js frontend proxy,
    # which presents the shared INTERNAL_PROXY_SECRET in `X-Proxy-Secret` (constant-time
    # compare) — a direct caller cannot spoof a client IP that way. Without a matching
    # secret we fall back to the rightmost `X-Forwarded-For` entry when
    # TRUST_FORWARDED_FOR is set (the proxy-appended one; client-supplied left entries
    # are spoofable and never drive the rate-limit identity), else the peer host.
    # EVERY candidate runs through `canonical_ip` (audit H2): an invalid value falls
    # through to the next source — a non-IP string never becomes a rate-limit identity —
    # IPv4-mapped IPv6 collapses to IPv4, and IPv6 is aggregated to its /64 so rotation
    # inside a /64 cannot multiply the anonymous tier. Final fallback: "unknown".
    settings = app_config.get_settings()
    if settings.internal_proxy_secret is not None:
        presented = http_request.headers.get("x-proxy-secret", "")
        # Compare BYTES: Starlette decodes header values as latin-1, so a non-ASCII header
        # value would make hmac.compare_digest raise TypeError on str inputs (an
        # unauthenticated 500). latin-1 round-trips the raw header bytes exactly.
        if presented and hmac.compare_digest(
            presented.encode("latin-1"), settings.internal_proxy_secret.get_secret_value().encode()
        ):
            candidate = canonical_ip(http_request.headers.get("x-client-ip", ""))
            if candidate != "unknown":
                return candidate
    if settings.trust_forwarded_for:
        forwarded = http_request.headers.get("x-forwarded-for", "")
        # Rightmost (last) entry: the one appended by the trusted proxy. Client-supplied
        # left entries are spoofable and must never drive the rate-limit identity.
        if last := forwarded.split(",")[-1].strip():
            candidate = canonical_ip(last)
            if candidate != "unknown":
                return candidate
    if http_request.client:
        return canonical_ip(http_request.client.host)
    return "unknown"


def _quota_headers(admission: Admission) -> dict[str, str]:
    """The visitor's quota, as headers: refusals keep the `{"detail": outcome}` body the
    frontend relies on, so the quota rides on `X-Quota-*` headers instead. `used` is
    clamped to the limit so an over-limit refusal can never report more than the limit;
    `remaining` is the admission's own (IP-capped) headroom."""
    used = min(admission.used, admission.limit)
    return {
        "X-Quota-Limit": str(admission.limit),
        "X-Quota-Used": str(used),
        "X-Quota-Remaining": str(admission.remaining),
    }
