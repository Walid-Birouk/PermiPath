# PLAN.md — roadmap

Read AGENTS.md first. Work one phase at a time; each phase ends when its "Done when"
passes, with tests. Don't start the next phase until Walid asks.

The original Step 0–8 build plan is complete: Steps 0–7 shipped (PISTE client, ingestion
+ index, golden set + eval harness, LangGraph agent, SQL rules tool, deploy + tracing +
metrics, injection suite + FR/EN polish — see `docs/decisions.md` D-001…D-029 and the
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

## Phase 2 — Prod release & recruiter-ready README/metrics

Ship v1 to real users and make the repo speak for itself in a job search.

- Prod deploy: EU host for the backend image, frontend on Vercel, DB (EU), DNS; PROD
  PISTE app if Légifrance PROD data is still ingested nightly.
- Freeze the public surface: `/`, `/metrics`, `/usage`, `/health`; verify CORS, rate
  limits and the spend cap against real traffic.
- README as the recruiter landing page: problem, architecture diagram, eval table
  (retrieval, faithfulness, citation accuracy, latency, cost), demo GIF, "what I would
  do next" section. Screenshots of the metrics page.
- A final eval run with the faithfulness judge on the full golden set; paste the table
  into the README and `docs/eval-results.md`.
- Soft launch to real students; failures become new golden items.

**Done when:** the app answers on its public URL, the README carries a current eval
table, and at least one real-user session is in the logs.

## Phase 3 — Multi-brand engine readiness

Make the backend reusable under another brand/domain without forking it, keeping every
AGENTS.md rule (official sources, privacy, no advice).

- Config-driven brand surface: origin allowlist per deployment via `CORS_ORIGINS`
  (already per-env) plus a documented brand config (name, locale set, notice texts) so a
  second frontend can sit on the same `/ask`.
- Structured `POST /eligibility/check` endpoint: machine-readable eligibility verdicts
  (permit, nationality/regime, thresholds met/unmet, sources, in-force dates) built on
  the same retrieval + rules + tools as `/ask` — one engine, two surfaces.
- Multi-regime hardening: `/eligibility/check` must state the governing regime
  (DZ/TN/MA/EU/CESEDA) and never answer a treaty case with CESEDA rules.
- Auth/API-key tier for B2B callers (per-key rate limits and spend caps, reusing
  `app.limits`), distinct from the public anonymous tier.

**Done when:** a second origin can call the API under its own brand config, and
`/eligibility/check` returns a schema-stable verdict for a golden sample with the same
eval numbers as `/ask`.

## Phase 4 — Standalone B2B utility page

A single-purpose product page on the same engine (e.g. "Can I change status with this
salary/offer?"): user fills salary, nationality, job, diploma-level offer → the engine
returns the permit path with sources.

- New frontend route (own brand skin from Phase 3 config) with no chat UI: structured
  input, structured eligibility verdict, source cards.
- Shareable, anonymised result links (no PII in URLs or storage, rule 5).
- Usage analytics per B2B key on the metrics page (aggregates only).
- Product polish: FR/EN, "not legal advice" notice, latency and cost budgets per check.

**Done when:** the page is live, a B2B key can be issued with its own cap, and an
end-to-end check (input → verdict → sources) passes a small dedicated eval set.

## Later / optional (unchanged)
- Judilibre (case law) via PISTE.
- Cross-encoder reranker upgrade if citation accuracy plateaus.
- Partner referral (lawyer / association) for handoffs.
- Content pipeline (RAG answer → short-video script), only once the B2B page is stable.
