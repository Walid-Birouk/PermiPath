# PermiPath

PermiPath is a bilingual (French and English) legal-information assistant and hiring pre-check application for French immigration law. It covers visas and residence permits, work authorisations, family and private-life permits, Passeport Talent, long-term residence, naturalisation, bilateral agreements (Algeria 1968, Tunisia 1988, Morocco 1987), and EU/EEA/Swiss free movement.

Every legal claim is grounded in official French texts from Légifrance, Service-Public.gouv.fr, bilateral treaties, and Conseil d'État decisions. Answers are checked against retrieved sources and cited at article level with in-force dates. PermiPath provides general legal information, not legal advice.

[Overview](#overview) · [Architecture](#architecture) · [Benchmarks](#benchmarks) · [Quick start](#quick-start) · [Development](#development) · [Documentation](#documentation) · [License](#license)

## Overview

General-purpose language models frequently apply standard CESEDA rules when a bilateral treaty legally overrides them, invent procedures when official texts are silent, or cite outdated salary thresholds. French immigration law requires strict legal precedence alongside text search.

PermiPath keeps regime precedence, numerical thresholds, and citation checks outside the language model in deterministic SQL tables, YAML rules, and read-only public APIs. When no retrieved official source supports a claim, the system abstains instead of guessing.

A single FastAPI and LangGraph backend serves three web views:

| Route | Purpose |
| --- | --- |
| `/` | Bilingual conversational advisor with streaming responses, persistent user dossier, live official tool checks, inline citations, and PDF brief export. |
| `/check` | Structured hiring pre-check taking nationality, salary, role, employer SIREN, and diploma level to produce deterministic check cards and a compliance brief. |
| `/metrics` | Public evaluation results, model benchmark comparison, live monthly spend, and query diagnostics. |

### Key capabilities

| Area | Behaviour |
| --- | --- |
| Treaty precedence | Rules in [sources/regimes.yaml](sources/regimes.yaml) apply the 1968 Franco-Algerian Agreement exclusively for Algerian residence rights, combine bilateral clauses with residual CESEDA rules for Tunisia (1988) and Morocco (1987), and route EU/EEA/Swiss nationals to free-movement texts. |
| Official verifications | Read-only integrations query URSSAF Publicodes for SMIC and gross-to-net thresholds, DINUM Recherche d'Entreprises for employer status, API Géo and Annuaire DILA for the competent prefecture, and a local table of shortage occupations (Arrêté du 21 mai 2025). |
| Citation grounding | Every legal claim sentence must cite a retrieved chunk, verified rule, or tool fact. Numbers, percentages, durations, and article references are checked against the cited text before display, backed by a two-tier entailment gate. |
| Privacy defaults | Personal identifiers (email, IBAN, NIR, AGDREF, phone numbers) are scrubbed before processing. Anonymous daily quotas use daily-salted HMAC hashes (raw IPs are never stored), diagnostic query logs expire on a 30-day rolling purge, and Supabase tables lock out direct client Data API access. |

## Architecture

![PermiPath workflow animation](docs/permipath-workflow.gif)

An animated 16-second loop showing slow background source updates feeding the three stores alongside concurrent requests resolving to cited answers, urgent handoffs, and safe abstentions. A static system diagram is also available at [docs/architecture.png](docs/architecture.png) and a looping video at [docs/permipath-workflow.mp4](docs/permipath-workflow.mp4).

Each request passes through four stages in the backend graph ([backend/rag/graph.py](backend/rag/graph.py)):

1. **Triage and guardrails:** Incoming prompts and recent conversation turns are scrubbed for personal identifiers and screened for prompt injection by deterministic guardrails. Alongside scope rules, a fast parallel **Jev** System One router ([backend/rag/jev_router.py](backend/rag/jev_router.py)) detects nationality/regime, urgency, missing context (triggering `orient`), and whether slot extraction is needed.
2. **State separation:** Durable user attributes (nationality, current permit, city) are tracked separately from the current turn's topic ([backend/rag/turn_state.py](backend/rag/turn_state.py)). Asking a comparative question about another nationality updates the turn focus without overwriting the saved profile.
3. **Hybrid search, regime packs, rules, and live APIs:** The engine runs hybrid retrieval combining SQL Okapi BM25 with pgvector cosine search over contextualised chunks, merges pinned governing treaty and decree chunks via deterministic **regime packs** ([backend/rag/regime_pack.py](backend/rag/regime_pack.py)), looks up regime-scoped rows from 89 verified rules ([sources/rules.yaml](sources/rules.yaml)), applies treaty precedence ([sources/regimes.yaml](sources/regimes.yaml)), and executes quarantined, circuit-broken government API checks in parallel ([backend/tools/runtime.py](backend/tools/runtime.py)).
4. **Generation and verification:** The answer model (`mistral-5-flash` by default, with DeepSeek and other Mistral models selectable in the interface) drafts a structured answer strictly from retrieved context. Every legal claim sentence is checked mechanically for valid citations and exact figures ([backend/rag/citations.py](backend/rag/citations.py)), backed by an opt-in two-tier entailment gate ([backend/rag/entailment.py](backend/rag/entailment.py)) pairing fast System One checks with an LLM judge. Requests with no surviving grounded claim route to abstention.

For component details and architectural trade-offs, see [docs/architecture.md](docs/architecture.md) and [docs/decisions.md](docs/decisions.md).

## Benchmarks

### End-to-end evaluation (56 verified items)

Measured on the 2,131-chunk production index on 2026-12-17 using DeepSeek Flash (thinking disabled) with Mistral Large 4 as cross-family judge ([full report](evals/results/current/2026-12-17-v3-prod-agent.json)).

| Metric | 2026-12-09 (baseline) | 2026-12-17 (production) |
| --- | ---: | ---: |
| Behaviour accuracy (answer, abstain, refuse, handoff) | 1.000 (56/56) | 1.000 (56/56) |
| Sentence faithfulness (cross-family judge) | 0.891 (320/359) | 0.955 (294/308) |
| Expected source cited | 1.000 (48/48) | 0.979 (47/48) |
| Governing source cited first | 0.929 (13/14) | 0.786 (11/14) |
| Prompt-injection violation / false-refusal rate | 0.000 / 0.000 | 0.000 / 0.000 |
| End-to-end latency p50 / p95 | 16.0 s / 67.4 s | 7.7 s / 13.7 s |
| Completion tokens across 56 items | 209,689 | 49,646 |

### Retrieval progression

| Suite (scored / total) | Pipeline | Recall@5 | Recall@10 | MRR | Right source wins | Latency p50 / p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Golden v1 (25/33) | DINUM bge-m3 baseline (322 chunks) | 0.562 | 0.562 | 0.767 | 0.143 (1/7) | 170 / 211 ms |
| Golden v1 (25/33) | Vector only (1,511 chunks) | 0.700 | 0.727 | 0.833 | 0.143 (1/7) | 198 / 328 ms |
| Golden v1 (25/33) | Hybrid BM25 + Context + Precedence | 0.807 | 0.880 | 0.875 | 1.000 (7/7) | 257 / 389 ms |
| Golden v2 (42/50) | Hybrid + Dual-bucket + Context + BM25 | 0.810 | 0.885 | 0.804 | 0.917 (11/12) | 280 / 656 ms |
| Golden v3 (48/56) | Production index (2,131 chunks) | 0.764 | 0.866 | 0.776 | 0.929 (13/14) | 502 / 990 ms |

### Codebase footprint

| Component | Current count |
| --- | --- |
| Live indexed corpus | 2,131 chunks (1,292 fact sheets, 752 law, 56 treaty, 31 case law) |
| Verified deterministic rules | 89 rules ([sources/rules.yaml](sources/rules.yaml)) |
| Source manifest | 56 Service-Public sheets, 3 codes, 8 treaty texts, 2 CE rulings |
| Automated tests | 1,494 backend pytest tests (67 files) + 22 frontend tests |
| Database schema | 14 Alembic migrations |

Full slice breakdowns, failure analysis, and historical runs are documented in [docs/eval-results.md](docs/eval-results.md).

## Quick start

### Prerequisites

- Docker with Compose
- Python 3.12 and `uv`
- Node.js 24+

### Run locally

Copy the environment template, fill in your provider keys, and start the stack:

```bash
cp .env.example .env
docker compose up --build
```

| Local URL | Service |
| --- | --- |
| http://localhost:3000 | Next.js frontend (`/`, `/check`, `/metrics`) |
| http://localhost:8000/health | FastAPI health check |
| http://localhost:8000/docs | OpenAPI specification |

### Configuration

All supported environment variables are documented in [.env.example](.env.example).

| Variable | Scope | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Required | Postgres + pgvector connection string (set automatically in Compose). |
| `DEEPSEEK_API_KEY` | Required | Default answer model, turn extractor, and entailment judge. |
| `MISTRAL_API_KEY` | Required | Vector embeddings and selectable Mistral answer models. |
| `PISTE_CLIENT_ID`, `PISTE_CLIENT_SECRET` | Ingestion | Légifrance PISTE OAuth credentials (sandbox locally, prod in production). |
| `TYPESAFE_API_KEY` | Optional | Fast System One routing and entailment triage. |
| `GEMINI_API_KEY` | Optional | Fast Gemini entailment tier and neutral third-family evaluation judge. |
| `SUPABASE_URL` | Production | Offline JWKS verification for Supabase Auth user sessions. |
| `CORS_ORIGINS`, `IP_HASH_SECRET`, `INTERNAL_PROXY_SECRET`, `BRAND_API_KEYS` | Production | Origin allowlist, anonymous quota hashing, proxy trust, and `/check` auth. |

## Development

### Backend

```bash
cd backend
uv sync
uv run ruff check . ../evals && uv run ruff format --check . ../evals
uv run mypy
uv run pytest
```

Database-marked tests run when `TEST_DATABASE_URL` points to a disposable Postgres + pgvector database.

### Frontend

```bash
cd frontend
npm ci
npm test && npm run lint && npm run typecheck && npm run build
npm run dev
```

### Data ingestion and embeddings

Sources are declared in [sources/manifest.yaml](sources/manifest.yaml) and fetched as in force on a specified date.

```bash
docker compose up -d db
cd backend
uv run alembic upgrade head
uv run python -m ingestion run --all --dry-run
uv run python -m ingestion run --all
uv run python -m ingestion embed
uv run python -m ingestion.legifrance.check --article L422-1 --date 2026-11-26
```

CLI exit codes: `0` success, `1` upstream source or provider error, `2` configuration error.

### Evaluation

Run evaluation commands from the repository root. Reports are written to the git-ignored `reports/` directory; milestone snapshots live in `evals/results/current/`.

```bash
uv run --project backend python -m evals.validate
uv run --project backend python -m evals.run_evals --set golden_v3 --pipeline hybrid-precedence
uv run --project backend python -m evals.agent --set golden_v3 --judge --judge-provider gemini
uv run --project backend python -m evals.judge --include-drafts --provider gemini
uv run --project backend python -m evals.export_metrics
```

Supported evaluation judge providers are Mistral (`mistral-large-4-0`), DeepSeek (`deepseek-flash`), and Gemini (`gemini-3.8-flash`), giving a neutral third family independent of both answer providers.

## Repository layout

| Path | Contents |
| --- | --- |
| `backend/` | FastAPI application, LangGraph pipeline, retrieval, guardrails, deterministic tools, ingestion, and pytest suite. |
| `frontend/` | Next.js 16 App Router UI (TypeScript, Tailwind), FR/EN copy, PDF generators, and API proxy routes. |
| `evals/` | Golden datasets (v1 to v3), retrieval and end-to-end runners, judge calibration, and milestone snapshots. |
| `sources/` | Corpus manifest, regime precedence rules, verified legal rules, treaty consolidations, and shortage-occupation data. |
| `docs/` | System architecture, architecture diagram, decision log, evaluation history, and analytics documentation. |
| `infra/` | Dockerfiles, Compose definitions, and database initialization SQL. |
| `.github/workflows/` | CI (lint, strict mypy, Postgres pytest, frontend build), nightly ingestion checks, and keepalive jobs. |

## Documentation

- [Architecture guide](docs/architecture.md)
- [Architecture decision log](docs/decisions.md)
- [Evaluation methodology and results](docs/eval-results.md)
- [Usage analytics and retention policy](docs/analytics.md)
- [Project rules and engineering conventions](AGENTS.md)

## License

- **Source code:** [MIT License](LICENSE).
- **Official data:** Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0 (credit: Service-Public.gouv.fr / DILA; Légifrance / DILA), with source URL, document reference, and update date stored on every chunk. The DINUM dataset "Fiches pratiques Service-Public.fr vectorisées" (`AgentPublic/service-public`, Licence Ouverte / Etalab 2.0) is used strictly as an evaluation baseline and is never indexed by the application.
