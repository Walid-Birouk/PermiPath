"""Silent multi-turn intent extraction for the conversational advisor.

A fast, fail-open LLM call reads `<conversation_history>` + `<user_question>` and returns only
facts the user explicitly stated (nationality, location, salary, employer, job). It
never infers unstated facts. On any failure it returns an empty `ExtractedIntent` and logs only
`extractor_fallback=True` — never raw text (AGENTS.md, rule 5). The graph merges the result
only where the explicit `AskRequest` fields are unset, so API clients keep full control.
"""

import hashlib
import json
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ingestion.manifest import JourneyStage
from tools.runtime import CachedExecutor, ToolError

log = logging.getLogger(__name__)

EXTRACT_PROMPT_VERSION = "extract"
"""Active extractor prompt (`prompts/extract.md`); the v2 content, which adds the `permit_type`
slot extracted from the question AND the history (a permit type stated in an earlier turn still
applies to follow-ups) and the `search_query_fr` standalone French retrieval query."""
EXTRACT_PROMPT_PATH = Path(__file__).parent / "prompts" / f"{EXTRACT_PROMPT_VERSION}.md"
EXTRACTOR_MODEL = "mistral-small-2506"
"""EU-hosted Mistral model for extraction (D-026); overridable via `EXTRACTOR_MODEL`."""
EXTRACTOR_TIMEOUT_S = 2
EXTRACTOR_CACHE_TTL = timedelta(hours=1)
"""Per-turn memoization TTL. In-memory only: extracted facts are user data and must never be
persisted to Postgres (AGENTS.md, rule 5), so the cache key is a SHA-256 of the turn text."""


class ExtractedIntent(BaseModel):
    """Facts explicitly stated by the user; every field optional, unknown fields rejected."""

    model_config = ConfigDict(extra="forbid")

    nationality_iso: str | None = Field(
        default=None, pattern=r"^[A-Za-z]{2}$", description="ISO-3166 alpha-2 code, uppercased."
    )
    location_query: str | None = Field(
        default=None, max_length=80, description="City, postal code or region as stated."
    )
    salary_gross: float | None = Field(default=None, gt=0, description="Gross salary in EUR.")
    salary_period: Literal["monthly", "annual"] | None = None
    salary_cadre: bool | None = None
    employer_query: str | None = Field(
        default=None, max_length=120, description="Employer name, SIREN or SIRET as stated."
    )
    permit_type: (
        Literal[
            "student", "employee", "pluriannual", "visitor", "private_family", "receipt", "other"
        ]
        | None
    ) = Field(
        default=None,
        description="Residence permit type explicitly stated by the user, possibly in an "
        "earlier turn (unlike job_query, it persists across the conversation).",
    )
    tension_mode: Literal["exact_rome", "search_job", "list_region"] | None = None
    job_query: str | None = Field(
        default=None, max_length=80, description="Job title in natural language as stated."
    )
    search_query_fr: str | None = Field(
        default=None,
        max_length=160,
        description=(
            "Standalone French search query resolving follow-ups from history for French "
            "legal/Service-Public retrieval."
        ),
    )
    domain: Literal["immigration", "labor", "civil_status"] | None = Field(
        default=None,
        description=(
            'Content domain of the question: "immigration" (residence permits, work '
            'authorisation, free movement), "labor" (employment contract, working time, '
            'salary), "civil_status" (nationality, naturalisation, marriage, birth). '
            "Only when clearly stated or directly implied by the wording; null when unclear."
        ),
    )
    intent_topic: Literal["rights", "procedure"] | None = Field(
        default=None,
        description=(
            '"rights" for permit eligibility, substantive conditions, required residence/marriage '
            'durations, work rights, or treaty-vs-CESEDA applicability; "procedure" only for '
            "administrative filing steps (where/how to apply, ANEF, documents, fees, filing "
            "windows, appointments); null if unclear."
        ),
    )
    journey_stage: JourneyStage | None = Field(
        default=None,
        description=(
            'Journey stage the question is about ("arriving", "renewing", "working", '
            '"finishing", "job_offer", "settling"), inferred from the wording only; null when '
            "ambiguous. An explicit AskRequest.stage always wins over this field."
        ),
    )


class IntentExtractor(Protocol):
    def extract(
        self, question: str, history: Sequence[tuple[str, str]] = ()
    ) -> ExtractedIntent: ...


def _escape_xml(text: str) -> str:
    """Escape XML delimiters in untrusted data so it cannot break out of prompt tags."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_extract_messages(
    question: str, history: Sequence[tuple[str, str]] = ()
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` with XML-delimited untrusted data blocks."""
    system = EXTRACT_PROMPT_PATH.read_text(encoding="utf-8").strip()
    parts: list[str] = []
    if history:
        turns = "\n".join(
            f"<turn>\n<q>{_escape_xml(q[:400])}</q>\n<a>{_escape_xml(a[:600])}</a>\n</turn>"
            for q, a in history[-6:]
        )
        parts.append(f"<conversation_history>\n{turns}\n</conversation_history>")
    parts.append(f"<user_question>\n{_escape_xml(question)}\n</user_question>")
    return system, "\n\n".join(parts)


class MistralIntentExtractor:
    """EU-hosted Mistral extractor: deterministic (T=0.0), 2s timeout, zero retries, fail-open."""

    def __init__(
        self,
        api_key: str,
        model: str = EXTRACTOR_MODEL,
        temperature: float = 0.0,
        timeout_s: float = EXTRACTOR_TIMEOUT_S,
        max_retries: int = 0,
        cache_ttl: timedelta = EXTRACTOR_CACHE_TTL,
    ) -> None:
        from langchain_mistralai import ChatMistralAI

        chat = ChatMistralAI(
            model=model,
            api_key=api_key,
            temperature=temperature,
            # The SDK only accepts whole seconds, so the timeout constant is an integer.
            timeout=max(1, int(timeout_s)),
            max_retries=max_retries,
        )
        self.model = model
        self._structured = chat.with_structured_output(ExtractedIntent, method="json_schema")
        # In-memory only (no ToolCacheStore): the payload holds user-stated facts, so the
        # cache key is a hash and nothing is written to the database (rule 5).
        self._executor = CachedExecutor(tool_name="extract_intent", ttl=cache_ttl)

    @staticmethod
    def _turn_key(question: str, history: Sequence[tuple[str, str]]) -> str:
        """SHA-256 of the exact turn (question + history): one cache entry per thread turn."""
        raw = json.dumps(
            [question, [[q, a] for q, a in history]], ensure_ascii=False, sort_keys=True
        )
        return "turn:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def extract(self, question: str, history: Sequence[tuple[str, str]] = ()) -> ExtractedIntent:
        def _fetch(_now: datetime) -> dict[str, object]:
            system, user = render_extract_messages(question, history)
            parsed = self._structured.invoke([("system", system), ("human", user)])
            if not isinstance(parsed, ExtractedIntent):
                raise ToolError("unparseable extractor output")
            return parsed.model_dump(mode="json")

        try:
            data = self._executor.run(self._turn_key(question, history), _fetch)
        except Exception:
            # Fail-open: log the flag only, never the raw question or model output (rule 5).
            log.warning("intent extractor fallback", extra={"extractor_fallback": True})
            return ExtractedIntent()
        if data is None:
            return ExtractedIntent()
        try:
            return ExtractedIntent.model_validate(data)
        except ValidationError:
            return ExtractedIntent()
