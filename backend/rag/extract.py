"""Silent multi-turn turn-delta extraction for the conversational advisor.

A fast, fail-open LLM call reads `<known_profile>` + `<active_topic>` + the last turns of
`<conversation_history>` + `<user_question>` and returns a `rag.turn_state.TurnDelta`: ONLY
what this turn states, changes or negates (profile patch, frame subject, tools). It never
infers unstated facts. On any failure it returns an empty `TurnDelta` and logs only
`extractor_fallback=True` — never raw text (AGENTS.md, rule 5). The graph merges the delta
through `rag.turn_state.reduce_turn_state`, where explicit `AskRequest` fields always win.

Provider policy: silent turn-delta extraction runs on the DeepSeek direct API,
model `deepseek-flash` (DeepSeek-V4.1-Flash) with thinking mode explicitly disabled
(`"thinking": {"type": "disabled"}`), temperature 0 and a tight `max_tokens`.

The system prompt is 100% STATIC (byte-identical for every turn, read from
`prompts/extract-v3.md` with no interpolation) so the provider's prefix cache hits; all
per-turn state travels in the user message as escaped XML blocks.
"""

import hashlib
import json
import logging
import os
import random
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ingestion.manifest import JourneyStage
from rag._http import post_chat
from rag.answer import DEEPSEEK_BASE_URL, DEEPSEEK_MODEL
from rag.turn_state import AllowedPermitType, TurnDelta
from tools.runtime import CachedExecutor, ToolError

log = logging.getLogger(__name__)

EXTRACT_PROMPT_VERSION = "extract-v3"
"""Active extractor prompt (`prompts/extract-v3.md`); emits `rag.turn_state.TurnDelta` and
keeps the system prompt byte-identical for provider prefix caching."""
EXTRACT_PROMPT_PATH = Path(__file__).parent / "prompts" / f"{EXTRACT_PROMPT_VERSION}.md"
EXTRACTOR_MODEL = DEEPSEEK_MODEL
"""Default extractor model (`deepseek-flash`); overridable via `EXTRACTOR_MODEL`."""
EXTRACTOR_TIMEOUT_S = 2
EXTRACTOR_MAX_TOKENS = 300
"""Tight output cap for the TurnDelta JSON (DeepSeek extractor)."""
EXTRACTOR_CACHE_TTL = timedelta(hours=1)
"""Per-turn memoization TTL. In-memory only: extracted facts are user data and must never be
persisted to Postgres (AGENTS.md, rule 5), so the cache key is a SHA-256 of the turn inputs."""
_THINKING_DISABLED: dict[str, Any] = {"type": "disabled"}
"""Top-level `thinking` payload sent on DeepSeek direct-API calls: thinking mode disabled."""


def _deepseek_api_key() -> str | None:
    """Resolve the DeepSeek API key: `DEEPSEEK_API_KEY` OS env first (tests monkeypatch it),
    then `.env` via Settings."""
    env_key = os.environ.get("DEEPSEEK_API_KEY")
    if env_key:
        return env_key
    try:
        from app.config import get_settings

        key = get_settings().deepseek_api_key
        if key is not None:
            return key.get_secret_value()
    except Exception:
        pass
    return None


def _mistral_api_key() -> str | None:
    """Resolve the Mistral API key: `MISTRAL_API_KEY` OS env first, then `.env` via Settings."""
    env_key = os.environ.get("MISTRAL_API_KEY")
    if env_key:
        return env_key
    try:
        from app.config import get_settings

        key = get_settings().mistral_api_key
        if key is not None:
            return key.get_secret_value()
    except Exception:
        pass
    return None


def _deepseek_model() -> str:
    """DeepSeek model id: `DEEPSEEK_MODEL` OS env first, then `.env` via Settings, then the
    pinned `deepseek-flash` (DeepSeek-V4.1-Flash)."""
    env_val = os.environ.get("DEEPSEEK_MODEL", "")
    if env_val:
        return env_val
    try:
        from app.config import get_settings

        configured = get_settings().deepseek_model
        if configured:
            return configured
    except Exception:
        pass
    return DEEPSEEK_MODEL


def _deepseek_base_url() -> str:
    """DeepSeek OpenAI-compatible base URL: `DEEPSEEK_BASE_URL` env override, else the pinned
    `https://api.deepseek.com`."""
    return os.environ.get("DEEPSEEK_BASE_URL", "").strip() or DEEPSEEK_BASE_URL


# ---------------------------------------------------------------------------
# Legacy ExtractedIntent schema (kept for MistralIntentExtractor back-compat/tests)
# ---------------------------------------------------------------------------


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
    permit_type: AllowedPermitType | None = Field(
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
    """Extractor protocol (Phase 2): returns the `TurnDelta` for one turn, optionally aware
    of the conversation state (`known_profile`, `active_topic` as plain-text summaries)."""

    def extract(
        self,
        question: str,
        history: Sequence[tuple[str, str]] = (),
        known_profile: str = "",
        active_topic: str = "",
    ) -> TurnDelta: ...


def _escape_xml(text: str) -> str:
    """Escape XML delimiters in untrusted data so it cannot break out of prompt tags."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _prompt_digest(path: Path | None = None) -> str:
    """SHA-256 hex digest of the active extractor prompt file."""
    target = path or EXTRACT_PROMPT_PATH
    return hashlib.sha256(target.read_bytes()).hexdigest()


def render_extract_messages(
    question: str,
    history: Sequence[tuple[str, str]] = (),
    known_profile: str = "",
    active_topic: str = "",
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` for the TurnDelta extractor.

    The system prompt is the STATIC `prompts/extract-v3.md` content (byte-identical on every
    call — no f-string interpolation — so the provider's prefix cache hits). All per-turn
    state goes into the user message as escaped XML blocks: `<known_profile>`,
    `<active_topic>`, `<conversation_history>` (last 3 turns, q<=400 / a<=600 chars) and
    `<user_question>`.
    """
    system = EXTRACT_PROMPT_PATH.read_text(encoding="utf-8").strip()
    parts: list[str] = [
        f"<known_profile>\n{_escape_xml(known_profile)}\n</known_profile>",
        f"<active_topic>\n{_escape_xml(active_topic)}\n</active_topic>",
    ]
    if history:
        turns = "\n".join(
            f"<turn>\n<q>{_escape_xml(q[:400])}</q>\n<a>{_escape_xml(a[:600])}</a>\n</turn>"
            for q, a in history[-3:]
        )
        parts.append(f"<conversation_history>\n{turns}\n</conversation_history>")
    parts.append(f"<user_question>\n{_escape_xml(question)}\n</user_question>")
    return system, "\n\n".join(parts)


class DeepSeekIntentExtractor:
    """Default extractor: DeepSeek direct API, model `deepseek-flash` (DeepSeek-V4.1-Flash).

    Deterministic (T=0), `max_tokens=300`, thinking mode EXPLICITLY disabled via
    `"thinking": {"type": "disabled"}`, `response_format` json_object, 2 s
    timeout, 0 retries, fail-open to an empty `TurnDelta`. The in-memory SHA-256 turn cache
    (like the legacy extractor) is never persisted (AGENTS.md, rule 5).
    """

    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = EXTRACTOR_MAX_TOKENS,
        timeout_s: float = EXTRACTOR_TIMEOUT_S,
        max_retries: int = 0,
        cache_ttl: timedelta = EXTRACTOR_CACHE_TTL,
        client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        import httpx2

        self.provider = "deepseek"
        self.model = model or _deepseek_model()
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._max_retries = max_retries
        self._sleep = sleep
        self._jitter = jitter or (lambda d: random.uniform(d * 0.5, d))
        self._client = client or httpx2.Client(
            base_url=(base_url or _deepseek_base_url()).rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )
        # In-memory only (no ToolCacheStore): the payload holds user-stated facts, so the
        # cache key is a hash and nothing is written to the database (rule 5).
        self._executor = CachedExecutor(tool_name="extract_turn_delta", ttl=cache_ttl)

    @staticmethod
    def _turn_key(
        question: str,
        history: Sequence[tuple[str, str]],
        known_profile: str,
        active_topic: str,
        prompt_digest: str | None = None,
    ) -> str:
        """SHA-256 of the exact turn inputs (prompt digest + question + history + state):
        one cache entry per thread turn, invalidated automatically when the prompt changes."""
        digest = prompt_digest if prompt_digest is not None else _prompt_digest()
        raw = json.dumps(
            [digest, question, [[q, a] for q, a in history], known_profile, active_topic],
            ensure_ascii=False,
            sort_keys=True,
        )
        return "turn:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def extract(
        self,
        question: str,
        history: Sequence[tuple[str, str]] = (),
        known_profile: str = "",
        active_topic: str = "",
    ) -> TurnDelta:
        def _fetch(_now: datetime) -> dict[str, object]:
            system, user = render_extract_messages(question, history, known_profile, active_topic)
            body = post_chat(
                self._client,
                {
                    "model": self.model,
                    "temperature": self.temperature,
                    "max_tokens": self.max_tokens,
                    "response_format": {"type": "json_object"},
                    "thinking": _THINKING_DISABLED,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
                max_retries=self._max_retries,
                sleep=self._sleep,
                jitter=self._jitter,
            )
            content = ""
            choices = body.get("choices") or []
            if choices:
                content = str((choices[0].get("message") or {}).get("content") or "").strip()
            parsed = TurnDelta.model_validate_json(content) if content else None
            if parsed is None:
                raise ToolError("unparseable extractor output")
            return parsed.model_dump(mode="json")

        try:
            data = self._executor.run(
                self._turn_key(question, history, known_profile, active_topic), _fetch
            )
        except Exception:
            # Fail-open: log the flag only, never the raw question or model output (rule 5).
            log.warning("intent extractor fallback", extra={"extractor_fallback": True})
            return TurnDelta()
        if data is None:
            return TurnDelta()
        try:
            return TurnDelta.model_validate(data)
        except ValidationError:
            return TurnDelta()


def default_extractor() -> IntentExtractor:
    """Default extractor factory: `DeepSeekIntentExtractor` (`deepseek-flash`, thinking
    disabled). Raises when `DEEPSEEK_API_KEY` is unset."""
    deepseek_key = _deepseek_api_key()
    if not deepseek_key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    return DeepSeekIntentExtractor(deepseek_key)
