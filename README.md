# PermiPath

Bilingual (EN/FR) question-answering service for international students in France about
residence permits, from the student visa to the change of status to an employee permit.
Answers are generated only from official sources (Légifrance, Service-Public.gouv.fr, ANEF)
and always cite them. The service provides general information, not legal advice.

> Bilingual (FR/EN) RAG agent live on Vercel Services + Supabase (EU). Public evaluation dashboard at `/metrics`.

Algerian nationals are covered with explicit source precedence: the Franco-Algerian agreement of
27 December 1968 governs their residence rights; CESEDA and service-public govern procedure.

## Evaluation summary (golden set v1, 32 verified items)

Every metric is exported from archived reports in `evals/results/` (`docs/eval-results.md`,
public `/metrics` page).

### Retrieval (`hybrid-precedence` vs. Service-Public pre-vectorised baseline)

| Metric | Baseline (`bge-m3`, DINUM dataset) | Current (`mistral-embed`, hybrid + precedence + diversity) | Delta |
|--------|------------------------------------|------------------------------------------------------------|-------|
| Source recall@5 | 0.563 | **0.799** | +0.236 |
| Source recall@10 | 0.563 | **0.875** | +0.312 |
| MRR | 0.767 | **0.849** | +0.082 |
| Algerian right-source-wins | 0.143 | **1.000** | +0.857 |

### End-to-end agent (`mistral-large-4-0` faithfulness judge)

| Metric | Judged baseline (`mistral-small-2603`, `v4`) | Production (`mistral-medium-2604`, `v5` + diversity + rules) | Delta |
|--------|----------------------------------------------|--------------------------------------------------------------|-------|
| Faithfulness (supported / judged sentences) | 0.787 (122/155) | **0.937** (`0.946` prior to rules expansion) | +0.150 |
| Key-fact figure recall | 0.529 | **0.692** | +0.163 |
| Expected source cited | 0.958 | **1.000** | +0.042 |
| Items citing verified rules | 1 / 24 | **8 / 23** | +7 |
| Behaviour accuracy | 1.000 | **0.969** | -0.031 |
| Sentences removed by citation checker | 0.0 % | **0.0 %** | 0.0 % |
| Latency p50 (ms) | 1,929 | 2,511 | +582 |

> Caveat: prompts, hybrid weights and precedence rules were tuned on the 32 items of golden v1.
> A held-out golden v2 split is planned to measure out-of-sample generalization.

## Repository layout

| Path | Contents |
|------|----------|
| `backend/` | FastAPI app (`app/`), ingestion, LangGraph RAG pipeline (`rag/`), guardrails (`scope`, `nationality`, `injection`), database (`db/`) |
| `frontend/` | Next.js 16 (App Router, TypeScript, Tailwind v4, Light/Dark mode, FR/EN UI, `/metrics` page, server-side `/api/ask` proxy) |
| `vercel.json` | Vercel Services multi-service config (`frontend` public on `/(.*)`, `backend` internal via `BACKEND_URL` binding) |
| `render.yaml` | Optional standalone Render Blueprint for `backend/` |
| `infra/` | Docker Compose stack and Dockerfiles |
| `sources/` | Source manifest (`manifest.yaml`), Franco-Algerian consolidation, verified rules (`rules.yaml`) |
| `evals/` | Golden set, retrieval/agent/judge runners, `export_metrics.py`, archived reports (`results/`) |
| `docs/` | Architecture (`architecture.md`), decision log (`decisions.md`, D-001–D-027), evaluation results (`eval-results.md`) |
| `.github/workflows/` | CI (`ci.yml`), nightly source refresh + smoke eval (`nightly.yml`), Render keepalive (`keepalive.yml`) |

## Local development

### Prerequisites

- Docker with the Compose plugin
- For running checks outside containers: `uv` and Node.js 24+

### Start the stack

```bash
cp .env.example .env    # optional for the stack; required for API keys later
docker compose up --build
```

| URL | Service |
|-----|---------|
| http://localhost:8000/health | API health check |
| `POST http://localhost:8000/ask` | Agent: `{"question": "...", "lang": "fr", "stage": "renewing", "nationality": "unknown"}` (only `question` required). 429 when the visitor's daily limit is reached, 503 when the monthly spend cap is reached (D-020). Architecture: `docs/architecture.md`. |
| http://localhost:8000/docs | OpenAPI documentation |
| http://localhost:3000 | Frontend |

On start, the backend applies all database migrations.

### Backend checks

```bash
cd backend
uv sync
uv run ruff check . ../evals && uv run ruff format --check . ../evals
uv run mypy
uv run pytest                 # tests marked `db` are skipped without TEST_DATABASE_URL
```

Tests marked `db` apply and roll back migrations. They are destructive and run only when
`TEST_DATABASE_URL` points to a disposable database (the local stack provides
`permipath_test`):

```bash
TEST_DATABASE_URL=postgresql://permipath:permipath@localhost:5432/permipath_test uv run pytest
```

### Légifrance (PISTE) live check

Needs `PISTE_CLIENT_ID` and `PISTE_CLIENT_SECRET` in `.env`:

```bash
cd backend
uv run python -m ingestion.legifrance.check --article L422-1 --date 2026-11-26
```

It fetches a token, locates CESEDA and prints the article version in force on the date.
`--dump DIR` saves the raw responses.

### Ingestion and embedding

Sources are selected in `sources/manifest.yaml`. Ingestion needs `DATABASE_URL` (the local
stack's database by default) and, for Légifrance and the Franco-Algerian agreement, the PISTE
credentials. Embedding needs `MISTRAL_API_KEY`.

```bash
docker compose up -d db                                  # local Postgres + pgvector
cd backend
uv run alembic upgrade head
uv run python -m ingestion run --all --dry-run          # load and chunk, no database access
uv run python -m ingestion run --all                    # sync chunks, versions, changelog
uv run python -m ingestion embed --dry-run              # chunks, characters, requests to send
uv run python -m ingestion embed                        # fill missing embeddings (mistral-embed)
```

| Command | Effect |
|---------|--------|
| `run --all` / `run --source sp\|legifrance\|treaty\|case_law\|rules` | Loads the selected sources and syncs them: new chunks added, changed chunks archived and their embedding reset, removed chunks deleted; one changelog entry per change. Re-running without source changes writes nothing. |
| `run --source rules` | Checks every row of `sources/rules.yaml` against the index (source indexed, quote verbatim, value figures in the quote) and replaces the `rules` table; nothing is loaded if a row fails. `--all` runs it after the sources. With `--dry-run`, checks only. |
| `run ... --date YYYY-MM-DD` | In-force date for legal texts (default: today, UTC). |
| `embed` | Embeds every chunk whose embedding is empty, in batches of at most 32 chunks and 40,000 characters, one transaction per batch. An interrupted run resumes where it stopped. Billed per input token; the token count is printed. |
| `embed --limit N` | Embeds at most N chunks. |

Exit codes: `0` success, `1` a source or the provider failed, `2` configuration error.

### Evaluation

The golden set is `evals/golden/golden.yaml` (schema and rules: `evals/golden_set.py`). Commands
run from the repository root with the backend environment:

```bash
uv run --project backend python -m evals.validate [--check-sources] [--require-verified]
uv run --project backend python -m evals.draft add --question "..." --lang fr --stage working
uv run --project backend python -m evals.draft sources F2713          # find must_cite references
uv run --project backend python -m evals.run_evals --set golden --pipeline vector
uv run --project backend python -m evals.baseline fetch               # baseline snapshot
uv run --project backend --group baseline python -m evals.run_evals --pipeline baseline-sp
uv run --project backend --group baseline python -m evals.grid    # model x corpus grid
uv run --project backend python -m evals.compare reports/BASE.json reports/NEW.json \
    --append docs/eval-results.md
```

| Command | Effect |
|---------|--------|
| `evals.validate` | Checks the schema and consistency rules and prints the set's mix. `--check-sources` confirms every `must_cite` source exists in the index; `--require-verified` rejects draft items. Runs in CI. |
| `evals.draft add` | Appends a draft item (next id, empty answer fields). Expected answers are written by the maintainer. |
| `evals.draft sources TEXT` | Lists source references whose title, id or URL contains TEXT. |
| `evals.run_evals` | Runs verified items (`--include-drafts` for all) through a retriever and writes `reports/<date>-<pipeline>.json` (git-ignored). Embeds each question with `mistral-embed`. |
| `evals.baseline fetch` | Saves the rows of the manifest's fact sheets from the pre-vectorised service-public dataset (`AgentPublic/service-public`) to `reports/cache/service-public-baseline.json`, with the dataset revision. |
| `run_evals --pipeline hybrid` | Hybrid retrieval of build step 4 (`rag.retrieval`): full-text and vector rankings fused with RRF, nationality detected from the question, sources in force today (D-016). |
| `run_evals --pipeline hybrid-precedence` | `hybrid` followed by `rag.precedence`: for Algerian residence-rights questions the agreement and case law are retrieved and ranked first (D-017). |
| `run_evals --pipeline baseline-sp` | Runs the baseline: questions embedded locally with BAAI/bge-m3 on CPU (optional dependency group `baseline`, about 2.2 GB of model files on first use), ranked against the dataset's own vectors. |
| `run_evals --pipeline bge-m3-index` | Model comparison: the index's chunks embedded locally with bge-m3 (cached in `reports/cache/`; the first run embeds every chunk on CPU, several minutes), ranked like `vector`. Needs `--group baseline`. |
| `evals.grid` | Embeds three corpora (`service-public` dataset chunks, the index's chunks of the same sheets, the whole index) with `mistral-embed` and local bge-m3, runs the golden set on each of the six cells and prints one table. Passage vectors are cached in `reports/cache/grid-*.json`; index vectors for `mistral-embed` come from the database. |
| `evals.agent` | Runs every verified item through the agent graph (`mistral-embed`, `mistral-medium-2604`; billed) and writes `reports/<date>-agent.json`: behaviour accuracy, cited sources, governing source first, key-fact figure recall, sentences removed, tokens, latency. Flags: `--rules verified\|all\|none`, `--judge` (`mistral-large-4-0`, `--judge-reasoning low\|medium\|high`), `--provider mistral\|deepseek` (offline comparison only), `--model MODEL`. |
| `evals.judge` | Calibrates the faithfulness judge (`rag.faithfulness`) against labelled sentences in `evals/golden/faithfulness.yaml` (`--reasoning low\|medium\|high`). |
| `evals.export_metrics` | Exports curated archived runs from `evals/results/` into `frontend/src/app/metrics/data.json` for the public `/metrics` page. |
| `evals.compare` | Renders the summary metrics of two reports and their difference as a markdown table. |

Metrics and report format: D-014 in `docs/decisions.md`; published comparisons:
`docs/eval-results.md`.

### Frontend checks

```bash
cd frontend
npm ci
npm run lint && npm run typecheck && npm run build
```

## Tracing

Langfuse tracing is off by default (`TRACING_MODE=off`). Set `TRACING_MODE=full` and the
`LANGFUSE_*` keys in `.env` to trace local runs; production uses `TRACING_MODE=metadata`, which
exports structure, model, tokens and cost without any question or answer text (D-021).

```bash
uv run --project backend python -m evals.agent --trace   # full traces + per-item scores
```

## Configuration

All configuration is read from environment variables. `.env.example` lists every variable with
where its value comes from and where it is set. Empty values count as unset.

| Variable | Set on | Required | Description |
|----------|--------|----------|-------------|
| `DATABASE_URL` | local, backend, GitHub | Yes | Postgres URL. `postgresql://` URLs are converted to the psycopg 3 driver. Production: Supabase session pooler. |
| `SUPABASE_DATABASE_URL` | local | No | Production database, for deliberate local loads (migrations, ingestion, rules). Not read by the application. |
| `TEST_DATABASE_URL` | local | No | Disposable database for `db`-marked tests. |
| `MISTRAL_API_KEY` | local, backend, GitHub | Yes | Generation and embeddings. The project uses a Mistral Pro subscription; a key without a billing plan is refused with HTTP 402. |
| `PISTE_CLIENT_ID`, `PISTE_CLIENT_SECRET` | local, GitHub | For ingestion | PISTE OAuth credentials for the Légifrance API. |
| `PISTE_ENV` | local, GitHub | No | `sandbox` (default) or `prod`. `PISTE_OAUTH_URL` / `PISTE_API_URL` override the hosts. |
| `DAILY_QUESTION_LIMIT` | backend | No | Questions per visitor per day (D-020). |
| `MONTHLY_SPEND_CAP_EUR` | backend | No | Estimated monthly spend at which `/ask` pauses (D-020). |
| `IP_HASH_SECRET` | backend | Production | Secret for the daily visitor hash. |
| `TRUST_FORWARDED_FOR` | backend | Production | `true` behind the host's proxy. |
| `PRICE_CHAT_INPUT_PER_M`, `PRICE_CHAT_OUTPUT_PER_M`, `PRICE_EMBED_INPUT_PER_M` | backend | No | Mistral list prices (USD per million tokens) for the spend cap and trace costs. |
| `CORS_ORIGINS` | backend | Production | JSON list of allowed browser origins (the Vercel domain). |
| `TRACING_MODE` | local, backend | No | `off`, `full` (local, evals) or `metadata` (production, no text; D-021). |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, `LANGFUSE_ENVIRONMENT` | local, backend | With tracing | Langfuse project keys, region URL and environment name. |
| `WARM_START` | backend | No | `true` to build the agent at server startup instead of on the first `/ask` (D-024). |
| `DEEPSEEK_API_KEY` | local | No | Optional evaluation-only key (`evals.agent --provider deepseek`); never used for user traffic (D-026). |
| `BACKEND_URL` | Vercel Services | Auto | Injected automatically on `frontend` by the `backend` service binding in `vercel.json`. Do not set manually. |
| `API_URL` | local, standalone frontend | Fallback | Fallback backend URL when running outside Vercel Services (server side only). |

## Deployment and scheduled jobs

- **Vercel Services (`vercel.json`):** deploys `frontend` (Next.js, public on `/(.*)`) and `backend` (FastAPI `app.main:app`, internal-only) in a single project. `frontend` calls `backend` privately through the `BACKEND_URL` service binding. Run locally with `vercel dev`.
- **Database (Supabase, EU):** Postgres + pgvector over the Session pooler (`?sslmode=require`), with RLS enabled and Data API roles revoked (migration `0007`, D-022).
- **Nightly refresh (`.github/workflows/nightly.yml`):** scheduled at `03:00 UTC` when `vars.NIGHTLY_ENABLED=true` (or manually via `workflow_dispatch`). Runs migrations, ingests all official sources, embeds only new/modified chunks, validates golden source references, and uploads a retrieval smoke-eval artifact.

## Data sources and licences

Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0
(credit: Service-Public.gouv.fr / DILA; Légifrance / DILA).

The evaluation baseline uses "Fiches pratiques Service-Public.fr vectorisées" (DINUM,
<https://huggingface.co/datasets/AgentPublic/service-public>), Licence Ouverte / Etalab 2.0,
built from Service-Public.gouv.fr / DILA content. It is never indexed by the application.
