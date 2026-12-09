# PermiPath

Bilingual (EN/FR) question-answering service for foreign nationals in France about residence
permits and work authorisations — from the student visa to employee/talent permits, visitor and
family permits, long-term residence and naturalisation. Answers are generated only from
official sources (Légifrance, Service-Public.gouv.fr, ANEF) and always cite them. The service
provides general information, not legal advice.

> Bilingual (FR/EN) RAG agent live on Render + Supabase (EU). Public evaluation dashboard at `/metrics`.

Two surfaces share one engine:

- **`/` — conversational advisor:** chat with the LangGraph agent, silent intent
  extraction, D-031 inline context chips (`missing_context` panel and user-voice
  `follow_ups` that re-run the same query with more context).
- **`/check` — structured Hiring Pre-Check (B2B):** hiring teams and employers fill in
  nationality, salary, job, employer and diploma-level offer and get a compliance brief
  with 4 deterministic check cards, article-level inline `[n]` summary citations and a
  zero-persistence, client-side PDF export.

Bilateral and EU regimes apply through data-driven precedence from `sources/regimes.yaml`
(`rag/precedence.py`), never hardcoded: the 1968 Franco-Algerian agreement governs Algerian
residence rights with complete exclusivity; the 1988 Tunisian and 1987 Moroccan agreements
override CESEDA with partial exclusivity on the provisions they cover; EU/EEA/Swiss nationals
fall under free-movement rules. Every answer states which text governs.

## Evaluation summary (golden_v2, 50 verified items, 1,315 chunks, 27 verified rules)

Every metric is exported from archived reports in `evals/results/current/` into
`frontend/src/app/metrics/data.json` (`docs/eval-results.md`, public `/metrics` page).

### Retrieval (production hybrid + precedence + diversity, golden_v2, 2026-12-06)

| Metric | Value |
|--------|-------|
| Source recall@5 / @10 | 0.659 / **0.762** |
| MRR | 0.763 |
| Right source wins (precedence items) | 0.750 |
| Latency p50 / p95 | 445 ms / 1,362 ms |

Per slice, recall@10: core 0.802 · expanded_immigration 0.950 · multi_regime 0.750
(right-source-wins 0.625) · tool_verification 0.458 (tool answers come from the deterministic
tools and rules table, not from chunk retrieval).

### End-to-end agent

golden v1 reference (2026-12-06, `deepseek-v4-1-flash-1017` via the Mistral EU API, judge
`mistral-large-4-0`): faithfulness **1.000** (180/180 sentences), behaviour accuracy 0.969
(31/32), expected source cited 1.000.

golden_v2 agent run: pending the Mistral API budget reset. Rerun with
`uv run --project backend python -m evals.agent --set golden_v2 --enabled-topics naturalisation,family_reunification,other_permit --judge --out evals/results/current/2026-12-06-v2-agent-judge.json`,
then `uv run --project backend python -m evals.export_metrics` to add it to `/metrics`.

`POST /ask` defaults to `deepseek-flash` on the direct DeepSeek API (China-hosted) when
`DEEPSEEK_API_KEY` is set, else the Mistral EU model (`zai-glm-5-3`); models are selectable
per request and listed with EU/CN region badges via `GET /models` (D-041).

## Repository layout

| Path | Contents |
|------|----------|
| `backend/` | FastAPI app (`app/`: `/ask`, `/eligibility/check`, brand auth), ingestion, LangGraph RAG pipeline (`rag/`), deterministic zero-auth tools (`tools/`: salary, tension, employer, runtime), guardrails (`scope`, `nationality`, `injection`, `pii`), database (`db/`) |
| `frontend/` | Next.js 16 (App Router, TypeScript, Tailwind v4, Light/Dark mode, FR/EN UI): `/` conversational advisor, `/check` Hiring Pre-Check, `/metrics` page, server-side `/api/ask` and `/api/check` proxies |
| `render.yaml` | Render Blueprint for `backend/` (`infra/backend.Dockerfile`, Frankfurt) |
| `infra/` | Docker Compose stack and Dockerfiles |
| `sources/` | Source manifest (`manifest.yaml`), bilateral/EU regime precedence (`regimes.yaml`), treaty consolidations, verified rules (`rules.yaml`) |
| `evals/` | Golden set, retrieval/agent/judge runners, `export_metrics.py`, archived reports (`results/`) |
| `docs/` | Architecture (`architecture.md`), decision log (`decisions.md`, D-001–D-044), evaluation results (`eval-results.md`) |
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
| `POST http://localhost:8000/ask` | Agent: `{"question": "...", "lang": "fr", "stage": "renewing", "nationality": "unknown"}` (only `question` required). Optional `Authorization: Bearer <supabase-jwt>` header selects the tier: anonymous `DAILY_QUESTION_LIMIT=10` per UTC day, account `ACCOUNT_DAILY_QUESTION_LIMIT=100` (D-044; the frontend's `/api/ask` proxy forwards the Supabase session token automatically). A 200 body carries an optional `quota` field `{limit, used, remaining}` and `query_log_id`; 429/503 keep `{"detail": outcome}` and add `X-Quota-Limit`/`X-Quota-Used`/`X-Quota-Remaining`. 429 when the daily limit is reached, 503 when the monthly spend cap is reached (D-020). Architecture: `docs/architecture.md`. |
| `POST http://localhost:8000/feedback` | Thumbs vote on a `query_logs` row: `{"query_log_id": 1, "feedback": "up"|"down"}`; first vote wins (409 `already_voted`), 404 `not_found` on unknown/purged ids (D-044). |
| `POST http://localhost:8000/eligibility/check` | Brand-scoped structured eligibility verdict (D-030); requires a valid `X-API-Key` when `BRAND_API_KEYS` is set (local dev runs as `brand_id="dev"` without one). |
| http://localhost:8000/docs | OpenAPI documentation |
| http://localhost:3000 | Frontend (`/` conversational advisor, `/check` Hiring Pre-Check, `/metrics`) |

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
| `evals.agent` | Runs every verified item through the agent graph (`mistral-embed`, `mistral-medium-2604`; billed) and writes `reports/<date>-agent.json`: behaviour accuracy, cited sources, governing source first, key-fact figure recall, sentences removed, tokens, latency. Flags: `--rules verified\|all\|none`, `--judge` (`mistral-large-4-0`, `--judge-reasoning low\|medium\|high`), `--provider mistral\|deepseek` (offline comparison only), `--model MODEL`, `--dump-judge-prompts PATH` (writes the rendered faithfulness judge prompts per answered item), `--apply-judge-verdicts PATH` (merges external judge verdicts into an unjudged report without API calls; requires `--in`, `--prompts`, `--out`). |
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
| `SUPABASE_URL` | backend | Production | Supabase project URL; the backend verifies Auth Bearer JWTs against its JWKS (`app/supabase_auth.py`, D-044). Must match the frontend's `NEXT_PUBLIC_SUPABASE_URL`. |
| `SUPABASE_DATABASE_URL` | local | No | Production database, for deliberate local loads (migrations, ingestion, rules). Not read by the application. |
| `TEST_DATABASE_URL` | local | No | Disposable database for `db`-marked tests. |
| `MISTRAL_API_KEY` | local, backend, GitHub | Yes | Generation and embeddings. The project uses a Mistral Pro subscription; a key without a billing plan is refused with HTTP 402. |
| `PISTE_CLIENT_ID`, `PISTE_CLIENT_SECRET` | local, GitHub | For ingestion | PISTE OAuth credentials for the Légifrance API. |
| `PISTE_ENV` | local, GitHub | No | `sandbox` (default) or `prod`. `PISTE_OAUTH_URL` / `PISTE_API_URL` override the hosts. |
| `DAILY_QUESTION_LIMIT` | backend | No | Questions per anonymous visitor per UTC day (D-020); account holders get `ACCOUNT_DAILY_QUESTION_LIMIT` instead. |
| `ACCOUNT_DAILY_QUESTION_LIMIT` | backend | No | Questions per UTC day for a logged-in account (two-tier limit, D-020). |
| `MONTHLY_SPEND_CAP_EUR` | backend | No | Estimated monthly spend at which `/ask` pauses (D-020). |
| `IP_HASH_SECRET` | backend | Production | Secret for the daily visitor hash. |
| `INTERNAL_PROXY_SECRET` | backend, frontend | Production | Shared secret between the Next.js proxy and the backend: with `FORWARD_CLIENT_IP=true` the proxy sends `X-Proxy-Secret` + `X-Client-IP` (rightmost inbound XFF entry); the backend honours `X-Client-IP` only on a constant-time match (D-044). Same value on both services. |
| `TRUST_FORWARDED_FOR` | backend | Production | `true` behind the host's proxy (rightmost `X-Forwarded-For` entry). |
| `PRICE_CHAT_INPUT_PER_M`, `PRICE_CHAT_OUTPUT_PER_M`, `PRICE_EMBED_INPUT_PER_M` | backend | No | Mistral list prices (USD per million tokens) for the spend cap and trace costs. |
| `CORS_ORIGINS` | backend | Production | JSON list or comma-separated allowed browser origins (the Render frontend origin). |
| `BRAND_API_KEYS` | backend | Production | Comma-separated `brand:<secret>` pairs. When set, brand-scoped routes (`POST /eligibility/check`) require a valid `X-API-Key` (constant-time compare); empty (local dev) runs them as `brand_id="dev"` (D-030). |
| `PERMIPATH_API_KEY` | frontend | Production | Server-only brand API key for the `/api/check` proxy, matching a `brand:<secret>` entry of the backend's `BRAND_API_KEYS` (the `<secret>` part, raw). Never exposed to the browser (D-030). |
| `TRACING_MODE` | local, backend | No | `off`, `full` (local, evals) or `metadata` (production, no text; D-021). |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, `LANGFUSE_ENVIRONMENT` | local, backend | With tracing | Langfuse project keys, region URL and environment name. |
| `WARM_START` | backend | No | `true` to build the agent at server startup instead of on the first `/ask` (D-024). |
| `DEEPSEEK_API_KEY` | local, backend | No | DeepSeek API key (platform.deepseek.com). When set, the direct DeepSeek API (CN) becomes the DEFAULT answerer; the Mistral EU models stay selectable (`GET /models`, D-041). Also usable as the `FALLBACK_ANSWER_MODEL` target (D-033). |
| `BACKEND_URL` | frontend | Production | Backend API base URL on Render (server side only; takes precedence over `API_URL`). |
| `API_URL` | local, frontend | Fallback | Fallback backend URL when `BACKEND_URL` is unset (server side only). |
| `NEXT_PUBLIC_SUPABASE_URL` | frontend | Production | Supabase project URL, exposed to the browser for `@supabase/ssr` (sign-up/sign-in/reset; the `/api/ask` proxy reads the session cookies and forwards the access token as `Authorization: Bearer`, D-044). |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | frontend | Production | Supabase publishable (anon) key — the only key the browser may hold; the service_role key is never used by the frontend. |

## Deployment and scheduled jobs

- **Render (`render.yaml`):** deploys `backend` (Docker via `infra/backend.Dockerfile`, Frankfurt) alongside the Next.js `frontend`. `frontend` proxies requests server-side to `backend` using `BACKEND_URL` (or `API_URL`).
- **Database (Supabase, EU):** Postgres + pgvector over the Session pooler (`?sslmode=require`), with RLS enabled and Data API roles revoked (migration `0007`, D-022).
- **Nightly refresh (`.github/workflows/nightly.yml`):** scheduled at `03:00 UTC` when `vars.NIGHTLY_ENABLED=true` (or manually via `workflow_dispatch`). Runs migrations, ingests all official sources, embeds only new/modified chunks, validates golden source references, and uploads a retrieval smoke-eval artifact.

## Data sources and licences

Content from Service-Public.gouv.fr and Légifrance is reused under Licence Ouverte 2.0
(credit: Service-Public.gouv.fr / DILA; Légifrance / DILA).

The evaluation baseline uses "Fiches pratiques Service-Public.fr vectorisées" (DINUM,
<https://huggingface.co/datasets/AgentPublic/service-public>), Licence Ouverte / Etalab 2.0,
built from Service-Public.gouv.fr / DILA content. It is never indexed by the application.
