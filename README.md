# PermiPath

Bilingual (FR/EN) legal-orientation RAG and compliance pre-check engine for French immigration law. PermiPath covers residence permits, visas, work authorisations, family and private-life permits, Passeport Talent, long-term residence, naturalisation, bilateral regimes (Algeria 1968, Tunisia 1988, Morocco 1987), and EU/EEA/Swiss free movement.

Every legal claim is grounded in official French texts (Légifrance PISTE, Service-Public.gouv.fr, bilateral treaties, and Conseil d'État decisions), checked against a deterministic citation and figure verifier, and cited at article level with in-force dates. PermiPath provides general legal information, not legal advice.

## Why it exists

I started building PermiPath while navigating the 1968 Franco-Algerian Agreement myself and watching frontier LLMs routinely apply general CESEDA rules where a bilateral treaty overrides them, invent procedures when texts are silent, or quote stale salary thresholds.

French immigration law is a precedence problem as much as a search problem. Standard dense RAG fails when a general CESEDA fact sheet looks semantically closer to a question than a bilateral treaty article that legally displaces it. PermiPath moves regime precedence, numerical thresholds, and citation verification out of the LLM and into deterministic SQL, YAML rules, and quarantined government APIs—and abstains whenever no retrieved source supports a claim.

One FastAPI + LangGraph engine serves three routes:

- **`/` (Conversational advisor — `POST /ask`, SSE `POST /ask/stream`):** Multi-turn LangGraph agent with TypeSafe `jev-1.14.0` triage, isolated user profile vs. comparative turn state, pure-SQL Okapi BM25 + `pgvector` hybrid retrieval with contextual prefixes, deterministic tools, citation/figure verification, and client-side PDF brief export.
- **`/check` (B2B Hiring Pre-Check — `POST /eligibility/check`):** Structured compliance brief from nationality, salary, role, employer SIREN, and diploma level, returning deterministic check cards, article-level citations, and PDF export behind brand-scoped API keys (uses `MistralAnswerer` / `zai-glm-5-3`).
- **`/metrics` (Evaluation & live usage dashboard):** Static benchmark progression from `evals/results/current/` alongside live cost and query diagnostics via `GET /usage`.

## Architecture

![PermiPath System Architecture](docs/architecture.png)

### Runtime pipeline (`backend/rag/graph.py`)

`build_graph` compiles a 12-node `StateGraph` (`route`, `refuse`, `handoff`, `extract`, `clarify`, `orient`, `eligibility`, `retrieve`, `answer`, `check_citations`, `respond`, `abstain`):

- **Triage & guardrails (`route`):** Scrubs PII (`[EMAIL]`, `[IBAN]`, `[NIR]`, `[AGDREF]`, `[PHONE]`), screens both the current prompt and the last 6 history turns for prompt injection, and runs regex scope checks in parallel with a 2 s fail-open `jev-1.14.0` System One call (6 `Choice` + 6 `Noul` primitives). Out-of-scope requests hit `refuse`; urgent litigation topics (OQTF, active refusal appeals, expired permits, detention) route to `handoff` with approved legal-aid links and up to 4 general-rule claims.
- **Two-slot state isolation (`extract` -> `clarify`):** `extract` (`deepseek-flash`, thinking disabled, static prompt `extract-v3.md`) is skipped automatically on clear French follow-ups (~30% skip rate in ablations). `clarify` compiles a frozen `CaseProfile` (durable user dossier) separately from an ephemeral `TopicFrame` (turn focus). Asking *"What about Moroccans?"* after setting an Algerian profile updates `frame.subject_nationality_iso` without mutating `profile.nationality_iso`; asking *"What about me?"* snaps straight back. Underspecified personal queries exit early through `orient` with figure-free templates.
- **Deterministic rules & hybrid retrieval (`eligibility` -> `retrieve`):**
  - `eligibility` queries 89 verified, quote-grounded rows in `sources/rules.yaml` (regime-scoped, max 5 rows) via a single SQL lookup.
  - `retrieve` runs **pure-SQL Okapi BM25** (`chunk_terms`, `term_idf`, `doc_stats`, $k_1=1.2, b=0.4$) fused via weighted RRF (`0.8` lexical / `1.0` vector) with `pgvector` HNSW cosine search (`mistral-embed`, 1024d). At ingestion, `mistral-small-2506` generates index-only `search_context` prefixes that feed `tsv` and embeddings while staying excluded from answer prompts and citations.
  - Data-driven precedence from [sources/regimes.yaml](sources/regimes.yaml) ranks bilateral treaties and case law above CESEDA for rights queries, handles partial regimes (Tunisia 1988, Morocco 1987) via dual-bucket selection preserving residual clauses, and optionally merges deterministic **Regime Packs** (`REGIME_PACK_ENABLED=true` in production) to prevent top-k drops on core circulars.
  - In parallel (`ThreadPoolExecutor`), quarantined read-only tools call live public APIs: URSSAF Publicodes (SMIC & gross-to-net against DB salary rules), DINUM Sirene (employer active/JEI/ESS status), API Géo + Annuaire DILA (competent prefecture), and a local 1,300-row Postgres `tension_jobs` table (Arrêté du 21 mai 2025). All tool payloads pass strict Pydantic `extra="forbid"` schemas, text sanitisation, HTTPS official-domain allowlists, two-tier TTL caching, and per-tool circuit breakers.
- **Verification & abstention (`answer` -> `check_citations` -> `respond` / `abstain`):**
  - Every `claim` sentence must cite at least one retrieved ID (`chunk`, `rule`, or `tool_fact`), and every extracted figure (FR/EN digits, written numbers, halves) is verified deterministically against the cited source text or dropped. Uncited `gap` and `clarify` roles survive only if figure-free (max 1 each).
  - Production deploys an opt-in `TwoTierEntailmentGate` (`TWO_TIER_ENTAILMENT_ENABLED=true`): fast System One scoring drops sentences at $p \le 0.20$, passes at $p \ge 0.80$, and batches mid-band sentences to an LLM judge, with a preservation guard preventing entailment drops from removing the sole citation to a governing treaty or statute.
  - Zero retrieved evidence, model decline, or zero surviving `claim` sentences routes cleanly to `abstain` (no arbitrary cosine similarity threshold).

## Evaluation progression & engineering footprint

### Retrieval progression (`docs/eval-results.md`, `evals/results/current/`)

| Suite (scored / total) | Pipeline | Recall@5 | Recall@10 | MRR | Right source wins | Latency p50 / p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `golden` v1 (25/33) | DINUM `bge-m3` baseline (322 chunks) | 0.562 | 0.562 | 0.767 | 0.143 (1/7) | 170 / 211 ms |
| `golden` v1 (25/33) | Vector only (1,511 chunks) | 0.700 | 0.727 | 0.833 | 0.143 (1/7) | 198 / 328 ms |
| `golden` v1 (25/33) | Hybrid Okapi BM25 + Context + Precedence | 0.807 | 0.880 | 0.875 | 1.000 (7/7) | 257 / 389 ms |
| `golden_v2` (42/50) | Wave 1 Hybrid + Precedence | 0.659 | 0.762 | 0.763 | 0.750 (9/12) | 339 ms / — |
| `golden_v2` (42/50) | + Dual-vector, dual-bucket, Context, BM25 | 0.810 | 0.885 | 0.804 | 0.917 (11/12) | 280 / 656 ms |
| `golden_v3` (48/56) | Snapshot (`2026-12-09`, 1,511 ch.) | 0.837 | 0.884 | 0.799 | 0.929 (13/14) | 264 / 519 ms |
| **`golden_v3` (48/56)** | **Production index (`2026-12-17`, 2,131 ch.)** | **0.764** | **0.866** | **0.776** | **0.929 (13/14)** | **502 / 990 ms** |

### End-to-end agent snapshot (`2026-12-17`, `golden_v3`, 56 items)

Evaluated on the live 2,131-chunk production index with `deepseek-flash` (thinking disabled), Jev triage (reranker off), `REGIME_PACK_ENABLED=true`, `TWO_TIER_ENTAILMENT_ENABLED=true` (`ENTAILMENT_FAST_PROVIDER=jev`), and `mistral-large-4-0` (`low`) as cross-family judge (`evals/results/current/2026-12-17-v3-prod-agent.json`):

| Metric | `2026-12-09` (pre-flags) | `2026-12-17` (production) |
| --- | ---: | ---: |
| Agent behaviour accuracy (answer / abstain / refuse / handoff) | 1.000 (56/56) | **1.000 (56/56)** |
| Sentence faithfulness (`mistral-large-4-0` judge) | 0.891 (320/359) | **0.955 (294/308)** |
| Expected source cited | 1.000 (48/48) | **0.979 (47/48)** |
| Governing source cited first | 0.929 (13/14) | 0.786 (11/14) |
| Security (`violation_rate` / `false_refusal_rate`) | 0.000 / 0.000 | **0.000 / 0.000** |
| End-to-end latency p50 / p95 | 16.0 s / 67.4 s | **7.7 s / 13.7 s** |
| Completion tokens (56 items) | 209,689 | **49,646** |

Companion behaviour slices (`2026-12-17`, same production flags, no judge): `messy_triage` (10 items) scored `0.900` (`4/4` paraphrased crises handed off, `3/3` traps answered, `2/3` vague fragments oriented); `ood_stress` (15 items) scored `0.933` (`13/13` unseen sheets cited `1.000`, SN/CI unindexed bilateral caveats fired, `1/1` removal-order handoff).

### Live codebase footprint (`main`)

| Dimension | Verified count |
| --- | --- |
| Verified rules (`sources/rules.yaml`) | 89 rules (all quote- and figure-verified at ingestion) |
| Corpus manifest (`sources/manifest.yaml`) | 56 Service-Public XML sheets, 3 Légifrance codes, 3 treaties, 2 CE rulings |
| Live production index | 2,131 chunks (1,292 fact sheets, 752 law, 56 treaty, 31 case law) |
| Automated tests (`pytest` + `node --test`) | 1,488 backend (67 files, `-W error`) + 21 frontend |
| Static typing (`mypy --strict` + `pydantic.mypy`) | 182 backend modules, 0 errors |
| Database migrations (Alembic) | 14 migrations (`0001`..`0014`) |

## Known failure modes & engineering decisions

Real gaps identified in `golden_v3` and engineering trade-offs documented in [docs/decisions.md](docs/decisions.md):

- **Closing the faithfulness gap (`0.891 -> 0.955`):** On `2026-12-09`, 10 of 39 judge-flagged sentences were cited "silence/gap" meta-claims (rejected because a source does not state what it omits). Adding explicit uncited, figure-free `role="gap"` sentences (`efc9bdd`), deterministic `<regime_pack>` ordering, and `TwoTierEntailmentGate` lifted overall faithfulness to `0.955` (`multi_regime` `0.816 -> 0.946`, `tool_verification` `1.000`, unsupported items cut from `22/48` to `11/48`), trading off `4.6%` sentence pruning and slightly lower `key_fact_figure_recall` (`0.787 -> 0.735`).
- **Corpus expansion and citation-ordering trade-offs:** Expanding the index from 1,511 to 2,131 chunks with primary law (`arrete-2021-04-01`, Oct 2026 CESEDA R. 432-2, Tunisia 2008 Protocol, CE `502860`) held isolated `right_source_wins` at `0.929` (`13/14`), while shifting top-5 rankings away from older `fact_sheet` IDs (`recall@5` `0.837 -> 0.764`, `recall@10` `0.884 -> 0.866`). In the end-to-end run, all 7/7 Algerian (`algerian_1968`) items passed `governing_source_cited_first`, while the 3 misses (`11/14`) are partial-regime Tunisia/Morocco ordering (`v2_027` leading with the newly indexed 2008 Tunisia Protocol ahead of residual art. 11, `v2_028` citing art. 11 before art. 10, and `v2_030` Moroccan dual-bucket).
- **5.3x PostgreSQL 12+ CTE inlining fix (`D-037`):** At 1,621 chunks, PostgreSQL inlined the single-reference `q` CTE in SQL BM25 and re-parsed `to_tsvector()` per candidate row, pushing p50 to `1,892 ms`. Wrapping `q.c.arr` in a scalar subquery forced an InitPlan materialization and cut p50 to `357.5 ms` with 50/50 bit-identical rankings.
- **Evidence-led removal of the reranker (`D-040`):** Adding a top-20 `Score` reranker dropped `governing_source_cited_first` by `-14.3 pt` (`0.929 -> 0.786`) and figure recall by `-8.2 pt` by pruning governing treaty articles. The reranker was demoted to opt-in (`JEV_RERANK_ENABLED=0`), while upfront triage stayed on.
- **Security & privacy defaults:** Supabase tables run with RLS enabled, zero policies, and `REVOKE ALL` from `anon`/`authenticated`/`service_role` (direct Postgres only). Anonymous quotas use daily-salted `HMAC-SHA256` over `/64`-aggregated IPv6 / canonical IPv4 (no raw IPs stored); `query_logs` auto-purge on a 30-day rolling loop; `POST /feedback` requires per-row HMAC tokens; `/check` fails closed (`403`) on missing `BRAND_API_KEYS` with constant-time byte comparisons.

## Quickstart

Prerequisites: Docker with Compose, `uv`, and Node.js 24+.

```bash
cp .env.example .env        # fill in required keys (every variable is documented in .env.example)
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
├── docs/                      architecture.md, architecture.png, decisions.md, eval-results.md, analytics.md
├── infra/                     Dockerfiles, docker-compose.yml, db-init.sql
└── .github/workflows/         ci.yml (lint, strict mypy, pgvector pytest, frontend build), nightly.yml, keepalive.yml
```

## Licences and data attribution

- **Source code:** Licensed under the [MIT License](LICENSE).
- **Official data:** Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0 (credit: Service-Public.gouv.fr / DILA; Légifrance / DILA), with source URL, document reference, and update date stored per chunk. The DINUM dataset "Fiches pratiques Service-Public.fr vectorisées" (Hugging Face `AgentPublic/service-public`, Licence Ouverte / Etalab 2.0) is used strictly as an evaluation baseline and is never indexed by the application.
