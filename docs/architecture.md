# Architecture

PermiPath answers questions about French residence permits, work authorisations and
immigration procedures from official sources only, with article-level citations. This document describes the production
engine — one engine, two surfaces (`POST /ask` and `POST /eligibility/check`). Decisions and
their reasons are in `decisions.md`; measured results are in `eval-results.md`.

## Components

| Component | Module | Role |
|---|---|---|
| API `/ask` | `backend/app/ask.py` | `POST /ask`: validates the request, enforces rate/spend guards and an upstream circuit breaker, runs the graph, writes one `query_logs` row (30-day retention, D-044). |
| Auth | `backend/app/supabase_auth.py` | Verifies the Supabase Auth Bearer JWT against `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` (JWKS cache); `sub` selects the account rate-limit tier (D-044). Accounts themselves live in Supabase Auth (`@supabase/ssr` on the frontend). |
| Feedback | `backend/app/feedback.py` | `POST /feedback`: per-IP-throttled first thumbs vote on a `query_logs` row, bound to the caller by the HMAC `feedback_token` from `/ask` (401 invalid token, 409 on repeat, 404 unknown/purged, 503 write failure) (D-044). |
| Retention | `backend/app/retention.py` | 30-day rolling purge of `query_logs`, at startup and every 6 h (D-044). |
| API `/eligibility/check` & brand auth | `backend/app/eligibility.py`, `app/brands.py`, `app/schemas/eligibility.py` | Brand-scoped structured eligibility verdict on the same engine (fail-closed `X-API-Key` brand auth; D-030). |
| Agent graph | `backend/rag/graph.py` | LangGraph `StateGraph`; wires the nodes below. |
| Silent intent extractor | `backend/rag/extract.py` (`extract.md` prompt) | `mistral-small-2506` extracts nationality, location, salary, employer, job and permit type; explicit request fields always win. |
| Scope & PII guardrails | `backend/guardrails/scope.py`, `guardrails/injection.py`, `guardrails/pii.py` | Pre-API PII redaction, prompt-injection detection (with NFKC/`Cf` normalisation and echo-command checks), scope routing (refuse/handoff), personal-question flag. |
| Nationality / regimes | `backend/guardrails/nationality.py`, `rag/precedence.py`, `sources/regimes.yaml` | Data-driven regime precedence (DZ/TN/MA/EU/CESEDA): which source governs and the order of sources (D-017, D-029). Algerian only on an explicit mention. |
| Retrieval | `backend/rag/retrieval.py`, `rag/search.py`, `rag/fusion.py` | Full-text and vector rankings (`hnsw.ef_search >= 100`) fused with RRF, metadata filters (D-016), acronym expansion (statutory French terms for VLS-TS, RECE, …), per-source diversity cap (`MAX_PER_SOURCE = 4`) and separate case-law fetch (`CASE_LAW_CANDIDATES`). |
| Rules tool | `backend/rag/rules.py`, `ingestion/rules.py`, `sources/rules.yaml` | Read-only lookup of verified, sourced figures, deadlines, fees and documents (D-019, D-027). |
| Deterministic zero-auth tools | `backend/tools/salary.py` (URSSAF Publicodes), `tools/tension.py` (Arrêté 21 mai 2025), `tools/employer.py` (Recherche d'Entreprises), `rag/local_office.py` (API Géo + Annuaire), `tools/runtime.py` (payload quarantine) | Cached, circuit-broken official-API facts (D-029). |
| Answer | `backend/rag/answer.py`, `rag/prompts/answer.md` | Structured answer from the answer model (default `deepseek-flash` on the direct DeepSeek API, CN, when `DEEPSEEK_API_KEY` is set, else the Mistral EU model — `GET /models`); system/user role separation with XML-escaped data blocks; strips inline `(S*)` labels before display (`_strip_inline_labels`). |
| Citation check | `backend/rag/citations.py` | Mechanical citation matching and figure check: removes sentences without valid citations or with figures absent from the cited chunks (digits or French number words in the source). |
| Abstain gate | `backend/rag/abstain.py` | No retrieval, model declined, or no supported sentence. |
| Tracing | `backend/app/tracing.py`, `rag/tracing.py` | One typed Langfuse observation per node; no text exported in production (`TRACING_MODE=metadata`, D-021). |
| Rate & spend guardrails | `backend/app/limits.py` | Two-tier daily question limit on `/ask` (D-044): an optional `Authorization: Bearer <supabase-jwt>` header selects the tier — anonymous `DAILY_QUESTION_LIMIT=10` per UTC day (day-salted HMAC of the IP), account `ACCOUNT_DAILY_QUESTION_LIMIT=100` per UTC day (day-salted HMAC of `"{brand}:user:{sub}"`). 429/503 keep the body `{"detail": outcome}` and add `X-Quota-Limit`/`X-Quota-Used`/`X-Quota-Remaining` headers; a 200 adds the optional `quota` field and `query_log_id`. Monthly spend cap before any model call (D-020); `/eligibility/check` keeps its per brand+IP counter (D-030). Client IP: rightmost `X-Forwarded-For` when `TRUST_FORWARDED_FOR=true`, or `X-Client-IP` only when `X-Proxy-Secret` matches `INTERNAL_PROXY_SECRET` (`app.ask.client_ip`). |
| Fixed texts | `backend/guardrails/texts.yaml` | Notices and refuse / handoff / abstain responses (FR, EN; wording approved by the maintainer). |

## Request flow

```mermaid
flowchart TD
    Q([POST /ask]) --> route
    route -- out of scope --> refuse([refuse])
    route -- urgent or personal-legal --> handoff([handoff])
    route -- in scope --> extract
    extract --> clarify
    clarify -- vague renewal --> orient([orient])
    clarify --> eligibility
    eligibility --> retrieve
    retrieve -- nothing found --> abstain([abstain])
    retrieve --> answer
    answer --> check_citations
    check_citations -- no supported sentence or model declined --> abstain
    check_citations --> respond([respond])
```

| Node | Input | Output |
|---|---|---|
| `route` | question | scope decision; answer language (requested, else detected) |
| `extract` | question, request fields | silent `mistral-small-2506` extraction: nationality, location, salary, employer, job, permit type (explicit request fields always win) |
| `clarify` | question, requested nationality | nationality: `algerian`, `other` or `unknown` |
| `orient` | question, requested fields | orientation reply for a vague renewal, with structured `missing_context` (D-031) |
| `eligibility` | question, nationality | verified rows of the rules table |
| `retrieve` | question, nationality, date | chunks after precedence and per-source diversity; governing source |
| `answer` | question, chunks, rules, precedence decision | sentences, each citing source labels (`S1`..) or rule labels (`R1`..); optional `missing_context` and user-voice `follow_ups` (D-031) |
| `check_citations` | sentences, chunks | kept and removed sentences; abstain reason |
| `respond` | kept sentences | numbered sources with links, in-force date, date checked; notices |
| `refuse`, `handoff`, `abstain` | scope reason or abstain reason | fixed text; for `abstain`, the best official page found |

Every response starts its notices with "not legal advice". An answer about an Algerian national
states that the agreement governs; an answer whose nationality is unknown says that Algerian
nationals fall under the agreement.

## Retrieval and precedence

1. The question is embedded once with `mistral-embed`.
2. Two rankings over `chunks`, 50 candidates each: Postgres full-text (`french`, stemmed terms
   joined with OR, plus acronym expansion) and pgvector cosine. Both apply the filters:
   nationality scope, in force on the question date, prefecture.
3. Reciprocal Rank Fusion, k = 60, lexical weight 0.5, vector weight 1.0.
4. Precedence and diversity (`rag/precedence.py`, `rag/search.py`): a treaty-regime
   residence-rights question retrieves the governing treaty and case law separately and ranks
   them first; a per-source cap (`MAX_PER_SOURCE = 4`) keeps one source from crowding out the
   rest. Which source governs comes from `sources/regimes.yaml` (DZ/TN/MA/EU/CESEDA), not
   hardcoded rules.

## Answer and citation check

The model receives the question and the sources labelled `S1` to `S10`, and returns
`{declined, sentences: [{text, source_ids}], missing_context, follow_ups}` (`json_schema`
structured output). Labels are mapped back to chunk ids and stripped from the displayed
sentences (`rag/answer.py`). A sentence is shown only if it cites retrieved chunks and every
figure it states appears in the title or text of a cited chunk (digits, or French number words
in the source). Removed sentences are counted in the log, never shown.

## `POST /eligibility/check` — one engine, two surfaces

`backend/app/eligibility.py` serves the structured Hiring Pre-Check used by the frontend
`/check` page (`/api/check` proxy). A check runs the same pipeline as `/ask` — PII and
injection guardrails first, then data-driven regime precedence (`sources/regimes.yaml`),
hybrid retrieval, the verified rules table and the deterministic tools — and returns a
schema-stable verdict (governing regime, recommended permit, per-check outcomes for salary
thresholds, job tension, employer and local office, sources with in-force dates).

- **Brand auth (fail closed):** the route requires a valid `X-API-Key` (constant-time
  compare on bytes, `app/brands.py`) and runs as the matching brand; when `BRAND_API_KEYS`
  is unset or empty it returns `403 brand_auth_not_configured` instead of falling back to
  an implicit `brand_id="dev"` (audit H3). `POST /ask` stays anonymous (`brand_id="b2c"`).
- **Rate limits:** the daily counter is scoped to `HMAC(day_key, "{brand}:{canonical ip}")`
  (IPv4-mapped IPv6 collapsed to IPv4, IPv6 aggregated to its /64), so B2B and B2C traffic
  never collide, IPv6 rotation cannot multiply an anonymous tier, and no brand id or IP is
  stored raw; eligibility tokens count through the same `query_logs` row and spend cap as
  `/ask` (D-030).
- **Privacy:** one metadata-only log row per check (brand, regime, verdict, latency, tokens,
  retrieved chunk ids) — never salary, SIREN, location, job title or the raw payload.

## Data and privacy

| Store | Content |
|---|---|
| `chunks` | Official sources: text, metadata, `tsv`, `embedding` (Postgres + pgvector). |
| `rules` | Sourced facts (`sources/rules.yaml`): value, verbatim quote, source, verification. |
| `query_logs` | Per request (30-day rolling retention, purged by `app/retention.py`): tier (`anon`/`account`), question text, rewritten query, top score, cited sources, outcome, thumbs feedback, journey stage, retrieved chunk ids, latency, token counts, eval flags. RLS enabled, client roles revoked (D-044, AGENTS.md rule 5). No IP, no account id. |
| `usage_counters` | Daily per-visitor / per-brand HMAC counters and spend-cap state. Enforcement-only and self-purging, never exposed via `GET /usage`. |
| `analytics_daily` | Aggregate counts only: `day`/`visitors`/`questions`/`refused` (D-043). RLS enabled. |
| `office_cache` | Cached prefecture office lookups (API Géo + Annuaire). |
| `tool_cache` | Cached deterministic-tool payloads (quarantined and sanitised, `tools/runtime.py`). |
| `tension_jobs` | Regional shortage jobs from *Arrêté du 21 mai 2025* (1,300 rows, D-029). |

The only user text stored anywhere is the question text (and retrieval diagnostics) in
`query_logs`, kept at most 30 days and auto-purged (D-044); the `/ask` UI asks users not to
enter full names or ID numbers. The anonymous visitor identity is a day-salted HMAC of the
IP, never the IP itself; the account counter key is a day-salted HMAC of
`"{brand}:user:{sub}"` (D-044). Account PII lives only in Supabase Auth — no local `users`
table. The agent has no write action outside `query_logs`; the rules tool runs one SELECT.
