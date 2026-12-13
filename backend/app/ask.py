"""`POST /ask`: runs the agent graph (`rag.graph`) on one question.

Privacy (AGENTS.md, rule 5, D-044): one `query_logs` row per request keeps the question text,
the rewritten retrieval query, the top score, the cited sources, the outcome and thumbs
feedback for product debugging on a 30-day rolling retention (purged by `app.retention`),
plus the journey stage, retrieved chunk ids, latency, token counts and eval flags. The raw
IP and the account id are never stored. The response also carries the row's
`feedback_token` (an HMAC over the id, `app.feedback`), which `POST /feedback` requires with
the vote. An optional `Authorization: Bearer <jwt>` header is a
Supabase Auth access token, verified against the project's JWKS (`app.supabase_auth`); its
`sub` selects the account rate-limit tier.
"""

import hmac
import logging
import math
import secrets
import threading
import time
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import Engine

from app.feedback import make_feedback_token
from app.limits import Admission, DatabaseGuard, Guard, Prices, QuotaReader, canonical_ip
from app.models import DEEPSEEK_MODEL_ID, default_model_id
from app.supabase_auth import user_id_from_authorization
from app.tracing import Tracing
from ingestion.manifest import JourneyStage
from rag.answer import ANSWER_MODEL

_UNSET: Any = object()
"""Sentinel for `make_agent` overrides: distinct from None, which disables the component."""

log = logging.getLogger(__name__)
router = APIRouter()

AllowedModel = Literal["deepseek", "zai-glm-5-3", "deepseek-v4-1-flash-1017"]
"""Allowlisted answer models: `deepseek` (direct DeepSeek API, default when
`DEEPSEEK_API_KEY` is set) and optional Mistral-hosted models (see `app.models`)."""
AllowedPermitType = Literal[
    "student", "employee", "pluriannual", "visitor", "private_family", "receipt", "other"
]
"""Mirrors `rag.extract.ExtractedIntent.permit_type` (explicit request fields always win)."""
MissingContext = Literal["nationality", "permit_type", "city"]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]


class HistoryTurn(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class AskRequest(BaseModel):
    question: Question
    lang: Literal["fr", "en"] | None = None
    """Answer language; detected from the question when absent."""
    fallback_lang: Literal["fr", "en"] = "fr"
    """Default language used when `lang` is absent and the prompt language is undetected."""
    stage: JourneyStage | None = None
    nationality: Literal["algerian", "tunisian", "moroccan", "other", "unknown"] = "unknown"
    """Bilateral-agreement nationalities map to their regime in `rag.graph.clarify`."""
    nationality_code: Annotated[
        str | None,
        Field(
            default=None,
            pattern=r"^[A-Za-z]{2}$",
            description="Optional ISO-3166 alpha-2 country code for multi-regime precedence.",
        ),
    ] = None
    commune_code: Annotated[
        str | None,
        Field(
            default=None,
            pattern=r"^(?:[0-9]{5}|2[AB][0-9]{3})$",
            description="Optional 5-character INSEE commune code for local prefecture lookup.",
        ),
    ] = None
    salary_gross: Annotated[
        float | None,
        Field(default=None, gt=0, le=5_000_000, description="Optional gross salary in EUR."),
    ] = None
    salary_period: Literal["monthly", "annual"] = "annual"
    salary_cadre: bool = False
    employer_query: Annotated[
        str | None,
        Field(
            default=None,
            min_length=2,
            max_length=120,
            description="Optional employer SIREN, SIRET or name for DINUM lookup.",
        ),
    ] = None
    rome_code: Annotated[
        str | None,
        Field(
            default=None,
            pattern=r"^[A-Na-n]\d{4}$",
            description="Optional 5-character ROME code for regional tension-job lookup.",
        ),
    ] = None
    region_code: Annotated[
        str | None,
        Field(
            default=None,
            pattern=r"^\d{2}$",
            description="Optional 2-digit INSEE region code (e.g. 11 for Île-de-France).",
        ),
    ] = None
    model: AllowedModel | None = None
    """Optional answer model (see `GET /models`): `deepseek` (direct API, CN) or a
    Mistral-API-hosted EU model. Defaults to the catalog default (`app.models`)."""
    permit_type: AllowedPermitType | None = None
    """Residence permit type the user holds or asks about; wins over LLM extraction and
    routes vague renewal questions straight to the full answer instead of the orientation."""
    history: list[HistoryTurn] = Field(
        default_factory=list,
        max_length=6,
        description="Ephemeral prior turns from the current browser session; never persisted.",
    )
    dossier: dict[str, Any] | None = None
    """Optional persistent dossier from the client (previous `/ask` response's `dossier`):
    known facts (nationality, regime_id, permit, journey_stage, city, department, occupation,
    salary_eur) are merged into this turn without clobbering fields the follow-up omits.
    Legacy single-turn form; multi-turn clients send `state` instead."""
    state: dict[str, Any] | None = None
    """Optional full `ConversationState` JSON (previous `/ask` response's `state`) for
    multi-turn chat: the prior profile + topic frame the turn is reduced against."""
    ui_edits: dict[str, Any] | None = None
    """Optional explicit UI edits for this turn (profile/frame fields the user set in the
    panel, plus raw `location_query`/`job_query` text for the extractor to parse)."""


class AnswerSentenceOut(BaseModel):
    text: str
    sources: list[int] = Field(description="Numbers of the sources in `sources`.")


class AnswerBlockOut(BaseModel):
    heading: str | None = None
    style: Literal["prose", "list"] = "prose"
    items: list[AnswerSentenceOut]


class SourceOut(BaseModel):
    n: int
    ref: str
    title: str
    url: str
    source_type: str
    authority: str
    in_force_on: str
    in_force_from: str | None
    checked_at: str | None
    rule: str | None = Field(default=None, description="Rules-table row behind this source.")


class ResourceLinkOut(BaseModel):
    """Official institutional recourse link attached to urgent handoff responses."""

    label: str
    url: str


class OfficeFallbackOut(BaseModel):
    name: str
    service_public_url: str


class LocalOfficeOut(BaseModel):
    commune_code: str
    commune_name: str
    department: str
    office_id: str
    office_name: str
    office_type: Literal["prefecture", "sous_prefecture", "prefecture_police"]
    address: str | None = None
    opening_hours: list[str] = Field(default_factory=list)
    opening_hours_note: str | None = None
    phone: str | None = None
    website_url: str | None = None
    appointment_url: str | None = None
    contact_form_url: str | None = None
    service_public_url: str
    source_updated_at: str | None = None
    fetched_at: str
    fallback_prefecture: OfficeFallbackOut | None = None


class QuotaOut(BaseModel):
    """The visitor's daily quota after this request (two-tier limit, D-020)."""

    limit: int
    used: int
    remaining: int


class QuotaResponse(QuotaOut):
    """`GET /quota`: the caller's daily quota WITHOUT consuming it, plus the resolved tier."""

    tier: Literal["anonymous", "account"]


class AskResponse(BaseModel):
    kind: Literal["answer", "refuse", "handoff", "abstain"]
    lang: Literal["fr", "en"]
    lang_detected: bool = True
    model: str | None = None
    sentences: list[AnswerSentenceOut]
    blocks: list[AnswerBlockOut] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    missing_context: list[MissingContext] = Field(
        default_factory=list,
        description=(
            "Decisive context the user has not provided (nationality, permit type, city); "
            "the UI offers inline chips to set it and re-run the same question."
        ),
    )
    next_question: str | None = None
    local_office: LocalOfficeOut | None = None
    tool_cards: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[SourceOut]
    links: list[ResourceLinkOut] = Field(
        default_factory=list,
        description="Official institutional recourse links, populated on handoff responses.",
    )
    notices: list[str] = Field(description="Always starts with the 'not legal advice' notice.")
    governing: Literal["agreement", "general"] | None = None
    regime_id: str | None = None
    reason: str | None = None
    abstain_reason: str | None = None
    dossier: dict[str, Any] | None = None
    """The merged persistent dossier after this turn (legacy projection of `state` via
    `turn_state.to_legacy_dossier`); the client sends it back on the next `/ask` call so
    known facts survive across turns."""
    state: dict[str, Any] | None = None
    """The reduced `ConversationState` JSON after this turn; the client sends it back as
    `AskRequest.state` on the next `/ask` call (the authoritative multi-turn state)."""
    derived: dict[str, Any] | None = None
    """The derived runtime profile after this turn (nationality label, regime ids, geo
    codes) — computed by the server, never accepted as input."""
    quota: QuotaOut | None = None
    """The daily quota in force for this visitor (anonymous or account tier)."""
    query_log_id: int | None = None
    """The `query_logs` row id for this request, so the UI can attach `POST /feedback`
    thumbs to it. Null when logging failed or is disabled."""
    feedback_token: str | None = None
    """The HMAC feedback token for `query_log_id` (`app.feedback`): the frontend must send
    it back with the vote, so feedback cannot be written against ids the caller never
    received (audit H1). Null when there is no log row."""


Agent = Callable[[dict[str, Any]], dict[str, Any]]
QueryLogger = Callable[[dict[str, Any]], "int | None"]
"""Appends one `query_logs` row and returns its id (None when the write fails)."""


TRACE_NAME = "answer-question"


def summarise(state: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Trace output (text, recorded only in `full` mode) and safe trace metadata."""
    response = state["response"]
    checked = state.get("checked")
    output = {
        "kind": response["kind"],
        "sentences": [s["text"] for s in response["sentences"]],
        "sources": [s["ref"] for s in response["sources"]],
    }
    metadata = {
        "kind": response["kind"],
        "governing": response.get("governing"),
        "reason": response.get("reason"),
        "abstain_reason": response.get("abstain_reason"),
        "removed_sentences": len(checked.dropped) if checked else 0,
        "sources_cited": [s["ref"] for s in response["sources"]],
    }
    return output, metadata


def default_answerer() -> Any:
    """The default answerer: `DeepSeekAnswerer` when `DEEPSEEK_API_KEY` is set, else
    `MistralAnswerer` on `ANSWER_MODEL`. Raises for a missing key
    only when the selected provider actually needs it."""
    from app.config import get_settings
    from rag.answer import DeepSeekAnswerer, MistralAnswerer

    settings = get_settings()
    if settings.deepseek_api_key is not None:
        return DeepSeekAnswerer(
            settings.deepseek_api_key.get_secret_value(), model=settings.deepseek_model
        )
    if settings.mistral_api_key is None:
        raise RuntimeError("DEEPSEEK_API_KEY and MISTRAL_API_KEY are both unset")
    return MistralAnswerer(settings.mistral_api_key.get_secret_value(), model=ANSWER_MODEL)


def make_agent(
    rules: Literal["verified", "all", "none"] = "verified",
    tracing: Tracing | None = None,
    tags: tuple[str, ...] = ("api",),
    engine: Engine | None = None,
    answerer: Any = None,
    enabled_topics: Collection[str] | None = None,
    entailment_judge: Any = None,
    embedder: Any = _UNSET,
    extractor: Any = _UNSET,
) -> Agent:
    """The agent graph wired to the database, Mistral and (optionally) Langfuse. `rules`: rows
    of the rules table the agent may use (`all` includes unverified rows, for evals). `engine`:
    the database engine to use (a new one when absent). `answerer`: optional override of the
    default answerer (`default_answerer`: DeepSeek when `DEEPSEEK_API_KEY` is set, else
    Mistral) — for evaluation comparisons. `enabled_topics`: optional override
    of the settings' unlocked `OUT_OF_SCOPE` topics (evals). The returned state carries
    `trace_id` when the question was traced."""
    from app.config import get_settings
    from app.locations import get_location_searcher
    from app.tracing import OFF
    from db.session import make_engine
    from ingestion.annuaire.client import AnnuaireClient
    from rag.embeddings import MistralEmbedder
    from rag.extract import default_extractor
    from rag.graph import Deps, build_graph
    from rag.local_office import LocalOfficeTool, PostgresOfficeCache
    from rag.retrieval import HybridRetriever
    from rag.rules import RulesTool
    from rag.tracing import TracedEmbedder, text
    from tools.employer import EmployerLookupTool
    from tools.runtime import PostgresToolCache
    from tools.salary import SalaryThresholdTool, load_salary_thresholds
    from tools.tension import JobTensionTool, PostgresTensionStore

    tracing = tracing or OFF
    settings = get_settings()
    if settings.mistral_api_key is None:
        # The hybrid retriever's embedder runs on Mistral (`mistral-embed`), so the key
        # is required for the graph regardless of which answerer/extractor is selected.
        raise RuntimeError("MISTRAL_API_KEY is not set")
    key = settings.mistral_api_key.get_secret_value()
    engine = engine or make_engine(settings.database_url)
    if embedder is _UNSET:
        embedder = TracedEmbedder(MistralEmbedder(key), tracing.tracer)
    retriever = HybridRetriever(engine, embedder)
    tool = None if rules == "none" else RulesTool(engine, include_unverified=rules == "all")
    office_tool = LocalOfficeTool(AnnuaireClient(), cache=PostgresOfficeCache(engine))
    tool_cache = PostgresToolCache(engine)
    fallback_answerer = None
    if settings.fallback_answer_model == "deepseek" and settings.deepseek_api_key is not None:
        from rag.answer import DeepSeekAnswerer

        fallback_answerer = DeepSeekAnswerer(settings.deepseek_api_key.get_secret_value())
    # Regime Pack CAG layer (opt-in via REGIME_PACK_ENABLED): deterministic high-priority
    # regime chunks merged into hybrid retrieval, deduplicated by chunk id.
    pack_source = None
    if settings.regime_pack_enabled:
        from rag.regime_pack import PostgresRegimePackSource

        pack_source = PostgresRegimePackSource(engine)
    # Two-tier entailment gate (opt-in via TWO_TIER_ENTAILMENT_ENABLED): fast System 1 Noul
    # per claim sentence, mid-band probabilities escalate to the LLM judge (mistral-large-4-0
    # by default; `entailment_judge` overrides it, e.g. DeepSeekJudge for DeepSeek-only evals).
    entailment_gate = None
    if settings.two_tier_entailment_enabled:
        from rag.entailment import EntailmentConfig, TwoTierEntailmentGate, default_judge

        entailment_gate = TwoTierEntailmentGate(
            EntailmentConfig(
                fast_provider=settings.entailment_fast_provider,
                uncertain_low=settings.entailment_uncertain_low,
                uncertain_high=settings.entailment_uncertain_high,
            ),
            # Default judge: DeepSeek (`default_judge()`) when DEEPSEEK_API_KEY is set;
            # `entailment_judge` overrides it (e.g. an explicit judge for evals).
            judge=entailment_judge if entailment_judge is not None else default_judge(),
        )
    graph = build_graph(
        Deps(
            retriever,
            answerer or default_answerer(),
            tool,
            tracing.tracer,
            local_office=office_tool,
            pack_source=pack_source,
            entailment_gate=entailment_gate,
            enabled_topics=(
                frozenset(enabled_topics)
                if enabled_topics is not None
                else frozenset(settings.enabled_topics)
            ),
            salary_tool=SalaryThresholdTool(
                cache=tool_cache, thresholds=load_salary_thresholds(engine)
            ),
            employer_tool=EmployerLookupTool(cache=tool_cache),
            tension_tool=JobTensionTool(store=PostgresTensionStore(engine), cache=tool_cache),
            extractor=(
                # Default extractor: DeepSeek (`default_extractor()`).
                default_extractor() if extractor is _UNSET else extractor
            ),
            location_searcher=get_location_searcher(),
            fallback_answerer=fallback_answerer,
        )
    )

    def run(request: dict[str, Any]) -> dict[str, Any]:
        trace_input = text(
            tracing.tracer,
            {k: request.get(k) for k in ("question", "lang", "nationality")},
        )
        state, trace_id = tracing.run(
            TRACE_NAME,
            graph.invoke,
            request,
            tags=list(tags),
            trace_input=trace_input,
            summarise=summarise,
        )
        return {**state, "trace_id": trace_id}

    return run


@cache
def api_engine() -> Engine:
    """The API process's single database engine, shared by the agent, the guard and the query
    log: one connection pool, reused across requests, instead of one per component (or, for
    the query log, a new connection per request)."""
    from app.config import get_settings
    from db.session import make_engine

    return make_engine(get_settings().database_url)


@cache
def _default_agent(
    rules: Literal["verified", "all", "none"] = "verified",
    model: str | None = None,
) -> Agent:
    """The API's agent; traced as `TRACING_MODE` says (`metadata` in production). `model`:
    a catalog id (`app.models`) — `deepseek` builds a `DeepSeekAnswerer` agent, a Mistral id
    builds `MistralAnswerer(model=id)`; absent means the default answerer (DeepSeek when
    `DEEPSEEK_API_KEY` is set, else `ANSWER_MODEL`). A key is required only for the
    provider actually selected."""
    from app.config import get_settings
    from app.tracing import default_tracing
    from rag.answer import DeepSeekAnswerer, MistralAnswerer

    settings = get_settings()
    answerer: Any
    if model == DEEPSEEK_MODEL_ID:
        if settings.deepseek_api_key is None:
            raise RuntimeError("DEEPSEEK_API_KEY is not set")
        answerer = DeepSeekAnswerer(
            settings.deepseek_api_key.get_secret_value(), model=settings.deepseek_model
        )
    elif model is None:
        answerer = default_answerer()
    else:
        if settings.mistral_api_key is None:
            raise RuntimeError("MISTRAL_API_KEY is not set")
        answerer = MistralAnswerer(settings.mistral_api_key.get_secret_value(), model=model)
    return make_agent(rules, default_tracing(), engine=api_engine(), answerer=answerer)


def get_agent() -> Agent:
    return _default_agent()


ModelAgentFactory = Callable[[AllowedModel], Agent]


def get_model_agent_factory() -> ModelAgentFactory:
    return lambda model: _default_agent(model=model)


def _write_log(entry: dict[str, Any]) -> int | None:
    from sqlalchemy.orm import Session

    from db.models import QueryLog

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


LogOutcome = Literal["ok", "refused", "rate_limited", "error"]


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
    from app.config import get_settings

    settings = get_settings()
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
    from app.config import get_settings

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
    settings = get_settings()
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


@router.get("/quota", response_model=QuotaResponse)
def quota(
    http_request: Request,
    reader: Annotated[QuotaReader, Depends(get_quota_reader)],
) -> QuotaResponse:
    """Read-only daily quota for the caller (two-tier limit, D-020/D-044): the account tier
    is resolved from the Bearer JWT exactly like `/ask`, the anonymous tier from the same
    proxy-trusted client IP, and the counters are reported without incrementing them."""
    user_id = user_id_from_authorization(http_request.headers.get("authorization"))
    snapshot = reader.peek(client_ip(http_request), user_id=user_id)
    return QuotaResponse(
        tier=snapshot.tier,
        limit=snapshot.limit,
        used=snapshot.used,
        remaining=snapshot.remaining,
    )


@router.post(
    "/ask",
    response_model=AskResponse,
    responses={
        429: {
            "description": (
                "Daily question limit reached for this visitor (`Retry-After`; the quota is in"
                " the `X-Quota-Limit` / `X-Quota-Used` / `X-Quota-Remaining` headers)."
            )
        },
        503: {
            "description": (
                "Monthly spend cap reached (`spend_cap`) or an upstream provider/database call "
                "failed (`upstream_unavailable`); retry after `Retry-After`."
            )
        },
    },
)
def ask(
    request: AskRequest,
    http_request: Request,
    agent: Annotated[Agent, Depends(get_agent)],
    query_logger: Annotated[QueryLogger, Depends(get_query_logger)],
    guard: Annotated[Guard, Depends(get_guard)],
    breaker: Annotated[CircuitBreaker, Depends(get_breaker)],
    model_agent_factory: Annotated[
        ModelAgentFactory | None, Depends(get_model_agent_factory)
    ] = None,
) -> AskResponse:
    user_id = user_id_from_authorization(http_request.headers.get("authorization"))
    tier: Literal["anon", "account"] = "account" if user_id is not None else "anon"
    admission = guard.admit(client_ip(http_request), user_id=user_id)
    if admission.outcome != "ok":
        # The refusal is logged too (outcome `rate_limited` / `refused`), so refusals are
        # visible in query_logs like any other request.
        _log_safely(
            query_logger,
            log_entry(
                None,
                request.stage,
                0,
                question_text=request.question,
                tier=tier,
                outcome="rate_limited" if admission.outcome == "rate_limited" else "refused",
            ),
        )
        status = 429 if admission.outcome == "rate_limited" else 503
        raise HTTPException(
            status,
            admission.outcome,
            headers={"Retry-After": str(admission.retry_after_s), **_quota_headers(admission)},
        )
    if retry_after := breaker.retry_after():
        # Circuit open: no model ran, but the refusal is logged like any other request.
        _log_safely(
            query_logger,
            log_entry(
                None, request.stage, 0, question_text=request.question, tier=tier, outcome="error"
            ),
        )
        raise HTTPException(503, "upstream_unavailable", headers={"Retry-After": str(retry_after)})
    started = time.perf_counter()
    try:
        # The model factory runs inside the try: a missing provider key raises
        # RuntimeError from `_default_agent`, which must surface as the same
        # upstream-unavailable 503 as any other provider failure, not a raw 500.
        if request.model is not None and request.model != default_model_id():
            factory = model_agent_factory or get_model_agent_factory()
            selected_agent = factory(request.model)
        else:
            selected_agent = agent
        state = selected_agent(
            {
                "question": request.question,
                "nationality": request.nationality,
                "fallback_lang": request.fallback_lang,
                "on": datetime.now(UTC).date(),
                **({"lang": request.lang} if request.lang else {}),
                **(
                    {"nationality_code": request.nationality_code.upper()}
                    if request.nationality_code
                    else {}
                ),
                **({"permit_type": request.permit_type} if request.permit_type else {}),
                **({"stage": request.stage} if request.stage else {}),
                **({"commune_code": request.commune_code} if request.commune_code else {}),
                **(
                    {
                        "salary_gross": request.salary_gross,
                        "salary_period": request.salary_period,
                        "salary_cadre": request.salary_cadre,
                    }
                    if request.salary_gross is not None
                    else {}
                ),
                **({"employer_query": request.employer_query} if request.employer_query else {}),
                **(
                    {"rome_code": request.rome_code.upper(), "region_code": request.region_code}
                    if request.rome_code
                    else {}
                ),
                **(
                    {"history": [(t.question, t.answer) for t in request.history]}
                    if request.history
                    else {}
                ),
                **({"dossier": request.dossier} if request.dossier else {}),
                # Phase 3 multi-turn state passthrough: the client sends back the previous
                # response's `state` (ConversationState JSON) plus this turn's `ui_edits`.
                **({"state": request.state} if request.state else {}),
                **({"ui_edits": request.ui_edits} if request.ui_edits else {}),
            }
        )
    except HTTPException:
        raise
    except Exception as exc:
        breaker.record_failure()
        latency_ms = int((time.perf_counter() - started) * 1000)
        _log_safely(
            query_logger,
            log_entry(
                None,
                request.stage,
                latency_ms,
                question_text=request.question,
                tier=tier,
                outcome="error",
            ),
        )
        # Log only the error class, never the question text (AGENTS.md, rule 5).
        log.error("agent execution failed: %s", type(exc).__name__)
        raise HTTPException(503, "upstream_unavailable", headers={"Retry-After": "30"}) from None
    breaker.record_success()
    latency_ms = int((time.perf_counter() - started) * 1000)
    log_id = _log_safely(
        query_logger,
        log_entry(
            state,
            request.stage,
            latency_ms,
            question_text=request.question,
            tier=tier,
            outcome="ok",
        ),
    )
    response = AskResponse.model_validate(state["response"])
    conv_state = state.get("conv_state")
    derived = state.get("derived")
    if conv_state is not None and derived is not None:
        # Phase 3: the response carries the authoritative turn state (`state`/`derived`) and
        # the legacy `dossier` projection of it (`turn_state.to_legacy_dossier`).
        from rag.turn_state import to_legacy_dossier

        response.state = conv_state.model_dump(mode="json")
        response.derived = derived.model_dump(mode="json")
        response.dossier = to_legacy_dossier(conv_state, derived).to_mapping()
    elif state.get("dossier") is not None:
        response.dossier = state["dossier"].to_mapping()
    response.quota = QuotaOut(
        limit=admission.limit,
        used=admission.used,
        remaining=admission.remaining,
    )
    response.query_log_id = log_id
    if log_id is not None:
        # Bind the vote to this row id: the token is required by `POST /feedback`, so the
        # sequential id alone is not an enumeration/write key (audit H1).
        response.feedback_token = make_feedback_token(log_id)
    return response
