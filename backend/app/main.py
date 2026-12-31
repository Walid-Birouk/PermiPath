"""FastAPI application entry point."""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.ask import get_agent
from app.ask import router as ask_router
from app.changelog import router as changelog_router
from app.config import get_settings
from app.eligibility import router as eligibility_router
from app.feedback import router as feedback_router
from app.locations import router as locations_router
from app.models import router as models_router
from app.retention import retention_loop, run_retention_pass
from app.runtime import api_engine, get_guard
from app.tracing import shutdown_default_tracing
from app.usage import router as usage_router

# Uvicorn configures only its own loggers; this one reaches the host's log stream.
log = logging.getLogger("uvicorn.error")


def _configure_app_logging() -> None:
    """Route the "app" logger hierarchy to the terminal at INFO level.

    Uvicorn's logging config attaches handlers only to its own loggers, so without
    this, INFO records from app modules (e.g. the metadata-only eligibility log
    line) are dropped: the root logger's last-resort handler emits WARNING+ only.
    A handler on the "app" logger keeps logger names intact (tests assert on them)
    and uvicorn output unduplicated.
    """
    app_log = logging.getLogger("app")
    app_log.setLevel(logging.INFO)
    if not app_log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
        app_log.addHandler(handler)


class HealthResponse(BaseModel):
    status: str


def warm_up() -> None:
    """Build the cached agent and guard now, so the first `/ask` does not pay for importing
    LangGraph and the Mistral client (D-024). Raises when they cannot be built (for example
    `MISTRAL_API_KEY` unset): the server then fails to start instead of failing on `/ask`."""
    started = time.perf_counter()
    get_agent()
    get_guard()
    log.info("agent built at startup in %.1f s", time.perf_counter() - started)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log.info(
        "effective enabled_topics: %s",
        ",".join(settings.enabled_topics) or "none",
    )
    if settings.fallback_answer_model:
        log.info("fallback answer model enabled: %s", settings.fallback_answer_model)
    # Periodic retention (rule 5, D-044): one pass at startup (query_logs > 30d, stale
    # usage_counters, expired tool/office cache rows), then the scheduled loop. Runs in a
    # worker thread and never blocks startup on failure.
    try:
        summary = await asyncio.to_thread(run_retention_pass, api_engine())
        if summary.total:
            log.info(
                "startup retention purge deleted query_logs=%d usage_counters=%d"
                " tool_cache=%d office_cache=%d",
                summary.query_logs,
                summary.usage_counters,
                summary.tool_cache,
                summary.office_cache,
            )
    except Exception:
        log.exception("startup retention purge failed")
    purge_task = asyncio.create_task(retention_loop())
    try:
        if settings.warm_start:
            warm_up()
        yield
    finally:
        purge_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await purge_task
        # Sends traces still buffered (the SDK batches in the background).
        shutdown_default_tracing()


def create_app() -> FastAPI:
    _configure_app_logging()
    settings = get_settings()
    application = FastAPI(title="PermiPath API", version="0.1.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-API-Key", "Authorization"],
    )

    @application.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        # Deliberately touches no external dependency: it is polled during cold starts
        # and by the keep-alive job, and must stay cheap.
        return HealthResponse(status="ok")

    application.include_router(ask_router)
    application.include_router(feedback_router)
    application.include_router(models_router)
    application.include_router(locations_router)
    application.include_router(usage_router)
    application.include_router(changelog_router)
    application.include_router(eligibility_router)
    return application


app = create_app()
