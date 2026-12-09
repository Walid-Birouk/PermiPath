# PermiPath

Bilingual (FR/EN) question-answering service about French immigration for foreign nationals and
their families — residence permits and visas, work authorisations, family and private-life
permits, Passeport Talent, long-term residence, naturalisation, the DZ/TN/MA bilateral regimes
and EU/EEA/Swiss free movement. Every answer is generated only from official sources (Légifrance,
Service-Public.gouv.fr) and cites them at article level. The service provides general
information, not legal advice.

## Why it exists

Official answers about French residence permits are scattered across CESEDA articles, treaty
texts, service-public fact sheets and prefecture pages, in French, and are hard to navigate for
non-French speakers. PermiPath answers a question in FR or EN from a retrieval index of those
official sources only, states which legal text governs (e.g. the 1968 Franco-Algerian agreement
for Algerian nationals), and abstains when no official source exists instead of guessing. Two
surfaces share one engine:

- **`/` — conversational advisor** (`POST /ask`): LangGraph agent with Jev (TypeSafe) routing,
  hybrid retrieval (full-text + vector, RRF fusion), regime precedence, a sourced rules table,
  deterministic tools, citation checking and a faithfulness judge in the eval loop.
- **`/check` — structured Hiring Pre-Check (B2B)** (`POST /eligibility/check`, brand API keys):
  nationality, salary, job, employer and diploma-level offer in; a compliance brief with 4
  deterministic check cards, article-level `[n]` citations and a client-side PDF export out.

## Architecture

```
frontend (Next.js 16, App Router, TS, Tailwind)  ──server-side proxies──▶  backend (FastAPI, Python 3.12, uv)
   / , /check , /metrics , /api/*                                              app/  routes: /ask, /eligibility/check,
   @supabase/ssr session cookies                                              /feedback, /locations, /models, /usage,
                                                                               /changelog, /health
                                                                           rag/  LangGraph StateGraph: route → clarify →
                                                                                 eligibility → retrieve → answer →
                                                                                 check_citations; Jev router, precedence,
                                                                                 fusion, rules tool, local-office tool
                                                                           ingestion/  manifest-driven loaders
                                                                                 (service-public, Légifrance PISTE,
                                                                                 treaties, case law), chunker, embed
                                                                           guardrails/ scope, nationality, injection,
                                                                                 pii, fixed texts
                                                                           tools/  zero-auth DINUM/URSSAF lookups
                                                                           db/   SQLAlchemy models + Alembic migrations
Supabase Postgres + pgvector (EU) ◀────────────── direct SQL (RLS on, Data API off)
Supabase Auth ◀── JWKS JWT verification on the backend; @supabase/ssr on the frontend
```

- **Grounding:** every legal claim comes from a retrieved chunk, a sourced `rules` table row, or
  a quarantined tool fact. Low confidence or missing sources → abstain, never fabricate.
- **Regimes:** precedence is data-driven from `sources/regimes.yaml` (DZ complete exclusivity;
  TN/MA partial; EU free movement), never hardcoded.
- **Privacy (GDPR/CNIL):** no raw IPs (daily-salted HMAC counters); `query_logs` keep prompts,
  retrieval diagnostics and thumbs feedback on a 30-day rolling retention; analytics are
  aggregate-only; eval sets are anonymized questions only. Secrets live only in `.env`.
- **Observability:** Langfuse tracing (`TRACING_MODE=off|full|metadata`; production exports
  metadata only), public `GET /usage` and the `/metrics` page.
- **Deployment:** backend Docker image on Render Frankfurt (`render.yaml`), frontend on Vercel,
  database on Supabase EU, nightly source refresh in `.github/workflows/nightly.yml`.

## Key capabilities

- FR/EN answers with article-level citations, in-force dates and last-checked dates; "not legal
  advice" notice on every answer; handoff to a lawyer/legal aid for asylum, refusals, OQTF,
  expired permits and urgent litigation.
- Hybrid retrieval with metadata filters (nationality scope, in force on date, prefecture),
  per-source diversity caps and governing-source-first ordering; lexical-only fallback when the
  embedding provider is down; optional DeepSeek fallback answerer (D-033).
- Deterministic tools over zero-auth public APIs: salary thresholds (URSSAF Publicodes), job
  tension list (Arrêté 21 mai 2025), employer lookup (API Recherche d'Entreprises), local
  prefecture office (API Géo + Annuaire).
- Two-tier daily question limit (anonymous vs Supabase-auth account) and a monthly spend cap,
  both in Postgres; brand-scoped API keys and rate limits for B2B (D-030).
- Published evaluation: golden sets (`evals/golden/`, v3 = 56 verified items), retrieval and
  end-to-end agent metrics, faithfulness judge, exported to the public `/metrics` page.

Current published numbers (golden_v3, 56 verified items, 1,511-chunk index, 55 verified rules —
see `/metrics`, `frontend/src/app/metrics/data.json`, `evals/results/current/`):

| Metric | Production value |
|--------|------------------|
| Source recall@5 / @10 (hybrid + precedence) | 0.837 / 0.884 |
| MRR / right-source-wins | 0.799 / 0.929 |
| Retrieval latency p50 / p95 | 264 ms / 519 ms |
| Agent behaviour accuracy (deepseek-flash + Jev triage) | 1.000 |
| Faithfulness (judge: Mistral Large 4) | 0.891 |
| Expected source cited | 1.000 |

## Quickstart

Prerequisites: Docker with Compose, `uv`, Node.js 24+.

```bash
cp .env.example .env        # fill in the keys you have; .env.example documents every variable
docker compose up --build   # from the repo root: Postgres+pgvector, backend on :8000, frontend on :3000
```

| URL | What |
|-----|------|
| http://localhost:3000 | Frontend: `/` advisor, `/check` pre-check, `/metrics` |
| http://localhost:8000/health | API health |
| http://localhost:8000/docs | OpenAPI |

Required environment variables for the running stack: `DATABASE_URL` (the compose stack sets it),
`MISTRAL_API_KEY` (answers + embeddings; the backend refuses to start with `WARM_START=true`
without it). For ingestion also `PISTE_CLIENT_ID` / `PISTE_CLIENT_SECRET` (Légifrance sandbox by
default, `PISTE_ENV=prod` for production). Production additionally needs `SUPABASE_URL`,
`CORS_ORIGINS`, `BRAND_API_KEYS`, `INTERNAL_PROXY_SECRET`, `IP_HASH_SECRET` — all listed with
comments in `.env.example`.

### Backend checks

```bash
cd backend
uv sync
uv run ruff check . ../evals && uv run ruff format --check . ../evals
uv run mypy                      # strict
uv run pytest                    # tests marked `db` skip without TEST_DATABASE_URL
TEST_DATABASE_URL=postgresql://permipath:permipath@localhost:5432/permipath_test uv run pytest
```

### Ingestion and embedding

```bash
docker compose up -d db          # local Postgres + pgvector
cd backend
uv run alembic upgrade head
uv run python -m ingestion run --all --dry-run   # load + chunk, no database write
uv run python -m ingestion run --all             # sync chunks/versions/changelog + rules table
uv run python -m ingestion embed                 # fill missing embeddings (mistral-embed)
uv run python -m ingestion.legifrance.check --article L422-1 --date 2026-11-26   # PISTE live check
```

Sources are selected in `sources/manifest.yaml`; legal texts are fetched in force on a date via
the Légifrance (PISTE) API. Exit codes: `0` ok, `1` source/provider failure, `2` config error.

### Evaluation

```bash
# from the repo root, with the backend environment
uv run --project backend python -m evals.validate                 # schema + consistency (runs in CI)
uv run --project backend python -m evals.agent --set golden_v3 --judge   # end-to-end agent eval
uv run --project backend python -m evals.run_evals --set golden_v3 --pipeline hybrid-precedence
uv run --project backend python -m evals.export_metrics           # refresh /metrics data.json
uv run --project backend python -m evals.compare reports/A.json reports/B.json --append docs/eval-results.md
```

Reports are written to git-ignored `reports/`; milestone runs are archived in
`evals/results/current/` (the files `evals.export_metrics` reads). Metric definitions and the
comparison history: D-014 in `docs/decisions.md`, `docs/eval-results.md`.

### Frontend checks

```bash
cd frontend
npm ci
npm run lint && npm run typecheck && npm run build
npm run dev
```

## Project structure

```
├── AGENTS.md                  project rules (scope, grounding, privacy, sources, stack, commands)
├── README.md
├── .env.example               every environment variable, documented; secrets only in .env
├── compose.yaml               root entry point: docker compose up (includes infra/docker-compose.yml)
├── render.yaml                Render Blueprint for the backend (Frankfurt, Docker)
├── backend/                   uv project (non-packaged): pytest in backend/tests/
│   ├── app/                   FastAPI routes, config, limits, brands, Supabase Auth, tracing, usage
│   ├── rag/                   LangGraph agent, retrieval/fusion/precedence, Jev router, prompts
│   ├── ingestion/             source loaders, chunker, embedder, drift check, CLI (python -m ingestion)
│   ├── guardrails/            scope, nationality, injection, PII, fixed refusal/handoff texts
│   ├── tools/                 deterministic zero-auth tools (salary, tension, employer, runtime)
│   ├── db/                    SQLAlchemy models + Alembic migrations (schema owner)
│   └── tests/                 pytest suite + recorded API fixtures
├── frontend/                  Next.js 16 (App Router, TS, Tailwind): /, /check, /metrics, /api proxies
├── evals/                     golden sets (evals/golden/), runners (agent, run_evals, judge, ...),
│                              archived milestone reports (evals/results/current/)
├── sources/                   manifest.yaml, regimes.yaml, treaty consolidations, rules.yaml, tension CSV
├── docs/                      architecture.md, decisions.md (D-001..D-044), eval-results.md, analytics.md
├── infra/                     Dockerfiles, docker-compose.yml, db-init.sql
└── .github/workflows/         ci.yml (ruff + mypy + pytest + evals.validate; frontend lint/typecheck/build),
                               nightly.yml (03:00 UTC source refresh + smoke eval), keepalive.yml
```

## Data sources and licences

Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0 (credit:
Service-Public.gouv.fr / DILA; Légifrance / DILA), with source URL, file name and update date in
each chunk. The eval baseline dataset "Fiches pratiques Service-Public.fr vectorisées" (DINUM,
Hugging Face `AgentPublic/service-public`, Licence Ouverte / Etalab 2.0) is used only as an
evaluation baseline, never indexed by the application.
