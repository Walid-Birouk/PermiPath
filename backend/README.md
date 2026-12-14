# PermiPath backend

FastAPI and LangGraph RAG/agent service answering questions about French immigration (residence permits, visas, work authorisations, bilateral regimes DZ/TN/MA, and EU/EEA/Swiss free movement), grounded exclusively in official sources and cited at article level. Answers are bilingual (FR/EN); code and documentation are in English. One engine powers two surfaces: `POST /ask` (and SSE `POST /ask/stream`) for end users, and `POST /eligibility/check` for B2B hiring pre-checks.

See the root [README.md](../README.md) and [docs/architecture.md](../docs/architecture.md) for the system-level overview.

## Stack

Python 3.12 (managed with `uv`), FastAPI, Pydantic v2, `pydantic-settings`, SQLAlchemy 2, `psycopg` 3, `pgvector`, LangGraph, Langfuse (tracing), TypeSafe Jev (System One triage), `httpx`, and `PyJWT[crypto]` (JWKS). Database and authentication run on Supabase Postgres (EU) and Supabase Auth.

## Layout

| Path | Responsibility |
| --- | --- |
| [app/](app/) | HTTP layer: `main.py` (app factory, CORS, lifespan), `ask.py` (`/ask`, `/ask/stream`, `/quota`, rate and spend guards, circuit breaker, IP hashing, query logging), `eligibility.py`, `brands.py`, `schemas/` (`/eligibility/check`, `X-API-Key`), `supabase_auth.py` (JWKS JWT), `limits.py`, `usage.py`, `feedback.py`, `locations.py`, `changelog.py`, `models.py`, `config.py`, `tracing.py`, `retention.py` (30-day purge). |
| [rag/](rag/) | Agent graph and verification: `graph.py` (LangGraph `StateGraph`), `turn_state.py` (two-slot `CaseProfile` vs comparative `TopicFrame` and compiled `TurnPlan`), `jev_router.py` (System One routing and subject-nationality detection), `retrieval.py`, `search.py`, `fusion.py` (hybrid BM25 + vector RRF), `precedence.py` (`regimes.yaml`-driven treaty precedence), `citations.py` (citation and figure verification gate), `entailment.py` (two-tier entailment check), `abstain.py`, `answer.py` + `prompts/`, `extract.py`, `rules.py`, `faithfulness.py` (eval judge), `local_office.py`, `embeddings.py`, `tracing.py`. |
| [ingestion/](ingestion/) | CLI-only pipeline: manifest-driven loaders (Légifrance PISTE, Service-Public XML, treaties, case law), chunker, contextualizer, embedder, diff/store (`chunk_versions` and `changelog`), drift check, and rules-table sync. Never imported on the request path. |
| [db/](db/) | `models.py` (ORM), `session.py`, Alembic migrations `versions/0001..0014` (`0007` locks down the Supabase Data API with RLS enabled and roles revoked; `0014` adds `rules.value_en`). |
| [guardrails/](guardrails/) | Deterministic pre-retrieval checks: `scope.py` (in-scope, out-of-scope, urgent handoff), `injection.py`, `pii.py`, `nationality.py`, `texts.py`, and `texts.yaml` (fixed FR/EN notices). |
| [tools/](tools/) | Read-only, cached, circuit-broken official API tools: `salary.py` (URSSAF Publicodes and sourced thresholds), `employer.py` (Recherche d'Entreprises), `tension.py` (occupation shortage list), `runtime.py` (payload quarantine, `clean_text`, `safe_url`, tool cache). |
| [tests/](tests/) | `pytest` suite (1,478 tests across unit, API, SSE streaming, guardrail, and integration suites); DB-backed tests require `TEST_DATABASE_URL` and carry the `db` marker. |

## Run locally

```bash
docker compose up -d --build        # from repo root: pgvector/pg17 + backend :8000 + frontend :3000

# or backend standalone:
cp .env.example .env                # fill in secrets (never committed)
uv run --project backend python -m alembic -c backend/alembic.ini upgrade head
uv run --project backend uvicorn app.main:app --port 8000
```

## Tests, ingestion, and evals

```bash
cd backend
uv run ruff check . ../evals && uv run ruff format --check . ../evals
uv run mypy
uv run pytest -q                    # set TEST_DATABASE_URL to include db-marked tests

uv run python -m ingestion run --all          # ingest all manifest sources
uv run python -m ingestion embed              # fill pgvector embeddings
uv run python -m ingestion contextualize      # generate contextual-retrieval prefixes
uv run python -m ingestion refresh-bm25       # rebuild BM25 statistics
uv run python -m ingestion check-drift        # check rule-source and SMIC drift

# from repo root:
uv run --project backend python -m evals.agent --set golden_v3 --judge
```

Ingestion is driven by [sources/manifest.yaml](../sources/manifest.yaml) and writes only through `DATABASE_URL`. The agent and all runtime tools are strictly read-only.

## Request flow (`POST /ask` and `POST /ask/stream`)

```text
JWT (optional, JWKS-verified, fail-closed to anonymous)
  -> DatabaseGuard: two-tier daily limit (salted-HMAC anon IP or account sub)
     + global monthly spend cap + circuit breaker
  -> LangGraph StateGraph:
     route (PII scrub, scope, injection, Jev triage + subject-nationality check)
     -> extract (silent turn-delta extraction into CaseProfile vs comparative TopicFrame)
     -> clarify / eligibility (sourced rules table + LegalBrief facts)
     -> retrieve (hybrid BM25 + vector per governing regime, precedence ordering, diversity caps, parallel DINUM/URSSAF tools)
     -> answer (decoupled plain-language summary + article-cited legal basis; untrusted text XML-escaped)
     -> check_citations (keeps claims only when source IDs and figures match evidence)
     -> respond (numbered sources, in-force and checked dates, notices, SSE frames) or abstain
  -> query_logs row (30-day rolling purge)
```

## Configuration

Every environment variable is declared and validated in [app/config.py](app/config.py) from the repo-root `.env` (git-ignored; see [.env.example](../.env.example)).

- Database and auth: `DATABASE_URL`, `SUPABASE_URL`, `IP_HASH_SECRET`, `INTERNAL_PROXY_SECRET`, `TRUST_FORWARDED_FOR`
- LLM, embeddings, and triage: `MISTRAL_API_KEY`, `DEEPSEEK_API_KEY`, `TYPESAFE_API_KEY`, `JEV_ROUTER_DISABLED`, `JEV_RERANK_ENABLED`, `EXTRACTOR_MODEL`, `FALLBACK_ANSWER_MODEL`
- Ingestion: `PISTE_CLIENT_ID`, `PISTE_CLIENT_SECRET`, `PISTE_ENV`
- Product and observability: `ENABLED_TOPICS`, `DAILY_QUESTION_LIMIT`, `ACCOUNT_DAILY_QUESTION_LIMIT`, `MONTHLY_SPEND_CAP_EUR`, `CORS_ORIGINS`, `BRAND_API_KEYS`, `TRACING_MODE`, `LANGFUSE_*`, pricing variables

## Deployment

The backend container ([infra/backend.Dockerfile](../infra/backend.Dockerfile), `python:3.12-slim`, non-root user, runs `alembic upgrade head` then `uvicorn`) deploys to Render Frankfurt via [render.yaml](../render.yaml) with health checks on `/health`. GitHub Actions CI ([.github/workflows/ci.yml](../.github/workflows/ci.yml)) runs `ruff`, strict `mypy`, `pytest` against a `pgvector/pg17` service, and golden-set schema validation. The nightly workflow ([.github/workflows/nightly.yml](../.github/workflows/nightly.yml)) refreshes sources, embeddings, drift reports, and smoke evals.
