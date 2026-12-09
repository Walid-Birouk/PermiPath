# Usage analytics strategy

How PermiPath measures user numbers (visits) and prompts, to improve the product.

## Privacy invariants (binding)

These invariants implement AGENTS.md rule 5 and apply to every current and future metric.

- **Aggregate-only analytics.** `analytics_daily` stores counts, never per-visitor rows.
- **`query_logs` is the one exception, on a 30-day rolling retention (D-044).** It may store
  the question text, the rewritten retrieval query, the top retrieval score, the cited
  sources, the outcome (`ok`/`refused`/`rate_limited`/`error`), the tier (`anon`/`account`)
  and thumbs up/down feedback — for product debugging only. Rows are auto-purged
  (`created_at < now() - interval '30 days'`, `backend/app/retention.py`, at startup and every
  6 h); the table carries RLS with client-role grants revoked (D-022). The `/ask` UI tells
  users: "Queries are kept for 30 days to improve accuracy. Avoid entering full names or ID
  numbers."
- **Never persisted anywhere:** raw IP, raw email, or any identifier that can link a visitor
  across days. The anonymous identity stays the daily-salted HMAC of the IP
  (`backend/app/limits.py`) and is used for enforcement only; account counter keys are
  day-salted HMACs of the Supabase `sub`, never linkable across days or to an IP. `query_logs`
  stores no IP and no account id.
- **`analytics_daily`** stores counts only: `day`, `visitors`, `questions`, `refused`.
- **`usage_counters`** is self-purging (rows of past days are deleted on every write) and is
  used for enforcement, not analytics. It is **not** exposed via `GET /usage`; the
  per-visitor quota comes from the `quota` field of the `POST /ask` 200 body and the
  `X-Quota-*` headers on refusals.
- **`GET /usage`** exposes aggregates only.
- **Langfuse** runs in `metadata` mode in production (D-021): no user text is exported.

## What is collected, where

| Source | Fields | What it answers |
|---|---|---|
| `analytics_daily` (`GET /usage`: `today`, `last_30_days`) | `day`, `visitors`, `questions`, `refused` | How many distinct visitors and questions per day; how many were refused. |
| `query_logs` aggregates (via `GET /usage`) | timestamp, journey stage, retrieved chunk IDs, latency, token counts, eval flags (`response kind`, `abstain_reason`) | Requests per day, journey-stage distribution, response kind and abstain reasons, latency, token counts, cost. |
| `query_logs` rows (debugging, 30-day retention, not exposed via any endpoint) | tier, question text, rewritten query, top score, cited sources, outcome, feedback | Product debugging: which answers were refused/rate-limited/errored, retrieval quality per question, thumbs up/down. Purged after 30 days (`app/retention.py`); UI notice under the composer. |
| `POST /ask` quota (`quota` body field, `X-Quota-*` headers on 429/503) | today's per-visitor question count | Remaining questions for the current visitor (enforcement only, not analytics). `usage_counters` itself is not exposed via `GET /usage`. |

## Metric definitions

- **Daily visitors** — distinct visitors with at least one admitted question that UTC day.
- **Questions per day** — admitted questions that UTC day.
- **Questions per visitor** — mean admitted questions per visitor that day
  (`questions / visitors` from `analytics_daily`). No endpoint serves a
  questions-per-visitor distribution: per-visitor counts exist only transiently in
  `usage_counters` (self-purging; no history is kept).
- **Refusal rate** — `refused / questions` from `analytics_daily`.
- **Abstain rate by journey stage** — share of `abstain` responses per `journey_stage`,
  from `query_logs` `eval_flags`.
- **Average latency** — mean `latency_ms` of admitted requests.
- **Cost per query** — month-to-date token cost divided by admitted questions (D-020 pricing).
- **Cap used (`cap_used_pct`)** — month-to-date estimated spend as a percentage of
  `MONTHLY_SPEND_CAP_EUR`.

## How each metric is used to improve

- **Activation** — visitors/day vs questions/visitor. If many visitors ask a single question
  and leave, improve the first answer and onboarding (starter examples, follow-up chips).
- **Conversion** — anonymous refusals are the conversion lever: when an anonymous visitor
  hits the 10/day limit, the account CTA (100/day) is what converts them. Watch the
  `refused` trend after any limit change.
- **Quality** — abstain and refusal rates by journey stage show which stages lack official
  sources; index the missing sources for those stages (D-029 manifest process).
- **Cost** — `cap_used_pct` and cost-per-query trends drive model mix (D-035, D-041) and
  pricing decisions before the spend cap degrades the service for everyone.
- **Latency** — `avg_latency` trends detect retrieval or provider regressions (D-037, D-038).

**Review cadence.** Weekly glance at `/metrics` (`last_30_days`), monthly review against the
spend cap. Any change to what we track gets a D-### entry in `docs/decisions.md`.

## Extension rules

- `analytics_daily` and `usage_counters` stay aggregate-only/enforcement-only: a new column is
  a new Alembic migration with RLS (D-022 migration test policy).
- `query_logs` is the single table allowed to hold user text, and only on the 30-day rolling
  retention (D-044): no new free-text column without a decision entry, and the retention purge
  must keep covering it.
- Never add per-visitor rows, raw IPs, raw emails, or persisted cross-day linkable identifiers.
- Any cross-day linkage proposal is a policy change: it requires a decision entry in
  `docs/decisions.md` and Walid's sign-off (AGENTS.md rule 5, "Things only Walid does").
