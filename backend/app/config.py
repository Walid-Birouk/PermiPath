"""Application settings, loaded from environment variables (see `.env.example`)."""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Repository-root `.env`, used for local runs outside Docker. Absent inside the container.
ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Runtime configuration. Every value comes from the environment or a `.env` file."""

    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore", env_ignore_empty=True)

    database_url: str = Field(
        description="Postgres connection URL. `postgresql://` is normalised to psycopg 3.",
    )
    db_pool_size: int = Field(default=4, ge=1)
    """SQLAlchemy steady-state connection pool size for the API engine."""
    db_max_overflow: int = Field(default=4, ge=0)
    """Extra burst connections allowed above `db_pool_size` for the API engine."""
    db_statement_timeout_ms: int = Field(default=15_000, ge=0)
    """Per-statement Postgres timeout (ms) for API connections; 0 disables `options`."""
    db_idle_in_transaction_timeout_ms: int = Field(default=30_000, ge=0)
    """Idle-in-transaction Postgres timeout (ms) for API connections; 0 disables `options`."""
    mistral_api_key: SecretStr | None = None
    deepseek_api_key: SecretStr | None = None
    deepseek_model: str = "deepseek-flash"
    """Active direct-API DeepSeek model, checked against the live
    `GET https://api.deepseek.com/models` listing (2026-12-08: `deepseek-flash`,
    DeepSeek-V4.1-Flash): the retired `deepseek-chat` / `deepseek-reasoner` aliases must
    never be used."""
    typesafe_api_key: SecretStr | None = None
    """TypeSafe (Jev System One) API key. When set, `rag.jev_router.enabled()` is True and the
    router (triage + dual-regime retrieval) activates (D-040); the post-retrieval Score
    reranker additionally needs `jev_rerank_enabled` (D-040 addendum, off by default).
    Loaded from `.env` via pydantic-settings — no manual shell export needed."""
    jev_router_disabled: bool = False
    """Set `JEV_ROUTER_DISABLED=1` to force-disable the Jev router even when a key is present
    (unit tests, debugging)."""
    jev_rerank_enabled: bool = False
    """Opt-in for the post-retrieval Jev `Score` reranker (D-040 addendum): OFF by default —
    set `JEV_RERANK_ENABLED=1` to re-enable chunk pruning after fusion. Upfront triage
    (route, handoff override, extract skip) stays active whenever the router is enabled."""
    jev_model: str = "jev-1.14.0"
    """System One model used by `rag.jev_router` (pinned by the 2026-12-11 A/B benchmark,
    evals/bench/). Override with `JEV_MODEL`."""
    regime_pack_enabled: bool = False
    """Opt-in for the deterministic Regime Pack CAG layer (`rag.regime_pack`): pack chunks of
    the active regime are merged into hybrid retrieval, deduplicated by chunk id. OFF by
    default; enable with `REGIME_PACK_ENABLED=1`."""
    two_tier_entailment_enabled: bool = False
    """Opt-in for the two-tier faithfulness gate (`rag.entailment`): a fast System 1 Noul per
    claim sentence, escalating only mid-band probabilities to the `deepseek-flash` judge.
    OFF by default — enable with `TWO_TIER_ENTAILMENT_ENABLED=1`."""
    gemini_api_key: SecretStr | None = None
    """Optional Gemini API key for the `gemini-decision-1` fast entailment tier."""
    entailment_fast_provider: str = "auto"
    """Fast tier of the two-tier gate: `auto` (gemini-decision-1 when GEMINI_API_KEY is set,
    falling back to jev-1.14.0), `gemini`, or `jev`."""
    entailment_uncertain_low: float = 0.20
    """Noul P(supported) at or below this is unsupported without escalation."""
    entailment_uncertain_high: float = 0.80
    """Noul P(supported) at or above this is supported without escalation."""
    extractor_model: str = "deepseek-flash"
    """Default silent intent/delta extractor model: DeepSeek Flash (thinking disabled) — Mistral
    is reserved for embeddings only."""
    context_model: str = "mistral-small-2506"
    """Mistral model for ingestion-time contextual retrieval prefixes."""
    piste_client_id: str | None = None
    piste_client_secret: SecretStr | None = None
    daily_question_limit: int = Field(default=10, ge=1)
    """Questions per anonymous visitor per UTC day (visitor = salted hash of the client IP,
    D-020). Logged-in accounts get `account_daily_question_limit` instead."""
    account_daily_question_limit: int = Field(default=100, ge=1)
    """Questions per UTC day for a logged-in account (two-tier limit, D-020)."""
    monthly_spend_cap_eur: float = Field(default=5.0, gt=0)
    """`/ask` pauses for the rest of the month once the estimated spend reaches this."""
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    """Allowed browser origins: a JSON list (`["https://a.app"]`), comma-separated URLs or one
    URL. Trailing slashes are removed (a browser's Origin header never has one)."""
    ip_hash_secret: SecretStr | None = None
    """Secret for the daily visitor hash. Unset: a random secret per process (counts reset on
    restart); set it in production."""
    supabase_url: str | None = None
    """Supabase project URL, e.g. https://<project-ref>.supabase.co. The backend verifies
    Auth Bearer JWTs against `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`
    (`app/supabase_auth.py`); account PII itself stays in Supabase Auth (AGENTS.md rule 5).
    Unset: any presented Authorization header is unverifiable and treated as anonymous."""
    trust_forwarded_for: bool = False
    """Read the client IP from the rightmost (proxy-appended) `X-Forwarded-For` entry
    (behind the host's proxy); client-supplied left entries are spoofable and never drive
    the rate-limit identity."""
    internal_proxy_secret: SecretStr | None = None
    """Shared secret between the Next.js frontend proxy and this backend. When set, a
    request whose `X-Proxy-Secret` header matches it (`hmac.compare_digest`) is trusted
    to carry the real client IP in `X-Client-IP` (see `app.ask.client_ip`); direct
    callers cannot spoof that header without the secret."""
    warm_start: bool = False
    """Build the agent and the request guard at server start instead of on the first `/ask`
    (D-024). Production: true. Requires `MISTRAL_API_KEY`: startup fails without it."""
    # Mistral list prices (USD per million tokens, verified against
    # https://docs.mistral.ai/inference/pricing), counted 1:1 as EUR by the spend cap (D-020).
    # Chat defaults target `mistral-5-flash` ($0.21/M input, $0.60/M output) and
    # `mistral-embed` ($0.10/M input). Override via env vars if your invoice differs.
    price_chat_input_per_m: float = Field(default=0.21, ge=0)
    price_chat_output_per_m: float = Field(default=0.6, ge=0)
    price_embed_input_per_m: float = Field(default=0.1, ge=0)
    tracing_mode: Literal["off", "full", "metadata"] = "off"
    """Langfuse tracing (D-021): `full` in development and evals, `metadata` (no text) in
    production."""
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "https://cloud.langfuse.com"
    """EU region by default."""
    langfuse_environment: str = "development"
    enabled_topics: Annotated[list[str], NoDecode] = Field(default_factory=list)
    """Optional `OUT_OF_SCOPE` guardrail topics unlocked once their official sources are indexed
    (e.g. `["naturalisation", "family_reunification", "other_permit"]`; D-029). Empty by default
    (core residence/work journey); production unlocks all three via render.yaml (D-032)."""
    fallback_answer_model: Literal["deepseek"] | None = None
    """Optional fallback answerer on the direct DeepSeek API (separate budget from Mistral),
    used when the primary Mistral answerer raises — provider-outage resilience (D-033). Requires
    DEEPSEEK_API_KEY. Off by default; local compose sets it, production does not."""
    brand_api_keys: Annotated[dict[str, SecretStr], NoDecode] = Field(default_factory=dict)
    """Per-brand API keys for B2B access to brand-scoped routes (D-030), parsed from
    `BRAND_API_KEYS=brand1:key1,brand2:key2`. Empty or unset: brand-scoped routes FAIL
    CLOSED with `403 brand_auth_not_configured` (`app.brands`) — there is no implicit "dev"
    brand; local stacks configure a dev pair (compose sets `dev:dev`). Brand ids are slugs;
    keys are secrets compared in constant time on bytes."""

    @field_validator("brand_api_keys", mode="before")
    @classmethod
    def _parse_brand_api_keys(cls, value: object) -> object:
        if isinstance(value, str):
            items: list[str] = []
            for pair in value.split(","):
                cleaned = pair.strip()
                if not cleaned:
                    continue
                brand, separator, key = cleaned.partition(":")
                if not separator or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", brand) or not key:
                    raise ValueError(
                        f"invalid BRAND_API_KEYS entry {cleaned!r}; expected 'brand:key'"
                    )
                items.append(f"{brand}:{key.strip()}")
            value = items
        if isinstance(value, list):
            keys: dict[str, str] = {}
            for pair in value:
                brand, _, key = str(pair).partition(":")
                if key:
                    keys[brand] = key
            return keys
        return value

    @field_validator("enabled_topics", mode="before")
    @classmethod
    def _parse_enabled_topics(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            items = json.loads(text) if text.startswith("[") else text.split(",")
        else:
            items = value
        if isinstance(items, list):
            return [str(t).strip().strip("'\"") for t in items if str(t).strip()]
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            items = json.loads(text) if text.startswith("[") else text.split(",")
        else:
            items = value
        if isinstance(items, list):
            return [str(o).strip().strip("'\"").rstrip("/") for o in items if str(o).strip()]
        return value

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, value: str) -> str:
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value.removeprefix(prefix)
        return value

    @field_validator("supabase_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance (cached; call `cache_clear()` in tests)."""
    return Settings()
