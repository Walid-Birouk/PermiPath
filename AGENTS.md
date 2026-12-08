# AGENTS.md — PermiPath

## What this project is
A public, bilingual (FR/EN) RAG + agent web app that answers questions about French
immigration for foreign nationals and their families: residence permits and visas, work
authorisations, family reunification and vie privée et familiale (VPF), visitor and
entrepreneur/Passeport Talent permits, long-term residence and naturalisation (Code civil),
DZ/TN/MA bilateral regimes, and EU/EEA/Swiss free movement. Grounded ONLY in official
sources, cited at article level.

Real users and published metrics (retrieval quality, citation accuracy, "right source
wins", latency, cost) are the goal; revenue is not. Code, docs and commits are English;
answers are FR and EN.

## Scope
IN scope (residence or work journeys in France):
1. Arriving — visas and VLS-TS validation on ANEF, first residence permit (incl. student)
2. Renewing — one-year vs multi-year card, any permit category
3. Working — work authorisation, hour limits (incl. student work limits), internships
4. Changing status — e.g. student → salarié, job-search / business-creation permit (RECE),
   Passeport Talent
5. Job offer — change of status to salarié or talent – salarié qualifié
6. Settling — long-term residence (multi-year, resident, 10-year certificates), as information only

Also IN scope, unlocked via `ENABLED_TOPICS` once their official sources are indexed in the
manifest (D-029; production unlocks all three in `render.yaml`, D-032): `other_permit`
(visiteur F302, vie privée et familiale F2209, entrepreneur F35795, …), `family_reunification`
(F11166), `naturalisation` (F2213 + Code civil). A topic routed in scope with no indexed
source ends in `abstain`, never a fabricated answer.

OUT of scope (detect, refuse or hand off — never answer): asylum; appeals, refusals, OQTF,
expired permits, detention, anything urgent → handoff response. Short-stay/Schengen visas
and permit categories with no indexed source are never answered (refuse, or abstain when
the topic is unlocked).

## Bilateral regimes (DZ / TN / MA)
Regime precedence is data-driven from `sources/regimes.yaml` (`rag.precedence`), not
hardcoded. The agent applies and tests it:
- **Algeria (algerian_1968, complete exclusivity):** residence rights are governed by the
  Franco-Algerian agreement of 27 December 1968 (amended), not CESEDA. Residence rights →
  the agreement wins; general procedure (where/how to apply, ANEF, documents, fees) →
  CESEDA / service-public apply. Permits with no agreement equivalent (e.g. talent) are
  named as such, never silently transposed from CESEDA.
- **Tunisia (tunisian_1988) and Morocco (moroccan_1987, partial exclusivity):** the
  agreement overrides CESEDA on the provisions it covers; CESEDA governs the rest. The
  answer states which text governs.
- **EU/EEA/Swiss (eu_free_movement):** free-movement rules govern; non-EU CESEDA permits
  do not apply.
Never answer a treaty-national case with CESEDA residence rules without stating which
source governs.

## Non-negotiable rules
1. **Information, not advice.** (art. 54, loi du 31 décembre 1971) The app explains general
   rules; it never tells a user "in your case you should…". Every answer carries the "not
   legal advice" notice. Personal-situation questions get a general answer + handoff.
2. **Every factual sentence must be backed by a retrieved chunk, a sourced rules-table row
   or a quarantined tool fact.** Unsupported sentences are removed; low confidence →
   "I don't have an official source for this" + pointer to the right official page.
3. **Every answer shows sources** (article / sheet / treaty clause, with link), the
   in-force date used and the date the source was last checked.
4. **Official sources only** in the index. Forums and Facebook groups are NEVER indexed:
   they only supply real questions for the eval set. Secondary sources (e.g. GISTI
   consolidation) are labelled `secondary` and never outrank an official one.
5. **Privacy by design.** No accounts. Never persist user text. `query_logs` stores only:
   timestamp, journey stage, retrieved chunk IDs, latency, token counts, eval flags. The
   visitor identity is a daily-salted HMAC of the IP, never the IP itself. Immigration
   status is sensitive data under GDPR — treat all user input as sensitive.
6. **Never invent legal figures** (hour limits, salary thresholds, fees, deadlines) in
   code, prompts, fixtures or UI copy. They come from retrieved sources, the SQL rules
   table (every row sourced + `verified_at`), or deterministic tools quoting official
   APIs. Test fixtures use obviously fake values or captured-verbatim API responses.
7. **Data licences:** service-public and Légifrance data are Licence Ouverte 2.0. Credit
   "Service-Public.gouv.fr / DILA" or "Légifrance / DILA" with source URL, file name and
   update date. Respect PISTE API terms and quotas.
8. **Secrets only in `.env`** (git-ignored). Never in code, tests, fixtures, logs, commits
   or chat. `.env.example` lists every variable with no real values and is kept current.
9. **Prefer official documentation; flag anything unverified** in code comments and replies.
10. **Security:** the agent and all tools are strictly read-only; validate every input;
    prompt-injection guardrails + CI suite (`guardrails/injection.py`, `evals` attack items).

## Sources
| # | Source | Access | Notes |
|---|--------|--------|-------|
| 1 | Légifrance API via PISTE | OAuth2 client_credentials | CESEDA articles in force on a date, JORF decrees, circulars, case law (`consult/juri`). Sandbox for dev; PROD app for deployment. Bulk alternative: LEGI dumps (echanges.dila.gouv.fr/OPENDATA/). |
| 2 | Service-public.fr fact sheets | XML on data.gouv.fr, daily, Licence Ouverte 2.0 | Use the current feed schema. The pre-vectorised data.gouv version is ONLY an eval baseline to beat. |
| 3 | Ministry page on the Franco-Algerian agreement | immigration.interieur.gouv.fr | Official guidance on Algerian-specific rules. |
| 4 | Treaty texts | JORF decrees (original + amendments) | Official = original + amendments as published; GISTI consolidation = secondary, labelled. |
| 5 | Prefecture document lists | per prefecture | `prefecture` is chunk metadata. |
| 5b | Case law (Conseil d'État, Cour de cassation) | Légifrance API `consult/juri` | Only decisions that settle how indexed texts apply; listed in the manifest. |
| 6 | DINUM open APIs (zero-auth) | API Géo, Annuaire, Recherche d'Entreprises, URSSAF Publicodes | Power the deterministic tools; all payloads quarantined and sanitised (`tools/runtime.clean_text`, `safe_url`). |
| 7 | Forums / Facebook groups | — | NOT indexed. Eval questions only. |

## Stack
- Backend: Python 3.12, FastAPI, Pydantic v2, managed by **uv**. HTTP client: httpx2.
- DB: Postgres + pgvector (EU region); `tsvector` (french config) for lexical retrieval.
- LLM + embeddings: answer `deepseek-flash` via the **direct DeepSeek API (CN)** when
  `DEEPSEEK_API_KEY` is set (default), else **Mistral** `zai-glm-5-3` (EU); models are
  selectable and listed with EU/CN region badges via `GET /models` (D-041). Silent intent
  extractor `mistral-small-2506`, embeddings `mistral-embed` (Mistral EU API).
- Orchestration: LangGraph `StateGraph` with typed state; project logic in our own
  unit-tested modules (fusion, precedence, citations, guardrails).
- Frontend: **Next.js 16** (App Router) + TypeScript + Tailwind; i18n FR/EN; local-only
  session history (localStorage).
- Docker / compose locally and for the backend image. No Kubernetes.
- Observability: Langfuse tracing (`metadata` mode in prod — no user text, rule 5);
  public `/usage` + `/metrics` page.
- Tests: pytest; evals via CLI (`python -m evals.agent`), attack/injection items in the
  golden set.

## Commands
```bash
# Backend (from repo root)
uv run --project backend pytest -q                      # tests
uv run --project backend python -m ingestion ...        # ingestion CLI
uv run --project backend python -m evals.agent --set golden [--judge]

# Frontend (from frontend/)
npm run typecheck    # next typegen && tsc --noEmit
npm run build        # production build
npm run dev          # dev server

# Local stack
docker compose up -d --build
```

## Architecture
- **Ingestion:** per-source loaders → chunking → metadata on every chunk → embedding +
  `tsv`; idempotent re-ingest with `content_hash` diff/changelog.
- **Retrieval:** hybrid (Postgres FTS + pgvector) fused with RRF, metadata filters
  (nationality_scope, source_type, domain, in-force date, prefecture), then
  data-driven precedence ordering.
- **Rules table:** sourced figures/deadlines/fees/documents (`rag.rules`, read-only).
- **Deterministic tools** (D-029, all cached + circuit-broken, zero-auth): salary
  thresholds (URSSAF Publicodes, `compute_salary_thresholds`), regional shortage jobs
  (`lookup_job_tension`), employer SIREN/JEI/IDCC (`lookup_employer`), local prefecture
  (`lookup_local_office`, API Géo + Annuaire). No diploma tool.
- **LangGraph agent:** `route` → `extract` (silent `mistral-small-2506` intent extractor:
  nationality, location, salary, employer, job, permit type — explicit request fields
  always win) → `clarify` → `eligibility` → `retrieve` → `answer` → `check_citations` →
  `respond`, with `refuse` / `handoff` / `abstain` / `orient` branches. PII scrubbing
  and injection detection before any model call.
- **Prompts:** versioned files in `backend/rag/prompts/` — the consolidated
  `answer.md` (v10 content) and `extract.md` (v2) — never inline strings.
- **Guardrails on `/ask`:** daily question limit + monthly spend cap (`app.limits`),
  circuit breakers, PII redaction, HMAC visitor hashing.

## Conventions
- Small, typed functions; no hidden global state; config via env vars.
- Every pipeline stage is testable in isolation; external HTTP mocked
  (`httpx2.MockTransport`); no test needs real credentials.
- When changing retrieval, chunking or prompts: run evals and paste the metric diff in
  the PR/commit. Decisions go in `docs/decisions.md` (D-### ids).
- Work one roadmap phase at a time (see PLAN.md); don't start the next one unasked.
- Be direct: challenge weak ideas, no padding.

## Things only Walid does (ask, don't fake)
- PISTE / Légifrance apps (sandbox and PROD), Mistral and DeepSeek keys, any credential
- Running anything that needs his `.env` (live API calls)
- Writing and verifying golden answers in `evals/`
- Final wording of disclaimers and handoff texts
- Anything touching deployment credentials or DNS

## Subagent Delegation Policy
- Keep planning, architecture, and final review in the main session (Mistral Large 4).
- Delegate codebase exploration, file reads, and read-only audits to the `auditor` subagent
  (`~/.vibe/agents/auditor.toml`, DeepSeek V4.1 Flash).
- Delegate multi-file code edits and test runs to the `editor` subagent
  (`~/.vibe/agents/editor.toml`, GLM 5.3 Flash) once the plan is ready.
