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

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable, Collection
from datetime import UTC, datetime
from functools import cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Engine

from app import config as app_config
from app.feedback import make_feedback_token
from app.limits import Admission, Guard, QuotaReader
from app.models import DEEPSEEK_MODEL_ID, default_model_id
from app.runtime import (
    _UNSET,
    CircuitBreaker,
    LogOutcome,
    QueryLogger,
    _default_breaker,
    _default_guard,
    _log_safely,
    _quota_headers,
    _write_log,
    api_engine,
    build_rag_deps,
    client_ip,
    default_answerer,
    get_breaker,
    get_guard,
    get_query_logger,
    get_quota_reader,
    log_entry,
)
from app.supabase_auth import user_id_from_authorization
from app.tracing import OFF, Tracing, default_tracing
from ingestion.manifest import JourneyStage
from rag.answer import DeepSeekAnswerer, MistralAnswerer
from rag.extract import default_extractor
from rag.graph import Deps, build_graph
from rag.tracing import text

__all__ = [
    "_UNSET",
    "AllowedModel",
    "AllowedPermitType",
    "AskRequest",
    "AskResponse",
    "CircuitBreaker",
    "LogOutcome",
    "ModelAgentFactory",
    "QueryLogger",
    "QuotaResponse",
    "_default_agent",
    "_default_breaker",
    "_default_guard",
    "_log_safely",
    "_quota_headers",
    "_write_log",
    "api_engine",
    "client_ip",
    "default_answerer",
    "get_agent",
    "get_breaker",
    "get_guard",
    "get_model_agent_factory",
    "get_query_logger",
    "get_quota_reader",
    "log_entry",
    "make_agent",
    "router",
]

log = logging.getLogger(__name__)
router = APIRouter()

AllowedModel = Literal[
    "mistral-5-flash",
    "deepseek",
    "mistral-large-4-0",
    "zai-glm-5-3",
    "deepseek-v4-1-flash-1017",
]
"""Allowlisted answer models: `mistral-5-flash` (Mistral API, EU, default when
`MISTRAL_API_KEY` is set), direct `deepseek` (DeepSeek API, CN), and other Mistral-hosted
EU models (see `app.models`)."""
AllowedPermitType = Literal[
    "student", "employee", "pluriannual", "visitor", "private_family", "receipt", "other"
]
"""Mirrors `rag.extract.ExtractedIntent.permit_type` (explicit request fields always win)."""
MissingContext = Literal["nationality", "permit_type", "stage", "city"]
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
    role: Literal["claim", "gap", "clarify"] = Field(
        default="claim",
        description="Sentence role: grounded claim, coverage gap, or clarifying question.",
    )


class LegalBriefRegimeOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    exclusivity: Literal["general", "complete", "partial", "eu_free_movement"]


class LegalBriefFactOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    value: str
    status: Literal["meets", "fails", "not_applicable", "info"] = "info"
    source: int | None = None


class LegalBriefPortalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    url: str


class LegalBriefOut(BaseModel):
    """Deterministic legal brief assembled from verified regime, rule, and tool artifacts."""

    model_config = ConfigDict(extra="forbid")

    governing_regime: LegalBriefRegimeOut
    verified_facts: list[LegalBriefFactOut] = Field(default_factory=list)
    official_portals: list[LegalBriefPortalOut] = Field(default_factory=list)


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
    summary: str | None = Field(
        default=None,
        description=(
            "Warm plain-language desk summary decoupled from the strict article-cited legal "
            "basis; figure-checked against surviving cited sources."
        ),
    )
    sentences: list[AnswerSentenceOut]
    blocks: list[AnswerBlockOut] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    missing_context: list[MissingContext] = Field(
        default_factory=list,
        description=(
            "Decisive context the user has not provided (nationality, permit type, stage, city); "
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
    brief: LegalBriefOut | None = Field(
        default=None,
        description="Deterministic legal brief decoupled from conversational prose.",
    )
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
    from db.session import make_engine

    tracing = tracing or OFF
    settings = app_config.get_settings()
    db_engine = engine or make_engine(settings.database_url)
    core = build_rag_deps(
        engine=db_engine,
        rules=rules,
        tracing=tracing,
        answerer=answerer,
        embedder=embedder,
    )
    # Regime Pack CAG layer (opt-in via REGIME_PACK_ENABLED): deterministic high-priority
    # regime chunks merged into hybrid retrieval, deduplicated by chunk id.
    pack_source = None
    if settings.regime_pack_enabled:
        from rag.regime_pack import PostgresRegimePackSource

        pack_source = PostgresRegimePackSource(db_engine)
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
            core.retriever,
            core.answerer,
            core.rules,
            tracing.tracer,
            local_office=core.local_office,
            pack_source=pack_source,
            entailment_gate=entailment_gate,
            enabled_topics=(
                frozenset(enabled_topics)
                if enabled_topics is not None
                else frozenset(settings.enabled_topics)
            ),
            salary_tool=core.salary_tool,
            employer_tool=core.employer_tool,
            tension_tool=core.tension_tool,
            extractor=(
                # Default extractor: DeepSeek (`default_extractor()`).
                default_extractor() if extractor is _UNSET else extractor
            ),
            location_searcher=core.location_searcher,
            fallback_answerer=core.fallback_answerer,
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

    def run_stream(
        request: dict[str, Any],
        on_update: Callable[[str, Any, dict[str, Any]], None],
        is_cancelled: Callable[[], bool],
    ) -> dict[str, Any]:
        trace_input = text(
            tracing.tracer,
            {k: request.get(k) for k in ("question", "lang", "nationality")},
        )

        def _drive(payload: dict[str, Any]) -> dict[str, Any]:
            accumulated: dict[str, Any] = dict(payload)
            for update in graph.stream(payload, stream_mode="updates"):
                if is_cancelled():
                    return accumulated
                if not isinstance(update, dict):
                    continue
                for node_name, node_patch in update.items():
                    if isinstance(node_patch, dict):
                        accumulated.update(node_patch)
                    on_update(node_name, node_patch, accumulated)
            return accumulated

        def _safe_summarise(result: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
            if "response" not in result:
                return {"cancelled": True}, {"kind": "cancelled"}
            return summarise(result)

        state, trace_id = tracing.run(
            TRACE_NAME,
            _drive,
            request,
            tags=list(tags),
            trace_input=trace_input,
            summarise=_safe_summarise,
        )
        return {**state, "trace_id": trace_id}

    run.stream = graph.stream  # type: ignore[attr-defined]
    run.run_stream = run_stream  # type: ignore[attr-defined]
    return run


@cache
def _default_agent(
    rules: Literal["verified", "all", "none"] = "verified",
    model: str | None = None,
) -> Agent:
    """The API's agent; traced as `TRACING_MODE` says (`metadata` in production). `model`:
    a catalog id (`app.models`) — `deepseek` builds a `DeepSeekAnswerer` agent, a Mistral id
    builds `MistralAnswerer(model=id)`; absent means the default answerer (`ANSWER_MODEL`
    when `MISTRAL_API_KEY` is set, else DeepSeek). A key is required only for the
    provider actually selected."""
    settings = app_config.get_settings()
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


def _admit_ask_request(
    request: AskRequest,
    http_request: Request,
    guard: Guard,
    breaker: CircuitBreaker,
    query_logger: QueryLogger,
) -> tuple[Admission, Literal["anon", "account"]]:
    """Shared admission + circuit-breaker prelude for `/ask` and `/ask/stream`."""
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
    return admission, tier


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
    admission, tier = _admit_ask_request(request, http_request, guard, breaker, query_logger)
    started = time.perf_counter()
    try:
        # The model factory runs inside the try: a missing provider key raises
        # RuntimeError from `_default_agent`, which must surface as the same
        # upstream-unavailable 503 as any other provider failure, not a raw 500.
        selected_agent = _select_agent(request, agent, model_agent_factory)
        state = selected_agent(_build_graph_input(request))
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
    return _finalize_ask_response(state, request, admission, tier, latency_ms, query_logger)


MAX_CONCURRENT_STREAMS = 8
"""Bounded concurrent SSE worker cap for Render free-tier memory discipline."""
_STREAM_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_STREAMS)


def _select_agent(
    request: AskRequest,
    agent: Agent,
    model_agent_factory: ModelAgentFactory | None,
) -> Agent:
    if request.model is not None and request.model != default_model_id():
        factory = model_agent_factory or get_model_agent_factory()
        return factory(request.model)
    return agent


def _build_graph_input(request: AskRequest) -> dict[str, Any]:
    return {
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
        **({"state": request.state} if request.state else {}),
        **({"ui_edits": request.ui_edits} if request.ui_edits else {}),
    }


def _finalize_ask_response(
    state: dict[str, Any],
    request: AskRequest,
    admission: Admission,
    tier: Literal["anon", "account"],
    latency_ms: int,
    query_logger: QueryLogger,
) -> AskResponse:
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
        response.feedback_token = make_feedback_token(log_id)
    return response


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _resolve_graph_stream(selected_agent: Agent) -> Callable[..., Any] | None:
    direct = getattr(selected_agent, "stream", None)
    if callable(direct):
        return direct  # type: ignore[no-any-return]
    owner = getattr(selected_agent, "__self__", None)
    owner_stream = getattr(owner, "stream", None)
    if callable(owner_stream):
        return owner_stream  # type: ignore[no-any-return]
    return None


def _preliminary_brief_payload(accumulated: dict[str, Any]) -> dict[str, Any] | None:
    """Deterministic `brief` frame emitted right after `retrieve` + tools finish, before
    LLM generation completes. Contains zero unverified claims."""
    from rag.graph import _source, build_legal_brief
    from rag.local_office import office_to_dict

    found = accumulated.get("search")
    if found is None:
        return None
    lang: Literal["fr", "en"] = accumulated.get("lang", "fr")
    on = accumulated.get("on", datetime.now(UTC).date())
    tool_outputs = accumulated.get("tool_outputs") or []
    office = accumulated.get("local_office")
    seen_refs: set[str] = set()
    preview_sources: list[dict[str, Any]] = []
    for chunk in found.chunks:
        if chunk.source_ref in seen_refs:
            continue
        seen_refs.add(chunk.source_ref)
        preview_sources.append(_source(chunk, len(preview_sources) + 1, on))
        if len(preview_sources) >= 6:
            break
    brief = build_legal_brief(
        found.decision.regime_id,
        lang,
        accumulated.get("rules") or [],
        tool_outputs,
        preview_sources,
        office,
    )
    return {
        "brief": LegalBriefOut.model_validate(brief).model_dump(mode="json"),
        "tool_cards": [o.card for o in tool_outputs if o.tool_name != "lookup_local_office"],
        "local_office": office_to_dict(office) if office is not None else None,
        "sources": preview_sources,
        "governing": found.decision.governing,
        "regime_id": found.decision.regime_id,
    }


@router.post("/ask/stream")
async def ask_stream(
    request: AskRequest,
    http_request: Request,
    agent: Annotated[Agent, Depends(get_agent)],
    query_logger: Annotated[QueryLogger, Depends(get_query_logger)],
    guard: Annotated[Guard, Depends(get_guard)],
    breaker: Annotated[CircuitBreaker, Depends(get_breaker)],
    model_agent_factory: Annotated[
        ModelAgentFactory | None, Depends(get_model_agent_factory)
    ] = None,
) -> StreamingResponse:
    """Stage-progressive verified SSE endpoint (`stage` -> `brief` -> verified `delta` -> `done`).

    Never streams unverified LLM tokens: prose reaches the client only after `check_citations`
    and entailment verification complete. Deterministic regime, URSSAF/DINUM tool cards, local
    prefecture, and retrieved official sources stream immediately after retrieval (~1 s).
    """
    if not _STREAM_SEMAPHORE.acquire(blocking=False):
        raise HTTPException(
            503,
            "stream_capacity_exceeded",
            headers={"Retry-After": "5"},
        )
    try:
        admission, tier = _admit_ask_request(request, http_request, guard, breaker, query_logger)
    except BaseException:
        _STREAM_SEMAPHORE.release()
        raise

    started = time.perf_counter()
    graph_input = _build_graph_input(request)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
    cancel_event = threading.Event()

    def _emit(event: str, payload: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (event, payload))

    def _worker() -> None:
        from rag.precedence import get_regime

        def _on_node_update(node_name: str, _patch: Any, acc: dict[str, Any]) -> None:
            if node_name == "route":
                _emit("stage", {"step": "routing", "lang": acc.get("lang", "fr")})
            elif node_name == "clarify":
                regime_id = acc.get("regime_id") or "general"
                regime = get_regime(regime_id)
                _emit(
                    "stage",
                    {
                        "step": "retrieving",
                        "regime_id": regime.id,
                        "regime_label": regime.label,
                    },
                )
            elif node_name == "retrieve":
                prelim = _preliminary_brief_payload(acc)
                if prelim is not None:
                    _emit("brief", prelim)
                _emit("stage", {"step": "drafting"})
            elif node_name == "answer":
                _emit("stage", {"step": "verifying"})

        try:
            selected_agent = _select_agent(request, agent, model_agent_factory)
            traced_stream = getattr(selected_agent, "run_stream", None)
            stream_fn = _resolve_graph_stream(selected_agent)
            accumulated: dict[str, Any] = dict(graph_input)
            if callable(traced_stream):
                accumulated = traced_stream(graph_input, _on_node_update, cancel_event.is_set)
            elif stream_fn is not None:
                for update in stream_fn(graph_input, stream_mode="updates"):
                    if cancel_event.is_set():
                        return
                    if not isinstance(update, dict):
                        continue
                    for node_name, node_patch in update.items():
                        if isinstance(node_patch, dict):
                            accumulated.update(node_patch)
                        _on_node_update(node_name, node_patch, accumulated)
            else:
                if cancel_event.is_set():
                    return
                accumulated = selected_agent(graph_input)
            if cancel_event.is_set():
                return
            if "response" not in accumulated:
                raise RuntimeError("graph completed without response")
            breaker.record_success()
            latency_ms = int((time.perf_counter() - started) * 1000)
            final = _finalize_ask_response(
                accumulated, request, admission, tier, latency_ms, query_logger
            )
            final_dict = final.model_dump(mode="json")
            # Emit post-verification delta only after citation + entailment gates passed.
            _emit(
                "delta",
                {
                    "kind": final.kind,
                    "summary": final_dict["summary"],
                    "sentences": final_dict["sentences"],
                    "blocks": final_dict["blocks"],
                    "sources": final_dict["sources"],
                    "brief": final_dict["brief"],
                },
            )
            _emit("done", final_dict)
        except Exception as exc:
            if cancel_event.is_set():
                return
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
            log.error("streaming agent execution failed: %s", type(exc).__name__)
            _emit("error", {"detail": "upstream_unavailable"})
        finally:
            _STREAM_SEMAPHORE.release()
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=_worker, name="ask-stream-worker", daemon=True).start()

    async def event_generator() -> AsyncIterator[str]:
        try:
            while True:
                if await http_request.is_disconnected():
                    cancel_event.set()
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.25)
                except TimeoutError:
                    continue
                if item is None:
                    break
                event_name, payload = item
                yield _sse_frame(event_name, payload)
        finally:
            cancel_event.set()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
            **_quota_headers(admission),
        },
    )
