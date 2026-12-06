# PLAN.md — roadmap

Read AGENTS.md first. Work one phase at a time; each phase ends when its "Done when"
passes, with tests. Don't start the next phase until Walid asks.

The original Step 0–8 build plan is complete: Steps 0–7 shipped (PISTE client, ingestion
+ index, golden set + eval harness, LangGraph agent, SQL rules tool, deploy + tracing +
metrics, injection suite + FR/EN polish — see `docs/decisions.md` D-001…D-031 and the
merged `main` history). This roadmap replaces it.

---

## Phase 1 — Core engine & PermiPath v1 ✅ (completed)

The conversational advisor and tool layer, merged as `V2 expansion`:

- Hybrid retrieval (FTS + pgvector, RRF) with data-driven precedence for the DZ / TN / MA
  bilateral regimes and EU free movement (`sources/regimes.yaml`).
- LangGraph agent: silent intent extraction (`mistral-small-2506`), clarify, orient,
  eligibility (rules table), retrieve, answer (`answer.md`), citation checking, tool-fact
  fallback; refuse / handoff / abstain branches; FR/EN.
- Deterministic zero-auth tools: salary thresholds (URSSAF Publicodes), job tension
  (Arrêté 21 mai 2025), employer lookup (DINUM), local prefecture (API Géo + Annuaire).
- Guardrails: PII scrubbing, prompt-injection detection, scope classifier, daily
  question limit, monthly spend cap, circuit breakers everywhere.
- Frontend: Next.js 16 app with session threads, location picker, tool cards, metrics
  page, light/dark theme.

**Status:** done. Quality gates: `uv run --project backend pytest -q` green; golden-set
evals in `reports/`.

## Phase 2 — Prod release & public metrics ✅ (completed)

Shipped: the app runs on its public URL and the repo carries current, verifiable numbers.

- Backend on Render (Frankfurt, `render.yaml`, `autoDeployTrigger: checksPass`), frontend on
  Vercel, database on Supabase (EU) with RLS enabled and Data API roles locked
  (migration `0007`, D-022).
- Nightly source refresh + regulatory drift check (`.github/workflows/nightly.yml`):
  migrations, ingestion of all official sources, embedding of new/modified chunks only,
  golden source-reference validation, retrieval smoke-eval artifact.
- Public metrics: the current 1,315-chunk golden benchmark table is exported to
  `frontend/src/app/metrics/data.json` (`evals.export_metrics`) and shown on the debloated
  `/metrics` page; the same numbers are documented in `README.md` and `docs/eval-results.md`.

## Phase 3 — Multi-brand engine readiness ✅ (completed, D-030)

The backend is reusable under another brand/domain without forking it, keeping every
AGENTS.md rule (official sources, privacy, no advice).

- Per-deployment origin allowlist via `CORS_ORIGINS` and constant-time `BRAND_API_KEYS`
  (`X-API-Key`) brand authentication (`app/brands.py`).
- `(brand, client IP)` rate-limit isolation: the daily counter is scoped to
  `HMAC(day_key, "{brand}:{ip}")`, so B2B and B2C traffic never collide and no raw IP is
  stored.
- Schema-stable `POST /eligibility/check` (`app/eligibility.py`,
  `app/schemas/eligibility.py`) sharing the exact same engine as `/ask`: hybrid retrieval,
  data-driven regime precedence (`sources/regimes.yaml`: DZ/TN/MA/EU/CESEDA), deterministic
  tools, pre-model prompt-injection guardrails, and per-check token/spend logging.

## Phase 4 — Standalone B2B utility page ✅ (completed)

- Isolated `/check` Hiring Pre-Check route (`CheckForm`): structured input (nationality,
  salary, job, employer, diploma-level offer), compliance brief, and 4 deterministic check
  cards (salary thresholds, job tension, employer, local office).
- Article-level inline `[n]` summary citations, built from the same retrieved chunks as the
  agent's answers.
- Zero-persistence client-side PDF export of the compliance brief via
  `@react-pdf/renderer` (nothing stored server-side, rule 5).
- Server-side `/api/check` proxy forwarding `X-Forwarded-For` and the server-only
  `PERMIPATH_API_KEY`; the brand API key never reaches the browser.

## Phase 5 — Scope widening & provider-outage resilience ✅ (completed, D-032/D-033)

- Scope widened to the full indexed residence-permit perimeter (D-032): production
  `ENABLED_TOPICS=naturalisation,family_reunification,other_permit` set in `render.yaml`,
  `.env.example` and the local compose stack; routing pinned by all 50 `golden_v2` items in
  `test_scope.py`. HANDOFF and injection refusals remain non-disableable.
- `golden_v2` held-out eval (50 items) benchmarked on the PROD corpus and published on
  `/metrics`, `README.md` and `docs/eval-results.md`.
- Provider-outage resilience (D-033): retrieval degrades to lexical-only ranking when
  `mistral-embed` fails instead of hard-failing; optional `FALLBACK_ANSWER_MODEL=deepseek`
  (local stack only) retries `/ask` and `/eligibility/check` once against the direct DeepSeek
  API when the Mistral answerer raises. Production behaviour unchanged unless the env is set.

## Later / optional

- Expanded Judilibre (case law) coverage via PISTE.
- Cross-encoder reranker if citation accuracy plateaus.
- Per-brand aggregate analytics on `/metrics` (B2B usage, aggregates only).
- Partner handoff directory (lawyer / association) for handoffs.
