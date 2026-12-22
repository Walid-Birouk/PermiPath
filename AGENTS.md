# AGENTS.md — PermiPath

## What this project is
A public, bilingual (FR/EN) RAG + agent web app that answers questions about French
immigration for foreign nationals and their families: residence permits and visas, work
authorisations, family reunification and vie privée et familiale (VPF), visitor and
entrepreneur/Passeport Talent permits, long-term residence and naturalisation (Code civil),
DZ/TN/MA bilateral regimes, and EU/EEA/Swiss free movement. Grounded ONLY in official
sources, cited at article level.

Real users, sustainable monetization, and published metrics (retrieval quality, citation
accuracy, "right source wins", latency, cost) are the goal. Code, docs, and commits are
in English; answers are FR and EN.

## Scope
IN scope (residence or work journeys in France):
1. Arriving — visas and VLS-TS validation on ANEF, first residence permit (incl. student)
2. Renewing — one-year vs multi-year card, any permit category
3. Working — work authorisation, hour limits (incl. student work limits), internships
4. Changing status — e.g. student → salarié, job-search / business-creation permit (RECE),
   Passeport Talent
5. Job offer — change of status to salarié or talent – salarié qualifié
6. Settling — long-term residence (multi-year, resident, 10-year certificates), as information only
7. Additional indexed topics unlocked via `ENABLED_TOPICS` (e.g. `other_permit`,
   `family_reunification`, `naturalisation`). A topic routed in scope with no indexed
   source ends in `abstain`, never a fabricated answer.

HANDOFF / RESTRICTED scope (asylum, appeals, refusals, OQTF, expired permits, detention,
urgent litigation):
- Never provide personalized defense strategy or tell a user what legal action to take.
- If official general procedure is indexed (e.g. types of appeals, statutory deadlines),
  explain the general rule briefly and always pair it with a clear handoff to an
  immigration lawyer or legal-aid association.
- Short-stay/Schengen visas and permit categories with no indexed source are refused or
  abstained.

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
2. **Every legal claim must be grounded.** Every legal rule, eligibility criterion, figure,
   deadline, and citation must be backed by a retrieved chunk, a sourced rules-table row,
   or a quarantined tool fact. Low confidence or missing sources → "I don't have an
   official source for this" + pointer to the right official page.
3. **Every answer shows sources** (article / sheet / treaty clause, with link), the
   in-force date used, and the date the source was last checked.
4. **Official sources only** in the index. Forums and Facebook groups are NEVER indexed:
   they only supply real questions for the eval set. Secondary sources (e.g. GISTI
   consolidation) are labelled `secondary` and never outrank an official one.
5. **Data retention & logging hygiene.**
   - **Accounts & billing:** Delegated to Supabase Auth (and Stripe for subscriptions).
     Standard account PII (email, auth state, `stripe_customer_id`) is permitted.
   - **Query & diagnostic logs:** `query_logs` may store user prompts, rewritten retrieval
     queries, retrieval diagnostics (scores, cited sources, outcome/eval flags), and
     thumbs-up/down feedback for product debugging on a **30-day rolling retention**,
     auto-purged after 30 days. Display a clear notice in the UI advising users not to
     enter full names or ID numbers.
   - **Permanent eval sets:** Only anonymized, generalized legal questions extracted from
     failures may be retained permanently in `evals/`.
   - **Anonymous rate limiting & analytics:** Never store raw IPs. Use daily-salted HMACs
     for anonymous counters and aggregate-only rows for `analytics_daily`.
6. **Never invent legal figures** (hour limits, salary thresholds, fees, deadlines) in
   code, prompts, fixtures, or UI copy. They come from retrieved sources, the SQL rules
   table (every row sourced + `verified_at`), or deterministic tools quoting official
   APIs. Test fixtures use obviously fake values or captured-verbatim API responses.
7. **Data licences:** service-public and Légifrance data are Licence Ouverte 2.0. Credit
   "Service-Public.gouv.fr / DILA" or "Légifrance / DILA" with source URL, file name, and
   update date. Respect PISTE API terms and quotas.
8. **Secrets only in `.env`** (git-ignored). Never in code, tests, fixtures, logs, commits,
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
- DB & Auth: Supabase Postgres + pgvector (EU region, `tsvector` french config);
  Supabase Auth (`@supabase/ssr` on frontend, JWKS JWT verification on FastAPI).
- Triage & routing: **Jev** (TypeSafe AI) for fast, parallel structured classification
  via typed primitives (`Choice`, `Noul`, `Score`)—replaces brittle regex fallbacks for
  semantic routing, urgent handoff detection, and gating whether LLM extraction is needed.
- LLM + embeddings: Configurable via env vars and exposed via `GET /models`; default answer
  generation uses Mistral (`mistral-5-flash`, EU, reasoning effort `low`); silent turn-delta
  extraction and mid-band entailment judging default to DeepSeek (`deepseek-flash`, thinking
  disabled); embeddings use Mistral (`mistral-embed`).
- Orchestration: LangGraph `StateGraph` with typed state; project logic in unit-tested
  modules (fusion, precedence, citations, guardrails).
- Frontend: **Next.js 16** (App Router) + TypeScript + Tailwind; i18n FR/EN.
- Docker / compose locally and for the backend image. No Kubernetes.
- Observability: Langfuse tracing; public `/usage` + `/metrics` page.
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