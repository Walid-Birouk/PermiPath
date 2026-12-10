# PermiPath backend

FastAPI + LangGraph RAG/agent service answering questions about French immigration
(residence permits, visas, work authorisations, bilateral regimes DZ/TN/MA, EU free
movement) **grounded only in official sources, cited at article level**. Bilingual
answers (FR/EN); code and docs in English. One engine, two surfaces: `POST /ask` (end
users) and `POST /eligibility/check` (B2B brands). See the repo-root
[README.md](/c/Users/esPA/Documents/codeUnto/PermiPath/README.md) and
[docs/architecture.md](/c/Users/esPA/Documents/codeUnto/PermiPath/docs/architecture.md)
for the product-level view; the latest security/correctness audit is
[reports/2026-12-10-backend-audit.md](/c/Users/esPA/Documents/codeUnto/PermiPath/reports/2026-12-10-backend-audit.md).

## Stack

Python 3.12 (managed with **uv**), FastAPI, Pydantic v2 + pydantic-settings, SQLAlchemy 2
+ psycopg 3, pgvector, LangGraph, Langfuse (tracing), TypeSafe/Jev (triage), httpx2,
PyJWT[crypto] (JWKS). DB & auth: Supabase Postgres (EU) + Supabase Auth.

## Layout

| Path | What it is |
|---|---|
| [app/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/app/) | HTTP layer: `main.py` (factory, CORS, lifespan), `ask.py` (`/ask`, `/quota`, rate/spend guard, circuit breaker, client-IP trust, query logging), `eligibility.py` + `brands.py` + `schemas/` (`/eligibility/check`, X-API-Key), `supabase_auth.py` (JWKS JWT), `limits.py`, `usage.py`, `feedback.py`, `locations.py`, `changelog.py`, `models.py`, `config.py` (all env vars), `tracing.py`, `retention.py` (30-day purge). |
| [rag/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/rag/) | The agent: `graph.py` (12-node StateGraph: route → extract → clarify → orient/eligibility → retrieve → answer → check_citations → respond/abstain), `jev_router.py` (Jev triage), `retrieval.py` + `search.py` + `fusion.py` (hybrid BM25+vector, RRF), `precedence.py` (regimes.yaml-driven treaty precedence), `citations.py` (citation/figure gate), `abstain.py`, `answer.py` + `prompts/`, `extract.py`, `rules.py`, `faithfulness.py` (eval-only judge), `local_office.py`, `embeddings.py`, `tracing.py`. |
| [ingestion/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/ingestion/) | CLI-only pipeline: manifest-driven loaders (Légifrance PISTE, service-public XML, treaties, case law), chunker, contextualize, embed, diff/store (chunk_versions + changelog), drift, rules-table sync. Never imported by the request path. |
| [db/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/db/) | `models.py` (ORM), `session.py`, Alembic migrations `versions/0001..0013` (migration `0007` locks the data API: RLS on, no policies, roles revoked). |
| [guardrails/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/guardrails/) | Deterministic pre-retrieval layer: `scope.py` (in/out/handoff), `injection.py`, `pii.py`, `nationality.py`, `texts.py` + `texts.yaml` (fixed FR/EN notices). |
| [tools/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/tools/) | Read-only, cached, circuit-broken official-API tools: `salary.py` (URSSAF Publicodes + thresholds), `employer.py` (Recherche d'Entreprises), `tension.py` (métiers en tension), `runtime.py` (quarantine, `clean_text`, `safe_url`, tool cache). |
| [tests/](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/tests/) | pytest suite (~70 files); DB-backed tests need `TEST_DATABASE_URL` and are marked `db`. |

## Run locally

```bash
docker compose up -d --build        # from repo root: pgvector/pg17 + backend :8000 + frontend :3000
# or backend only:
cp .env.example .env                 # fill in secrets (never committed)
uv run --project backend python -m alembic -c backend/alembic.ini upgrade head
uv run --project backend uvicorn app.main:app --port 8000   # run from backend/
```

## Tests, ingestion, evals

```bash
uv run --project backend pytest -q                              # tests (add TEST_DATABASE_URL for db-marked tests)
uv run --project backend ruff check && uv run --project backend mypy
uv run --project backend python -m ingestion run --all          # ingest all manifest sources
uv run --project backend python -m ingestion embed              # fill pgvector embeddings
uv run --project backend python -m ingestion contextualize      # contextual-retrieval prefixes
uv run --project backend python -m ingestion refresh-bm25       # rebuild BM25 stats
uv run --project backend python -m ingestion check-drift        # rule-source / SMIC drift report
uv run --project backend python -m evals.agent --set golden_v3 --judge   # end-to-end evals
```

Ingestion is driven by [sources/manifest.yaml](/c/Users/esPA/Documents/codeUnto/PermiPath/sources/manifest.yaml)
and writes only through `DATABASE_URL`; the agent and runtime tools are strictly read-only.

## Request flow (`POST /ask`)

```
JWT (optional, JWKS-verified, fail-closed to anonymous)
  → DatabaseGuard: two-tier daily limit (anon IP / account sub, daily-salted HMAC, no raw IPs)
    + global monthly spend cap + circuit breaker
  → LangGraph: route (PII scrub, scope, injection, Jev triage)
    → extract (silent LLM slots, explicit fields win) → clarify (regime) → eligibility (rules table)
    → retrieve (hybrid BM25+vector per regime, precedence ordering, diversity caps, parallel tools)
    → answer (single generating LLM node, untrusted text XML-escaped)
    → check_citations (sentence kept only with valid source ids + figures present in evidence)
    → respond (numbered sources with links, in-force + checked dates, notices) or abstain
  → one query_logs row (purged after 30 days)
```

## Configuration

All env vars are declared and validated in [app/config.py](/c/Users/esPA/Documents/codeUnto/PermiPath/backend/app/config.py)
from the repo-root `.env` (git-ignored; see [.env.example](/c/Users/esPA/Documents/codeUnto/PermiPath/.env.example)). Key groups:

- `DATABASE_URL`, Supabase: `SUPABASE_URL`, `IP_HASH_SECRET`, `INTERNAL_PROXY_SECRET`, `TRUST_FORWARDED_FOR`
- LLM/triage: `MISTRAL_API_KEY`, `DEEPSEEK_API_KEY`, `TYPESAFE_API_KEY`, `JEV_ROUTER_DISABLED`, `JEV_RERANK_ENABLED`, `EXTRACTOR_MODEL`, `FALLBACK_ANSWER_MODEL`
- Ingestion: `PISTE_CLIENT_ID`, `PISTE_CLIENT_SECRET`, `PISTE_ENV`
- Product: `ENABLED_TOPICS`, `DAILY_QUESTION_LIMIT`, `ACCOUNT_DAILY_QUESTION_LIMIT`, `MONTHLY_SPEND_CAP_EUR`, `CORS_ORIGINS`, `BRAND_API_KEYS`, `TRACING_MODE`, `LANGFUSE_*`, pricing vars

## Deployment

Docker image [infra/backend.Dockerfile](/c/Users/esPA/Documents/codeUnto/PermiPath/infra/backend.Dockerfile)
(python:3.12-slim, non-root, `alembic upgrade head` then uvicorn) deployed on Render
Frankfurt via [render.yaml](/c/Users/esPA/Documents/codeUnto/PermiPath/render.yaml)
(health check `/health`, auto-deploy on CI pass). CI (.github/workflows/ci.yml): ruff +
strict mypy + pytest on a real pgvector service + eval validation. Nightly workflow
re-ingests, re-embeds, checks drift, runs golden evals.

## Known issues

See the prioritized findings in
[reports/2026-12-10-backend-audit.md](/c/Users/esPA/Documents/codeUnto/PermiPath/reports/2026-12-10-backend-audit.md)
— notably hardcoded salary thresholds in `tools/salary.py`, unauthenticated `POST /feedback`,
fail-open brand auth, missing `regime_id` in the eligibility salary call, and injection
screening that does not cover `history`.
