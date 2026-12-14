# PermiPath

Bilingual (FR/EN) RAG and agent web application for French immigration law. PermiPath answers questions on residence permits, visas, work authorisations, family and private-life permits, Passeport Talent, long-term residence, naturalisation, bilateral regimes (Algeria 1968, Tunisia 1988, Morocco 1987), and EU/EEA/Swiss free movement.

Every legal claim is grounded in official French texts (Légifrance, Service-Public.gouv.fr, bilateral treaties, and Conseil d'État / Cour de cassation decisions), verified against a deterministic citation and figure checker, and cited at article level with in-force and last-checked dates. The application provides general legal information, not legal advice.

## Why it exists

French immigration rules are split across the CESEDA, bilateral agreements that override parts or all of the CESEDA, Service-Public fact sheets, and prefecture-specific procedures, mostly in French. Generic LLMs routinely apply general CESEDA rules to Algerian, Tunisian, or Moroccan nationals, cite outdated fees or salary thresholds, or invent procedures when texts are silent.

PermiPath indexes official sources only, enforces data-driven treaty precedence from `sources/regimes.yaml`, runs deterministic public-API lookups for salary thresholds and competent prefectures, and abstains whenever no official text supports a claim.

One backend engine serves two surfaces:

- **`/` (Conversational advisor, `POST /ask` and SSE `POST /ask/stream`):** LangGraph multi-turn agent with calibrated System One triage (TypeSafe Jev), separate user profile vs comparative discourse focus, hybrid retrieval (PostgreSQL FTS + `pgvector` with RRF), structured `LegalBrief` facts, deterministic tools, citation verification, and client-side PDF brief export.
- **`/check` (B2B Hiring Pre-Check, `POST /eligibility/check`):** Structured compliance brief from nationality, salary, role, employer SIREN, and diploma level, returning deterministic check cards, article-level citations, and PDF export behind brand-scoped API keys.

## Architecture

```text
Frontend (Next.js 16, App Router, TS, Tailwind)  --server-side proxies-->  Backend (FastAPI, Python 3.12, uv)
  /, /check, /metrics, /api/*                                                app/        /ask, /ask/stream, /eligibility/check,
  @supabase/ssr cookies, SSE client, PDF export                                          /feedback, /locations, /models, /usage,
                                                                                         /changelog, /health
                                                                             rag/        LangGraph StateGraph: route -> extract ->
                                                                                         clarify/eligibility -> retrieve -> answer ->
                                                                                         check_citations -> respond/abstain;
                                                                                         Jev router, two-slot TurnPlan, precedence,
                                                                                         RRF fusion, two-tier entailment, rules tool
                                                                             ingestion/  manifest-driven CLI (Légifrance PISTE,
                                                                                         Service-Public XML, treaties, case law)
                                                                             guardrails/ scope, nationality, injection, PII, texts
                                                                             tools/      zero-auth DINUM/URSSAF APIs (quarantined)
                                                                             db/         SQLAlchemy models + Alembic (0001..0014)

Supabase Postgres + pgvector (EU)  <------------- direct SQL (RLS enabled, Data API disabled)
Supabase Auth                      <------------- JWKS JWT verification (backend) + @supabase/ssr (frontend)
```

### Design invariants

- **Strict grounding:** Every legal rule, eligibility threshold, fee, deadline, and citation comes from a retrieved chunk, a sourced row in `sources/rules.yaml` (89 verified rules), or a quarantined tool payload. Uncovered questions end in `abstain` or a calm scope note rather than fabrication.
- **Data-driven bilateral precedence:** Regime priority is configured in [sources/regimes.yaml](sources/regimes.yaml), not hardcoded. Algeria (1968 agreement) has complete exclusivity over CESEDA for residence rights; Tunisia (1988) and Morocco (1987) override CESEDA on covered provisions; EU/EEA/Swiss nationals follow free-movement rules.
- **Two-slot multi-turn state:** User identity (`CaseProfile`) stays distinct from comparative discourse focus (`TopicFrame`), so asking "What about Moroccans?" after setting an Algerian profile updates retrieval and the per-turn badge without mutating the user's dossier, and "What about me?" snaps back cleanly.
- **Read-only deterministic tools:** Zero-auth public APIs compute live SMIC/salary thresholds (URSSAF Publicodes), occupation shortage status (Arrêté du 21 mai 2025), employer SIREN records (API Recherche d'Entreprises), and the competent prefecture (API Géo + Annuaire DILA). All external text is quarantined and URL-sanitised.
- **Privacy and safety:** Raw IPs are never stored (daily-salted HMAC counters for anonymous quotas); `query_logs` keep prompts, diagnostics, and thumbs feedback on a 30-day rolling auto-purge; urgent litigation topics (asylum, OQTF, refusals, detention, expired permits) trigger a handoff to a lawyer or legal-aid association.

## Published metrics and engineering footprint

Published evaluation numbers from `golden_v3` (56 verified items, 1,511-chunk production index run; full breakdown on `/metrics`, [frontend/src/app/metrics/data.json](frontend/src/app/metrics/data.json), and `evals/results/current/`):

| Metric | Value |
| --- | --- |
| Source recall@5 / @10 (hybrid + precedence) | 0.837 / 0.884 |
| MRR / right-source-wins | 0.799 / 0.929 |
| Retrieval latency p50 / p95 | 264 ms / 519 ms |
| Agent behaviour accuracy (`deepseek-flash` + Jev triage) | 1.000 |
| Expected source cited | 1.000 |
| Faithfulness (judge: Mistral Large 4) | 0.891 |
| Verified rules table (`sources/rules.yaml`) | 89 rules |
| Automated tests (`pytest` + Node test runner) | 1,478 backend + 21 frontend |
| Static typing (`mypy` strict) | 182 backend modules, 0 errors |

## Quickstart

Prerequisites: Docker with Compose, `uv`, and Node.js 24+.

```bash
cp .env.example .env        # fill in required keys; every variable is documented in .env.example
docker compose up --build   # Postgres + pgvector, FastAPI backend (:8000), Next.js frontend (:3000)
```

| Local URL | Service |
| --- | --- |
| http://localhost:3000 | Frontend (`/` advisor, `/check` pre-check, `/metrics`) |
| http://localhost:8000/health | Backend health check |
| http://localhost:8000/docs | OpenAPI specification |

Required environment variables for a running stack: `DATABASE_URL` (set by Compose), `MISTRAL_API_KEY` (embeddings and fallback answerer), and `DEEPSEEK_API_KEY` (default answerer/extractor). Ingestion additionally requires `PISTE_CLIENT_ID` and `PISTE_CLIENT_SECRET` (Légifrance sandbox by default, `PISTE_ENV=prod` for production). Production deployments also configure `SUPABASE_URL`, `TYPESAFE_API_KEY`, `CORS_ORIGINS`, `BRAND_API_KEYS`, `INTERNAL_PROXY_SECRET`, and `IP_HASH_SECRET` (all documented in [.env.example](.env.example)).

### Backend checks

```bash
cd backend
uv sync
uv run ruff check . ../evals && uv run ruff format --check . ../evals
uv run mypy
uv run pytest                    # db-marked tests skip unless TEST_DATABASE_URL is set
TEST_DATABASE_URL=postgresql://permipath:permipath@localhost:5432/permipath_test uv run pytest
```

### Frontend checks

```bash
cd frontend
npm ci
npm test && npm run lint && npm run typecheck && npm run build
npm run dev
```

### Ingestion and embedding

```bash
docker compose up -d db
cd backend
uv run alembic upgrade head
uv run python -m ingestion run --all --dry-run   # load and chunk without writing to Postgres
uv run python -m ingestion run --all             # sync chunks, versions, changelog, and rules
uv run python -m ingestion embed                 # compute missing mistral-embed vectors
uv run python -m ingestion.legifrance.check --article L422-1 --date 2026-11-26
```

Sources are declared in [sources/manifest.yaml](sources/manifest.yaml). Legal texts are fetched as in force on a given date through the Légifrance PISTE API. CLI exit codes: `0` success, `1` source or provider error, `2` configuration error.

### Evaluation

```bash
# run from the repository root
uv run --project backend python -m evals.validate
uv run --project backend python -m evals.run_evals --set golden_v3 --pipeline hybrid-precedence
uv run --project backend python -m evals.agent --set golden_v3 --judge
uv run --project backend python -m evals.export_metrics
uv run --project backend python -m evals.compare reports/A.json reports/B.json --append docs/eval-results.md
```

Generated reports write to git-ignored `reports/`; milestone snapshots live in `evals/results/current/`. Metric definitions and run history are recorded in [docs/decisions.md](docs/decisions.md) and [docs/eval-results.md](docs/eval-results.md).

## Project structure

```text
├── AGENTS.md                  engineering rules (scope, grounding, privacy, sources, commands)
├── LICENSE                    MIT License (source code)
├── README.md
├── .env.example               all environment variables documented (no secrets)
├── compose.yaml               root Docker Compose entry point (includes infra/docker-compose.yml)
├── render.yaml                Render Blueprint for the backend service (Frankfurt, Docker)
├── backend/                   FastAPI + LangGraph service (uv project, pytest suite in backend/tests/)
├── frontend/                  Next.js 16 (App Router, TypeScript, Tailwind): /, /check, /metrics, /api/*
├── evals/                     golden sets (v1..v3), retrieval and agent eval runners, milestone snapshots
├── sources/                   manifest.yaml, regimes.yaml, treaty consolidations, rules.yaml, tension CSV
├── docs/                      architecture.md, decisions.md, eval-results.md, analytics.md
├── infra/                     Dockerfiles, docker-compose.yml, db-init.sql
└── .github/workflows/         ci.yml (lint, strict mypy, pgvector pytest, frontend build), nightly.yml, keepalive.yml
```

## Licences and data attribution

- **Source code:** Licensed under the [MIT License](LICENSE).
- **Official data:** Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0 (credit: Service-Public.gouv.fr / DILA; Légifrance / DILA), with source URL, document reference, and update date stored per chunk. The DINUM dataset "Fiches pratiques Service-Public.fr vectorisées" (Hugging Face `AgentPublic/service-public`, Licence Ouverte / Etalab 2.0) is used strictly as an evaluation baseline and is never indexed by the application.
