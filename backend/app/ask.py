"""`POST /ask`: runs the agent graph (`rag.graph`) on one question.

Privacy (AGENTS.md, rule 5): the question is never stored or logged. One `query_logs` row per
request keeps the journey stage, the retrieved chunk ids, latency, token counts and eval flags
(response kind, abstain reason, number of removed sentences, governing source).
"""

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

from app.limits import DatabaseGuard, Guard, Prices
from app.models import DEEPSEEK_MODEL_ID, default_model_id
from app.tracing import Tracing
from ingestion.manifest import JourneyStage
from rag.answer import ANSWER_MODEL

log = logging.getLogger(__name__)
router = APIRouter()

AllowedModel = Literal["deepseek", "zai-glm-5-3", "deepseek-v4-1-flash-1017"]
"""Allowlisted answer models: `deepseek` (direct DeepSeek API, China-hosted, default when
`DEEPSEEK_API_KEY` is set) and the two Mistral-API-hosted EU models (see `app.models`)."""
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


Agent = Callable[[dict[str, Any]], dict[str, Any]]
QueryLogger = Callable[[dict[str, Any]], None]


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
    """The default answerer: the direct DeepSeek API (China-hosted) when `DEEPSEEK_API_KEY`
    is set, else `MistralAnswerer` on the EU-hosted `ANSWER_MODEL`. Raises for a missing key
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
    from rag.extract import MistralIntentExtractor
    from rag.graph import Deps, build_graph
    from rag.local_office import LocalOfficeTool, PostgresOfficeCache
    from rag.retrieval import HybridRetriever
    from rag.rules import RulesTool
    from rag.tracing import TracedEmbedder, text
    from tools.employer import EmployerLookupTool
    from tools.runtime import PostgresToolCache
    from tools.salary import SalaryThresholdTool
    from tools.tension import JobTensionTool, PostgresTensionStore

    tracing = tracing or OFF
    settings = get_settings()
    if settings.mistral_api_key is None:
        # The hybrid retriever's embedder and the intent extractor always run on the
        # Mistral EU API, so the key is required for the graph regardless of which
        # answerer is selected (`default_answerer` may still pick DeepSeek).
        raise RuntimeError("MISTRAL_API_KEY is not set")
    key = settings.mistral_api_key.get_secret_value()
    engine = engine or make_engine(settings.database_url)
    embedder = TracedEmbedder(MistralEmbedder(key), tracing.tracer)
    retriever = HybridRetriever(engine, embedder)
    tool = None if rules == "none" else RulesTool(engine, include_unverified=rules == "all")
    office_tool = LocalOfficeTool(AnnuaireClient(), cache=PostgresOfficeCache(engine))
    tool_cache = PostgresToolCache(engine)
    fallback_answerer = None
    if settings.fallback_answer_model == "deepseek" and settings.deepseek_api_key is not None:
        from rag.answer import DeepSeekAnswerer

        fallback_answerer = DeepSeekAnswerer(settings.deepseek_api_key.get_secret_value())
    graph = build_graph(
        Deps(
            retriever,
            answerer or default_answerer(),
            tool,
            tracing.tracer,
            local_office=office_tool,
            enabled_topics=(
                frozenset(enabled_topics)
                if enabled_topics is not None
                else frozenset(settings.enabled_topics)
            ),
            salary_tool=SalaryThresholdTool(cache=tool_cache),
            employer_tool=EmployerLookupTool(cache=tool_cache),
            tension_tool=JobTensionTool(store=PostgresTensionStore(engine), cache=tool_cache),
            extractor=MistralIntentExtractor(key, model=settings.extractor_model),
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


def _write_log(entry: dict[str, Any]) -> None:
    from sqlalchemy.orm import Session

    from db.models import QueryLog

    with Session(api_engine()) as session, session.begin():
        session.add(QueryLog(**entry))


def get_query_logger() -> QueryLogger:
    return _write_log


def log_entry(state: dict[str, Any], stage: str | None, latency_ms: int) -> dict[str, Any]:
    """Metadata-only log row (rule 5)."""
    response = state["response"]
    found = state.get("search")
    draft = state.get("draft")
    checked = state.get("checked")
    return {
        "journey_stage": stage,
        "retrieved_chunk_ids": [c.id for c in found.chunks] if found else [],
        "latency_ms": latency_ms,
        "prompt_tokens": draft.prompt_tokens if draft else None,
        "completion_tokens": draft.completion_tokens if draft else None,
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


@cache
def _default_guard() -> Guard:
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
    )


def get_guard() -> Guard:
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

    if get_settings().trust_forwarded_for:
        forwarded = http_request.headers.get("x-forwarded-for", "")
        # Rightmost (last) entry: the one appended by the trusted proxy. Client-supplied
        # left entries are spoofable and must never drive the rate-limit identity.
        if last := forwarded.split(",")[-1].strip():
            return last
    return http_request.client.host if http_request.client else "unknown"


@router.post(
    "/ask",
    response_model=AskResponse,
    responses={
        429: {"description": "Daily question limit reached for this visitor (`Retry-After`)."},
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
    admission = guard.admit(client_ip(http_request))
    if admission.outcome != "ok":
        status = 429 if admission.outcome == "rate_limited" else 503
        raise HTTPException(
            status, admission.outcome, headers={"Retry-After": str(admission.retry_after_s)}
        )
    if retry_after := breaker.retry_after():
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
            }
        )
    except HTTPException:
        raise
    except Exception as exc:
        breaker.record_failure()
        # Log only the error class, never the question text (AGENTS.md, rule 5).
        log.error("agent execution failed: %s", type(exc).__name__)
        raise HTTPException(503, "upstream_unavailable", headers={"Retry-After": "30"}) from None
    breaker.record_success()
    latency_ms = int((time.perf_counter() - started) * 1000)
    try:
        query_logger(log_entry(state, request.stage, latency_ms))
    except Exception:  # logging must not fail the answer
        log.exception("query log write failed")
    return AskResponse.model_validate(state["response"])
