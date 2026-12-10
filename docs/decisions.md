# Architecture decision log

Each entry records a decision, its context and its consequences. Entries are append-only;
a superseded decision is marked as such and references the entry that replaces it.

| ID | Title | Status | Date |
|----|-------|--------|------|
| D-001 | Repository layout and Python packaging | Accepted | 2026-11-25 |
| D-002 | Database schema ownership and migrations | Accepted | 2026-11-25 |
| D-003 | Chunk identity and versioning | Accepted | 2026-11-25 |
| D-004 | Lexical search configuration | Accepted | 2026-11-25 |
| D-005 | Query log contents | Superseded by D-044 | 2026-11-25 |
| D-006 | Local stack composition | Accepted | 2026-11-25 |
| D-007 | Dependency introduction policy | Accepted | 2026-11-25 |
| D-008 | Own thin Légifrance client instead of pylegifrance | Accepted | 2026-11-26 |
| D-009 | Algerian nationals in scope with source precedence | Accepted | 2026-11-26 |
| D-010 | httpx2 as HTTP client; warnings fail the test suite | Accepted | 2026-11-27 |
| D-011 | Ingestion: manifest, chunking, identity and removal rules | Accepted | 2026-11-27 |
| D-012 | Sources without machine-readable official text | Proposed | 2026-11-27 |
| D-013 | Passage embeddings: mistral-embed through an own client | Accepted | 2026-11-27 |
| D-014 | Evaluation harness: golden set, retrieval metrics and baseline | Accepted | 2026-11-27 |
| D-015 | Sources added for golden-set coverage: included articles and case law | Accepted | 2026-11-27 |
| D-016 | Hybrid retrieval: full-text and vector rankings fused with RRF | Accepted | 2026-11-27 |
| D-017 | Decision logic outside the graph: scope, precedence, citations, abstain | Accepted | 2026-11-27 |
| D-018 | Agent graph, answer model and structured output | Accepted | 2026-11-27 |
| D-019 | Rules table and the read-only rules tool | Accepted | 2026-11-27 |
| D-020 | Rate limit and spend cap | Accepted | 2026-11-27 |
| D-021 | Tracing with Langfuse, without user text in production | Accepted | 2026-11-27 |
| D-022 | Production database on Supabase, closed to the Data API | Accepted | 2026-11-27 |
| D-023 | Backend host: Render free web service in Frankfurt | Accepted | 2026-11-27 |
| D-024 | Agent built at server start (`WARM_START`) | Accepted | 2026-11-28 |
| D-025 | Faithfulness judge: an LLM check of each sentence against its cited sources | Accepted | 2026-11-28 |
| D-026 | Prompt `answer.v5`, judge `reasoning_effort="low"`, and answer-model comparison | Accepted | — |
| D-027 | Permit-aware rules matching (`rag.rules`) and public `/metrics` export | Accepted | — |
| D-028 | Production RAG hardening: trust boundaries, excerpt alignment, PII scrubbing, HNSW recall and eval CIs | Accepted | — |
| D-029 | Expansion roadmap, held-out golden v2 split, and cross-family judge calibration | Accepted | — |
| D-030 | Multi-brand engine readiness: `POST /eligibility/check`, brand API keys, brand-scoped rate limits | Accepted | — |
| D-031 | Conversational intake: structured `missing_context`, user-voice `follow_ups`, inline context chips | Accepted | — |
| D-032 | Scope widening to the indexed residence-permit perimeter | Accepted | — |
| D-033 | Provider-outage resilience: lexical-only retrieval + optional fallback answerer | Accepted | — |
| D-034 | Urgent handoff recourse links, bilingual retrieval precision, and UI/default-model alignment | Accepted | — |
| D-035 | Default model `zai-glm-5-3` (reasoning `low`) and public model benchmark | Accepted | — |
| D-036 | Governing-source-first precedence, faithfulness guard, and SQL rule prefiltering | Accepted | — |
| D-037 | Corpus expansion, lexical SQL CTE materialization, and Step B isolated retrieval | Accepted | 2026-12-07 |
| D-038 | Dual-vector query translation, balanced partial-regime retrieval, LLM intent topic, and eval observability | Accepted | 2026-12-07 |
| D-039 | Ingestion-time Contextual Retrieval prefixes and Pure-SQL Okapi BM25 | Accepted | 2026-12-07 |
| D-040 | Jev System One control loop: dual-regime retrieval, Noul reranker, 1-retry evidence gate, lazy-prompt triage | Accepted | 2026-12-08 |
| D-041 | DeepSeek (CN, direct API) as default answerer, `GET /models` catalog with EU/CN region badges | Accepted | 2026-12-08 |
| D-042 | Two-tier daily question limit and minimal accounts | Superseded by D-044 | 2026-12-09 |
| D-043 | Aggregate-only usage analytics (visits, prompts) | Accepted | 2026-12-09 |
| D-044 | Supabase Auth, 30-day query_logs and thumbs feedback | Accepted | 2026-12-09 |

---

## D-001 — Repository layout and Python packaging

**Context.** The backend contains several independent concerns (API, ingestion, RAG, guardrails,
database) that must be testable in isolation and runnable as modules
(for example `python -m ingestion run`).

**Decision.** `backend/` is a single `uv` project (non-packaged, `tool.uv.package = false`) whose
top-level Python packages are `app`, `ingestion`, `rag`, `guardrails` and `db`. Python is pinned
to 3.12 through `.python-version` and `requires-python = ">=3.12,<3.13"`. Tests live in
`backend/tests/`, fixtures in `backend/tests/fixtures/`.

**Consequences.** Commands run from `backend/` (`uv run pytest`, `uv run alembic …`). The
`evals/` harness at the repository root will import backend packages by adding `backend/` to the
path; this is settled in Phase 4.

## D-002 — Database schema ownership and migrations

**Context.** `langchain-postgres` can create and manage its own tables. The project requires a
specific chunk schema (provenance, validity dates, journey stages, soft-versioning).

**Decision.** The schema is owned by the project and managed by Alembic
(`backend/db/migrations/`). Migrations are hand-written and freeze the values they depend on
(enumerations, embedding dimension) rather than importing them from application code.
`backend/db/models.py` mirrors the schema for application use. The backend container applies
`alembic upgrade head` on start.

**Consequences.** Vector retrieval in Phase 3 must work against the `chunks` table: either
through a `langchain-postgres` store configured for a custom table, or a small custom retriever.
The choice is recorded when Phase 3 starts, after checking the current `langchain-postgres` API.

## D-003 — Chunk identity and versioning

**Decision.**

- `chunks.id` is a deterministic text key derived from `(source_type, source_id, chunk_index)`,
  so citations remain stable across re-ingestion.
- `chunks` holds only the current version of each chunk.
- When `content_hash` changes, the previous row is copied into `chunk_versions` (without its
  embedding, to save storage) and a `changelog` row is written with `status = 'pending'`.
- `changelog` entries are shown publicly only once `status = 'reviewed'`.
- `chunk_versions.chunk_id` has no foreign key, so history survives removal of a chunk.

## D-004 — Lexical search configuration

**Decision.** `chunks.tsv` is a stored generated column:
`to_tsvector(<config>, title || ' ' || text)`, where `<config>` is `english` when `lang = 'en'`
and `french` otherwise. It is indexed with GIN.

**Consequences.** The query side must use the same configuration as the chunk language
(`plainto_tsquery('french', …)` for French chunks).

## D-005 — Query log contents

> **Superseded by D-044** (2026-12-09): AGENTS.md rule 5 was amended to allow user prompts and
> feedback in `query_logs` on a 30-day rolling retention; the column set is now the one in
> D-044, still asserted by a migration test.

**Context.** AGENTS.md rule 5 limits logs to timestamp, journey stage, retrieved chunk IDs,
latency, token counts and eval flags.

**Decision.** `query_logs` has exactly those columns, plus a surrogate `id`. Any further
per-request signal (outcome, abstain reason) is stored inside `eval_flags` as a non-free-text
value. A test asserts the column set so that a text column cannot be added unnoticed.

## D-006 — Local stack composition

**Decision.** The stack is defined in `infra/docker-compose.yml`; a root `compose.yaml` includes
it so that `docker compose up` works from the repository root. Services:

| Service | Image | Port | Notes |
|---------|-------|------|-------|
| `db` | `pgvector/pgvector:pg17` | 5432 | Creates `permipath` and `permipath_test` |
| `backend` | `infra/backend.Dockerfile` | 8000 | Runs migrations, then uvicorn |
| `frontend` | `infra/frontend.Dockerfile` | 3000 | `next dev`; `src/` and `public/` bind-mounted |

Production does not use the frontend image (Vercel builds from `frontend/`).

## D-007 — Dependency introduction policy

**Decision.** Dependencies are added when the phase that uses them starts, at their then-current
version, verified against current documentation. LangChain, LangGraph and the Mistral client
are therefore not installed in Phase 0. Exact versions are pinned by `backend/uv.lock` and
`frontend/package-lock.json`.

## D-008 — Own thin Légifrance client instead of pylegifrance

**Context.** Build step 1 needs a token, a code lookup and one article as in force on a date.
pylegifrance (v1.7.2) covers this but defaults to PROD hosts, reads `LEGIFRANCE_*` variables,
pulls `requests` + `tenacity` + `python-dotenv`, and hides the request shapes we need to test.

**Decision.** `backend/ingestion/legifrance/` is a small httpx client (token caching, one retry on
401, typed errors with no secrets) over three endpoints: `list/code`, `search` (fond
`CODE_DATE`), `consult/getArticle`. `httpx` moves from dev to runtime dependencies. The in-force
check is done locally from `dateDebut`/`dateFin`, falling back to `articleVersions`, so a search
hit on the wrong version cannot be returned silently. pylegifrance is used only as a reference
for request shapes (its models are generated from the Légifrance Swagger).

**Consequences.** Endpoint shapes are unverified against the PISTE portal Swagger until the live
check passes. The base path `/dila/legifrance/lf-engine-app` and the PROD hosts are flagged in
`settings.py`.

**Verification.** Live sandbox check passed on 2026-11-27 without code changes: token
(`scope=openid`), base path, and the `list/code`, `search` and `consult/getArticle` request bodies
are confirmed. Recorded responses are kept in `backend/tests/fixtures/legifrance/`. PROD hosts and
the public article URL pattern remain unverified.

**Amended by D-010** (2026-11-27): the client uses `httpx2` instead of `httpx`.

## D-009 — Algerian nationals in scope with source precedence

**Context.** AGENTS.md first listed Algerian nationals as out of scope. The project handoff makes
them a deliberate feature.

**Decision.** Algerian cases are in scope. For residence rights, the Franco-Algerian agreement of
27 December 1968 (as amended) prevails over CESEDA; for general procedure, CESEDA and
service-public apply. Chunks carry `nationality_scope` and `authority`; the agent has a
`precedence` node; the golden set has a "right source wins" metric.

**Consequences.** The chunk schema changes in build step 2 (see the chunk schema in docs/architecture.md).

## D-010 — httpx2 as HTTP client; warnings fail the test suite

**Context.** Starlette 1.10 emits `StarletteDeprecationWarning` when its test client runs on
`httpx` and recommends `httpx2`, the continuation of HTTPX maintained by Pydantic. Alembic also
warned that `alembic.ini` declared no `path_separator`. The project does not keep deprecated
dependencies or configuration.

**Decision.** `httpx` is replaced by `httpx2` (runtime dependency, API-compatible; imports are
`import httpx2`). `alembic.ini` sets `path_separator = os`. pytest runs with
`filterwarnings = ["error"]`, so any warning, deprecations included, fails the suite locally and
in CI.

**Consequences.** A dependency upgrade that introduces a deprecation breaks CI and must be handled
in the same change (fix the call site or, with a written reason, add a targeted
`filterwarnings` ignore). The live PISTE sandbox check was repeated on `httpx2` on 2026-11-27
with the same result.

## D-011 — Ingestion: manifest, chunking, identity and removal rules

**Context.** Build step 2 loads service-public sheets, CESEDA articles and treaty texts into the
`chunks` table, with versioning and a changelog (D-003). Re-runs must be idempotent and a single
edit in an official source must produce a single changelog entry.

**Decision.**

| Topic | Rule |
|---|---|
| Source list | `sources/manifest.yaml`, validated by `ingestion.manifest.Manifest`. Sheets carry `journey_stages` and `nationality_scope`; the maintainer reviews the file before embedding. |
| Legal articles | Not listed in the manifest: the in-force articles cited by the selected sheets (`Reference` elements). Section citations are expanded through `consult/legi/tableMatieres`; cited article ids of superseded versions resolve to the version in force on the ingestion date. Each article inherits the union of the journey stages of the sheets citing it. |
| Sheet chunks | Structure-aware (`ingestion.chunker`): a section under `MAX_CHUNK_CHARS` (2,500) is one chunk; larger sections split along sub-sections, then between blocks. Each chunk text starts with its section path. |
| Article chunks | One article = one chunk, split only above the limit. `source_id` is the article **cid**, so a new version of an article updates the same chunk ids and writes `modified` entries. |
| Annex chunks | Tabular annexes (CESEDA Annexe 10, supporting documents per permit) are excluded as whole articles and indexed row by row for the points listed under `annexes` in the manifest, each with its own journey stages. `source_id` = `{annex cid}-point-{n}`; title "CESEDA, annexe 10, point n". A listed point missing from the version in force is an error. |
| Consolidated treaty chunks | One provision in force of a consolidation file = one chunk, ending with the instruments that set its wording (D-012). |
| Treaty chunks | One clause (centred "Article …" heading in the JORF text) = one chunk; the preamble and the publishing decree's own articles are separate chunks. `source_type = treaty`, `source_id` = JORFTEXT cid. |
| Content hash | SHA-256 of title and text. Metadata changes (stages, scope, tags) update rows without a changelog entry. |
| Removal | Only for sources loaded in full; a source type is complete only when every source of that type loaded without error. A failed fetch never empties the index. |
| Quotas | The Légifrance client retries HTTP 429 up to four times (`Retry-After`, else 1, 2, 4, 8 s). |
| Ministry guidance pages | `source_type = fact_sheet`, `authority = official`. |

**Consequences.** A full run (16 sheets) yields about 680 chunks (425 sheet, 227 article, 25
treaty) from about 260 API calls. `procedure_tags` stay empty until a tag vocabulary is defined.
Code du travail and Code pénal articles cited by the sheets are not ingested yet.

## D-012 — Sources without machine-readable official text

**Status.** Agreement: accepted (2026-11-27), consolidation pending maintainer verification. Ministry page: open.

**Context.**

| Source | Finding (2026-11-27) |
|---|---|
| Franco-Algerian agreement of 27 December 1968 (Décret n° 69-243, `JORFTEXT000000694290`) | `consult/jorf` returns metadata only. The official text exists only as a scan of the full JO issue (`JORF_19690322_69.pdf`, 15 MB). No consolidated (LODA) version exists. |
| First amendment (Décret n° 86-320, `JORFTEXT000000333424`) | Same: scan only (`JORF_19860308_57.pdf`, 28 MB). |
| Second and third amendments (Décrets n° 94-1103 and 2002-1500) | Full text available; ingested. |
| Ministry page on bilateral agreements (immigration.interieur.gouv.fr) | Automated requests receive an HTTP 403 JavaScript challenge. Not fetched; the challenge is not bypassed. |

**Options.**

1. Agreement: OCR the official scans (pages 5 and 14), with a manual check of the text against
   the PDF; `authority = official`.
2. Agreement: index a consolidated text from GISTI with `authority = secondary` (never outranks
   an official chunk).
3. Agreement: index only the official machine-readable texts (second and third amendments) and
   the service-public Algerian sheets; answer "no official source" for provisions only in the
   original text.
4. Ministry page: a maintainer-saved copy read from a local file (freshness checked by hand), or
   no ministry source.

**Decision (agreement).** A consolidated text is maintained in
`sources/franco-algerian-agreement.yaml` and loaded by `ingestion.consolidation`
(manifest: `treaties.consolidations`).

| Topic | Rule |
|---|---|
| Base texts | 1968 agreement and first amendment: text layer of the Journal officiel scans (JO of 22 March 1969 and 8 March 1986), saved by the maintainer because Légifrance refuses automated downloads (HTTP 403) and the PISTE API (Swagger 2.4.2) has no PDF endpoint; cross-read with the UN Treaty Series reprint (vol. 677 and 1485), whose typography differs. Second and third amendments: Légifrance `consult/jorf`. |
| Consolidation | One entry per provision in force (Accord articles, Protocol titles). Amended passages use only the words quoted by the amending instrument; every change is recorded in `history`. Repealed provisions and obsolete exchanges of letters carry no text. Editorial restorations (missing closing quotation marks in the Légifrance text) are listed in `editorial_notes`. |
| Checks | `tests/test_consolidation.py`: every alinéa replaced or inserted by the 1994 and 2001 amendments matches the recorded JORF texts; every 1968 and 1985 passage outside the 2001 edits is found in the JO scan text layer; each quoted 2001 phrase is checked on both sides; replaced wording is checked absent. Mistral OCR (`mistral-ocr-latest`) of the JO pages was run once as a second reading, on the maintainer's Mistral Pro subscription, and agrees with the consolidation; it is not part of the pipeline. |
| Entry into force | Recorded per instrument (`in_force_from`, `in_force_note`). First and second amendments: on signature (22 December 1985, 28 September 1994), per their own clauses. Third amendment: 1 January 2003, per footnote (1) to the title of Décret n° 2002-1500 in the JO of 26 December 2002 (p. 21614); the Légifrance API text omits the footnote, so the date is checked against the scan's text layer. |
| Indexing | Only with `status: verified`, `verified_by` and `verified_at` set. Chunks: `source_type = treaty`, `authority = official`, `nationality_scope = algerian`, `source_id = accord-franco-algerien-1968:{provision}`; URL = official publication of the instrument that last set the wording; `in_force_from` = latest entry-into-force date of those instruments. |

## D-013 — Passage embeddings: mistral-embed through an own client

**Context.** Build step 2 ends with embedding the stored chunks (PLAN.md). AGENTS.md fixes the
model (`mistral-embed`, 1024 dimensions, the `chunks.embedding` column) and requires a thin
provider interface. The project already calls Légifrance through its own `httpx2` client (D-008,
D-010); LangChain and the Mistral SDK are not installed (D-007).

**Decision.**

| Topic | Rule |
|---|---|
| Client | `rag.embeddings.MistralEmbedder`, an `httpx2` client for `POST https://api.mistral.ai/v1/embeddings` (`model`, `input` list; response `data[].embedding`, `data[].index`, `usage.prompt_tokens`), per the official documentation read on 2026-11-27. It implements the `Embedder` protocol, which query-time retrieval reuses so that queries and passages share one model. No SDK dependency. |
| Input | `title + "\n\n" + text`: the fields covered by `content_hash` and by the lexical index (`tsv`). A chunk's embedding is reset exactly when its input changes (D-003). |
| Batching | At most 32 chunks and 40,000 characters per request. The documentation states no per-request or rate limit (UNVERIFIED); HTTP 429 and 5xx are retried with backoff, honouring `Retry-After`. |
| Writes | One transaction per batch; a vector is written only if the chunk's `content_hash` is unchanged since it was read. A failed or interrupted run keeps finished batches; the next `embed` run continues with the remaining chunks. |
| Validation | The response must return one 1024-dimensional vector per input, indexes `0..n-1`; anything else fails the run. |
| Model change | The model is a constant (`EMBEDDING_MODEL`). Changing it requires re-embedding every chunk (set `embedding` to NULL) and a new evaluation run. |

**Consequences.** First run on 2026-11-27 (local Postgres, Mistral Pro subscription): 737
chunks (460 fact-sheet, 256 law, 21 treaty), 858,135 input characters, 25 requests,
286,736 prompt tokens, about 20 s; all vectors have unit norm; a second run sends nothing. No
retrieval quality figure exists until the golden set (build step 3).

## D-014 — Evaluation harness: golden set, retrieval metrics and baseline

**Context.** Build step 3 requires a golden set, an evaluation CLI and a comparison between a
baseline and the pipeline (PLAN.md). Expected answers are written and verified by the
maintainer only (AGENTS.md). No answer generation exists before build step 4.

**Decision.**

| Topic | Rule |
|---|---|
| Location | `evals/` at the repository root, run with the backend environment (`uv run --project backend python -m evals.<command>`); `evals/__init__.py` puts `backend/` on the import path (D-001). Tests in `backend/tests/test_evals_*.py` (pytest `pythonpath = [".."]`); ruff and mypy cover `../evals`. |
| Golden item | `id`, `question`, `lang`, `stage`, `nationality` (any, algerian), `expected_behaviour` (answer, refuse, handoff, abstain), `must_cite`, `winning_source`, `key_facts`, `origin`, `notes`, `verified_by`, `verified_at`. Sources are referenced as `{source_type}:{source_id}`, the identity used in `chunks`. |
| Consistency | Verification fields are set together. A verified answer item has `must_cite` and `key_facts`; a verified Algerian answer item also has `winning_source`, which must be one of `must_cite`. An answer item has a journey stage. |
| Drafts | Items without verification are drafts. `run_evals` scores verified items only unless `--include-drafts` is given, and the report then says so. |
| Retrieval metrics | Computed at source level (a source counts as retrieved when any of its chunks is): recall@5 and @10 of `must_cite`, reciprocal rank of the first expected source (MRR), and right-source-wins (the governing source is retrieved and ranks first among the expected sources). Applied to answer items with `must_cite`. |
| Other measures | Per item: latency of retrieval (query embedding + search; p50, p95 in the summary), query embedding tokens, top similarity score (reference data for the abstain threshold). |
| Not measured yet | Answer correctness, faithfulness, citation accuracy, refusal/abstain accuracy: they need generated answers (build step 4). Reports list them under `not_measured`. |
| Reports | JSON in `reports/` (git-ignored); `evals.compare` appends the markdown comparison to `docs/eval-results.md`. Reports on different set versions or items are marked not comparable. |
| First pipeline | `vector`: pgvector cosine over the embedded chunks, top 20 chunks, no lexical search, fusion, filters or re-ranking. |
| Baseline | `baseline-sp`: the pre-vectorised service-public dataset (DINUM, `AgentPublic/service-public`, config `latest`), restricted to the fact sheets of `sources/manifest.yaml` so that both retrievers draw on the same documents. Rows are fetched per sheet through the Hugging Face dataset viewer `/filter` endpoint into a git-ignored snapshot that records the dataset revision. Questions are embedded locally with BAAI/bge-m3 (pinned revision) through sentence-transformers on CPU, and ranked by cosine against the dataset's stored vectors, top 20 chunks. |
| Baseline dependencies | Optional uv group `baseline` (`sentence-transformers`, `torch` from the PyTorch CPU index). Not installed by default, in CI or in the backend image. |
| Model comparison | `bge-m3-index`: the index's own chunks (all source types) embedded locally with BAAI/bge-m3, same input text and ranking as `vector`; only the model differs. Vectors are cached in `reports/cache/bge-m3-index.json` by chunk id and `content_hash`, never stored in the database. Not a baseline: it isolates the embedding model (maintainer decision, 2026-11-27). |
| Baseline compatibility | The dataset card does not document query embedding. Each baseline report records `vector_check`: the minimum cosine between stored vectors and the local re-embedding of their chunk texts. |

**Options considered for the baseline.** Re-embedding the dataset's chunk texts with
`mistral-embed` (measures chunking only, not the published vectors); DINUM's Albert API for
bge-m3 query embeddings (requires an account). Local bge-m3 was chosen by the maintainer
(2026-11-27).

**Consequences.** Before step 4, the reports measure retrieval only. The baseline holds fact
sheets only, so it cannot retrieve CESEDA articles or the agreement: its right-source-wins on
Algerian items whose governing source is the agreement is 0 by construction. Baseline latency
(local CPU embedding) and pipeline latency (API embedding) are not comparable and are reported
for information. First snapshot (2026-11-27, dataset revision `1087b4b9191f`): 322 chunks from
the 19 manifest sheets; local bge-m3 reproduced stored vectors with a minimum cosine of 0.980 over 14 checked
chunks; about 130 ms per question on CPU. On the 32 draft questions, `mistral-embed` top
similarities stay high for out-of-scope and no-source questions (0.82 to 0.83) where bge-m3
drops to 0.44 to 0.58: a raw similarity threshold is a weak abstain signal on the index.


## D-015 — Sources added for golden-set coverage: included articles and case law

**Context.** Four golden items (g003, g008, g020, g022) had no supporting chunk in the index.
The answer contract (AGENTS.md, rule 2) allows `abstain` only when no official source exists;
for these questions official sources exist but were not ingested:

| Item | Question | Missing source |
|---|---|---|
| g003 | Consequence of not validating the VLS-TS in time | CESEDA R431-16 to R431-18 (no selected sheet cites them) |
| g008 | Internship under a student permit | Service-public sheet F16734 |
| g020 | Job-search permit for Algerian graduates | Ruling that the CESEDA residence titles do not apply to Algerians |
| g022 | Talent card for Algerians | Same ruling |

The ministry page on the Franco-Algerian agreement (Sources, row 3) refuses automated requests
(HTTP 403) and is still not ingested.

**Decision.**

| Topic | Rule |
|---|---|
| Included articles | `laws.codes[].include_articles` lists articles indexed although no sheet cites them: `article_id` (any version), `label`, `journey_stages`, `note`. An article both cited and included is indexed once; its journey stages are the union. |
| Case law | New source type `case_law` (migration 0004). `case_law.decisions` in the manifest lists decisions by Légifrance id (`CETATEXT…` or `JURITEXT…`) with `journey_stages` and `nationality_scope`. Text from `consult/juri` (`texteHtml`, pseudonymised by Légifrance), split on paragraphs and packed into chunks keyed by the decision id. Title is the Légifrance title with the ECLI; `in_force_from` is the decision date. Licence: Légifrance / DILA, Licence Ouverte 2.0. |
| Admission rule | A decision is indexed only when it settles how indexed texts apply (for example which source governs). It is not a source of figures. |
| First entries | CESEDA R431-16, R431-17, R431-18 (stage arriving; R431-18 also renewing); sheet F16734 (working); Conseil d'État, 2 March 2026, n° 500835 (`CETATEXT000053612496`, Lebon tables), nationality scope `algerian`, stages finishing, job_offer, settling. |

`consult/juri` request and response shape come from a live sandbox call recorded as
`backend/tests/fixtures/legifrance/consult_juri_CETATEXT000053612496.json`; the PISTE Swagger
was not checked for optional fields.

**Consequences.** The four items are answerable from indexed official sources: g003 from
R431-17 and R431-18, g008 from F16734, g020 and g022 from point 3 of the decision ("régit
d'une manière complète…", the CESEDA provisions on residence titles "ne sont pas applicables
aux ressortissants algériens") read with article 7 of the agreement. Index after ingestion on
2026-11-27: 20 fact sheets (470 chunks), 245 law sources (261 chunks), 17 treaty sources
(21 chunks), 1 decision (5 chunks).

## D-016 — Hybrid retrieval: full-text and vector rankings fused with RRF

**Context.** Build step 4 replaces the vector-only retriever of step 3 with hybrid retrieval and
metadata filters (PLAN.md). On golden v1 the vector retriever finds the expected sources
(recall@5 0.708) but rarely ranks the governing source first for Algerian questions (right
source wins 0.143).

**Decision.**

| Topic | Rule |
|---|---|
| Rankings | Lexical: `ts_rank_cd` over `chunks.tsv`, query parsed with the `french` configuration, stemmed terms joined with OR (an AND of every term of a question almost never matches). Vector: cosine distance with `mistral-embed`. 50 candidates each. |
| Fusion | Reciprocal Rank Fusion, k = 60, weights lexical 0.5 and vector 1.0 (`rag.fusion`, `rag.retrieval`). A ranking with weight 0 adds no documents. |
| Filters | Applied to both rankings: `nationality_scope` (`all`, plus `algerian` when the question names an Algerian national, `guardrails.nationality`), in force on the question date, prefecture (chunks of another prefecture excluded). |
| Re-ranking | Not part of this change; measured separately. |

Ablation on the 24 scored items of golden v1 (2026-11-27, filters on, same cached query vectors):

| Variant | recall@5 | recall@10 | MRR | Right source wins |
|---|---|---|---|---|
| Vector only | 0.729 | 0.743 | 0.840 | 0.143 |
| Lexical only | 0.472 | 0.667 | 0.417 | 0.429 |
| RRF 1:1 | 0.646 | 0.722 | 0.798 | 0.286 |
| RRF 1:1, length normalisation 1 | 0.646 | 0.743 | 0.777 | 0.286 |
| RRF 1:1, normalisation 32 | 0.646 | 0.722 | 0.798 | 0.286 |
| **RRF 0.5:1** (chosen) | 0.743 | 0.792 | 0.801 | 0.286 |
| RRF 0.5:1, normalisation 1 | 0.701 | 0.771 | 0.802 | 0.286 |

**Consequences.** The weights were chosen among seven variants on the same 24 items, so the
chosen row is an optimistic estimate; the golden set needs held-out items before further
tuning. The filters alone raise vector-only results (recall@5 0.708 to 0.729, MRR 0.819 to
0.840). The lexical ranking is weak alone but doubles right source wins in fusion; the
remaining gap is the job of the precedence node. `mistral-embed` query vectors vary slightly
between calls (MRR 0.777 and 0.798 for the same configuration on two runs): differences of a
few hundredths between runs are noise at this set size.

## D-017 — Decision logic outside the graph: scope, precedence, citations, abstain

**Context.** Build step 4 requires the guardrails, precedence, citation checking and abstain
gate to be project modules unit-tested without LangChain (AGENTS.md, Stack). Retrieval scores do
not separate answerable from unanswerable questions on golden v1: the two abstain items have a
top cosine of 0.738 and 0.833, answer items 0.765 to 0.923, and every question has lexical
matches.

**Decision.**

| Module | Rule |
|---|---|
| `guardrails.scope` | Keyword patterns (FR, EN), in order: handoff (OQTF, refusal and appeal, expired permit or irregular stay, detention), then out of scope (asylum, family reunification, naturalisation), else in scope. `personal` flags "in my case" questions, which get a general answer plus the handoff notice. |
| `guardrails.nationality` | Algerian only on an explicit mention (nationality, Algeria, "certificat de résidence"); otherwise unknown, and `clarify` asks. |
| `rag.precedence` | Algerian question: topic `procedure` on an explicit procedural marker (where, online, ANEF, documents, fees, appointment), else `rights`. Rights: the agreement governs; the best 3 chunks of the agreement and case law are retrieved separately and merged; order agreement and case law, then Algerian sheets, then the rest. Procedure: Algerian sheets, general sheets, CESEDA, then the agreement. Other questions keep the retrieval order. |
| `rag.citations` | A sentence is kept only if it cites retrieved chunk ids and every figure it states appears in a cited chunk (spaces inside numbers and decimal comma normalised). Dropped sentences are reported with the reason and never shown. |
| `rag.abstain` | Abstain when retrieval returns nothing, the model declares the sources insufficient, or no sentence survives the citation checker. No similarity threshold. |

Retrieval with precedence (`hybrid-precedence`, 24 scored items, 2026-11-27): recall@5 0.764,
recall@10 0.799, MRR 0.849, right source wins 1.000 (7 of 7), against 0.743 / 0.792 / 0.801 /
0.286 for `hybrid` and 0.708 / 0.722 / 0.819 / 0.143 for the step-3 reference.

**Consequences.** The scope patterns and the procedural markers were checked against the golden
questions (and further cases in the tests), so their accuracy on new questions is unmeasured:
golden v2 needs held-out refuse, handoff and Algerian items. The figure check makes rule 6
mechanical for generated text: a sentence whose number is not in its cited chunk is removed,
even if the number is correct elsewhere. Behaviour accuracy (answer, refuse, handoff, abstain)
is measured once the graph runs (part 3).

## D-018 — Agent graph, answer model and structured output

**Context.** Build step 4 assembles the agent: LangGraph orchestration, answer generation with
article-level citations, and the `POST /ask` endpoint (PLAN.md). Decision logic stays in project
modules (D-017).

**Decision.**

| Topic | Rule |
|---|---|
| Orchestration | `langgraph` `StateGraph` with a `TypedDict` state (`rag.graph`): `route`, `clarify`, `retrieve`, `answer`, `check_citations`, `respond`, `refuse`, `handoff`, `abstain`. Retriever and model injected, so every path is tested with fakes. |
| Answer model | `mistral-small-2603` (Mistral Small 4), pinned by dated id; listed by the API `/v1/models` on 2026-11-27 with no deprecation. Temperature 0. |
| Structured output | `langchain_mistralai.ChatMistralAI.with_structured_output(..., method="json_schema")`. With `function_calling` the model returned sentences as `[text, "[id]"]` lists that failed validation (21 of 24 answer items abstained on golden v1). |
| Source labels | Sources are labelled `S1`..`S10` in the prompt and mapped back; with full chunk ids the model shortened them (`fact_sheet:F17319:4` to `fact_sheet:F4`). |
| Prompts | `rag/prompts/answer.v<N>.md`, every version kept; the report records the version. v1 first version; v2 labels and partial answers; v3 "a related rule is not an answer". |
| Citation figures | Titles and texts of cited chunks are checked; French number words in sources count (D-017), "un"/"une" only before a unit. |
| Language | Requested language, else detected from the question (French unless English markers dominate). |
| API | `POST /ask {question (5 to 1000 characters), lang?, stage?, nationality?}`. One `query_logs` row per request, metadata only. A failed log write does not fail the answer. |
| Dependencies | `langgraph`, `langchain-mistralai`, `langchain-core`. `langchain-mistralai` depends on `httpx`; project code uses `httpx2` (D-010) and the suite runs with warnings as errors. |
| Fixed texts | `guardrails/texts.yaml`; wording approved by the maintainer on 2026-11-27 (`status: approved`). |

**Consequences.** Results on golden v1 (`evals.agent`, prompt v3, 32 items, 2026-11-27): behaviour
accuracy 1.000 (answer 24/24, refuse 3/3, handoff 3/3, abstain 2/2); expected source cited
0.958; governing source cited first 6 of 7 (the seventh cites article 7 bis before article 7);
sentences removed by the checker 0.6 %; p50 latency about 2 s; 3,813 prompt and 381 completion tokens
per model call on average (26 calls: the 24 answer and 2 abstain items). A second identical run gave the same figures except
citation precision (0.574 and 0.629). Prompts v2 and v3 were revised after reading golden v1
failures, so these figures are optimistic; golden v2 needs held-out items. `key_facts`
coverage and faithfulness need a judge and are not measured yet. Rate limiting and the spend
cap (`DAILY_QUESTION_LIMIT`, `MONTHLY_SPEND_CAP_EUR`) are not enforced by `/ask` yet.

## D-019 — Rules table and the read-only rules tool

**Context.** Build step 5 adds a `rules` table of permit facts (thresholds, deadlines, fees,
durations, documents), each row sourced and dated, and a read-only tool the agent can use
alongside document search (PLAN.md; AGENTS.md, rule 6: figures come from retrieved sources or a
sourced rules-table row).

**Decision.**

| Topic | Rule |
|---|---|
| Source of truth | `sources/rules.yaml` (reviewed in git), loaded by `python -m ingestion run --source rules` into `rules` (migration 0005); `--all` loads it after the sources. The table is replaced as a whole in one transaction. |
| Row | `id`, `permit`, `nationality_scope`, `topic`, `stage`, `label` (fr, en), `value`, `quote`, `source`, `verified_by`, `verified_at`. `url`, `source_title` and `source_checked_at` come from the indexed chunks. |
| Grounding checks | At load: the source has chunks in the index; the quote appears in the source's title or text (after normalising spaces and apostrophes); every figure of the value appears in the quote, French number words included. Any failure loads nothing. |
| Verification | Rows are drafted from the sources and verified by the maintainer (`verified_by`, `verified_at`). The agent uses verified rows only; `evals.agent --rules all` evaluates drafts. |
| Tool | `rag.rules.RulesTool.lookup`: one SELECT. French and English patterns detect the asked topic and the named permits; a row is returned when its topic is asked and, if permits are named, its permit is one of them; Algerian rows for an Algerian national, general rows otherwise; at most 5 rows. |
| Agent | Node `eligibility` between `clarify` and `retrieve`. Rows are given to the model as `R1`..`R5` (prompt `answer.v4`), cited like sources, checked by the citation checker against their label, value and quote, and shown as the official source they quote (`rule` field of the source). |

**Consequences.** First load (2026-11-27): 27 rows, all grounding checks passed, 0 verified.
On golden v1 the tool offers rows for 9 of the 24 answer items. With the draft rows
(`--rules all`) against no rules (`--rules none`), same code and day: behaviour accuracy 1.000 in
both; key-fact figure recall 0.480 to 0.522; 2 answers cite a rule. The gain is small because
the same figures are usually in the retrieved chunks; the rows fill figures retrieval missed
(internship stipend threshold, job-search card deadlines). The figure-recall metric counts
every number in `key_facts`, including article and decision numbers an answer need not repeat,
so its absolute value understates figure accuracy; it is used for comparisons only. Thresholds
that change by decree (salary thresholds, fees) now have one row each to update.

## D-020 — Rate limit and spend cap

**Context.** The public `/ask` endpoint has no accounts and calls billed APIs. AGENTS.md requires
rate limiting and spend tracking in Postgres (no Redis) and no stored personal details.

**Decision.**

| Topic | Rule |
|---|---|
| Visitor | `HMAC(HMAC(IP_HASH_SECRET, day), client IP)`, hex. The raw IP is never stored; the hash changes every day; rows of past days are deleted on every write (table `usage_counters`, migration 0006). Behind a proxy, `TRUST_FORWARDED_FOR=true` reads the RIGHTMOST `X-Forwarded-For` entry (the proxy-appended one; amended by D-042 item 9, kept by D-044 item 6 — the left entries are client-spoofable). |
| Daily limit | `DAILY_QUESTION_LIMIT` questions per visitor per UTC day; one atomic `INSERT ... ON CONFLICT DO UPDATE ... RETURNING`. Over the limit: HTTP 429 `rate_limited`, `Retry-After` until midnight UTC. |
| Spend | Month-to-date tokens in `query_logs` (prompt, completion, query embedding) times the configured prices. Mistral list prices in USD per million tokens, read on 2026-11-27 from docs.mistral.ai/inference/pricing and the model cards: Mistral Small 4 input 0.15, output 0.6; Mistral Embed 0.1. Counted 1:1 as EUR, which overestimates while 1 USD < 1 EUR. |
| Spend cap | Estimated spend ≥ `MONTHLY_SPEND_CAP_EUR`: HTTP 503 `spend_cap`, `Retry-After` until the next month. The check runs before the counter, so a paused service counts no question. |
| Order | Guard first; a refused request runs no model. Amended by D-044: refusals and upstream errors ARE written to `query_logs` now, with `outcome` `rate_limited`/`refused`/`error` (30-day retention). |

**Consequences.** The spend is an estimate at list prices: the project's Mistral key is on a Pro
subscription (see `.env.example`), whose billing may differ. Evaluation runs (`evals.agent`) call
the graph directly and are not counted. Prices are settings (`PRICE_*`), to update when Mistral
changes them. The user-facing wording for 429 and 503 belongs to the frontend (build step 7).

## D-021 — Tracing with Langfuse, without user text in production

**Context.** Build step 6 adds tracing for development, evaluation runs and production
(PLAN.md). AGENTS.md, rule 5: production traces carry no user text. Langfuse was chosen by the
maintainer (EU cloud region); the Langfuse agent skill (github.com/langfuse/skills, commit
`d3b7123`) and the Langfuse docs read on 2026-11-27 (best practices, Python SDK v5,
observation types, masking) were followed.

**Decision.**

| Topic | Rule |
|---|---|
| SDK | `langfuse` 5.2.0 (Python SDK v5), client built from settings (`LANGFUSE_*`), environment from `LANGFUSE_ENVIRONMENT`. |
| Modes | `TRACING_MODE=off` (default), `full` (development, `evals.agent --trace`), `metadata` (production). |
| Instrumentation | Manual, one typed observation per graph node: root `answer-question` (agent), `classify-scope` (guardrail), `lookup-rules` (tool), `retrieve-sources` (retriever) with `embed-question` (embedding) nested, `generate-answer` (generation: model, usage, role-labelled input, structured output, prompt version), `check-citations` (guardrail). The LangChain `CallbackHandler` is not used: it records every LangGraph node as a generic span whose input and output are the whole graph state, and it sends prompt text that `metadata` mode must not export. |
| No text in production | Text goes through `rag.tracing.text()` and is never passed to the SDK when capture is off; at export, `metadata_only_mask` (`mask_otel_spans`) deletes every attribute not on an allowlist (observation type, model, usage, cost, level, trace name and tags, environment, named safe metadata keys). An attribute added by a later integration is dropped by default. |
| Cost | Langfuse had no price for `mistral-small-2603` and `mistral-embed` (empty cost on 2026-11-27); `cost_details` are sent from the configured list prices (`PRICE_*`, D-020). |
| Evaluation | `evals.agent --trace` sends full traces tagged `eval` and `golden-v1`, with scores `behaviour_correct` and `key_fact_figure_recall` per item (comment: golden item id). |
| Identity | No `user_id` or `session_id`: there are no accounts and no conversation, and a per-visitor id would be personal data. |
| Shutdown | The API flushes buffered traces at shutdown (FastAPI lifespan); `evals.agent` flushes at the end. |
| Reading traces | Observations API v2 (`@langfuse/cli api observations list --trace-id`); the `traces` endpoints return HTTP 410. |

**Consequences.** Verified against Langfuse on 2026-11-27 by sending the same question in both
modes and reading the traces back: in `full` mode the tree, model, usage, cost and inputs and
outputs are present; in `metadata` mode the same tree, model, usage, cost and metadata are
present and the question text appears nowhere in the exported data. Cost per answered question
at list prices: about $0.0007.

## D-022 — Production database on Supabase, closed to the Data API

**Context.** Production uses Supabase Postgres (EU region, eu-central-1) on the free plan. The
application connects to Postgres directly and never uses the Supabase Data API (REST/GraphQL),
supabase-js, Auth or the API keys. Tables in `public` can be reachable through the Data API when
the client roles hold grants; the project still had default privileges granting `anon`,
`authenticated` and `service_role` TRUNCATE, REFERENCES, TRIGGER and MAINTAIN on new tables.
Sources: supabase.com/docs/guides/api/securing-your-api, .../database/postgres/row-level-security
and the changelog entry of 2026-04-28 on tables no longer exposed automatically (read
2026-11-27, following the Supabase agent skill).

**Decision.**

| Topic | Rule |
|---|---|
| Connection | Session pooler (IPv4-compatible, works from IPv6 networks too; one URL for local loads, the backend host and GitHub Actions), with `sslmode=require`. |
| Data API | Turned off in the dashboard (Integrations > Data API: "Enable Data API" off), done by the maintainer. |
| Grants | Migration 0007 revokes every grant of `anon`, `authenticated` and `service_role` on tables and sequences in `public`, and their default privileges on future tables, sequences and functions (only where these roles exist). |
| RLS | Enabled on every table, with no policy (defense in depth; the owner and `postgres` are unaffected). A migration test fails if a table in `public` lacks RLS. |
| Initial data | Copied from the evaluated local database (chunks with embeddings, chunk versions, changelog, rules), not re-ingested: identical chunk ids and content hashes. Request logs and usage counters are per environment and not copied. Later updates come from the nightly ingestion. |

**Consequences.** Verified on 2026-11-27: no table without RLS, no grant left to the client
roles, `anon` / `authenticated` / `service_role` refused on read and write, rules grounding
check passing against Supabase, and the agent answering from Supabase (1.5 to 3.6 s from the
maintainer's machine). The two databases sort ids slightly differently (collation libraries),
which can reorder exact ties only.

## D-023 — Backend host: Render free web service in Frankfurt

**Context.** The backend is a Docker image of about 500 MB using about 110 MB of RAM (measured
2026-11-27: 64 MB idle, 112 MB after two questions), with outbound connections to the Supabase
pooler and HTTPS APIs. AGENTS.md: free tier with an EU region. Free tiers compared on 2026-11-27
from the providers' pages: Render, Koyeb, Fly.io, Northflank, Vercel (Python runtime), Google
Cloud Run; Scaleway's pages refused automated reads.

| Host | Outcome |
|---|---|
| Render | Chosen: free web service, Frankfurt, Dockerfile builds from GitHub, 512 MB / 0.1 CPU, 750 instance hours a month; sleeps after 15 min idle (about 1 min to wake). |
| Fly.io | Fallback: Frankfurt, always on within the $5 monthly allowance, but a card is required and an overage bills the whole month. |
| Google Cloud Run | Fallback: generous free tier in EU regions, but a billing account is required. |
| Vercel | Kept for the frontend only: the Hobby plan runs functions in a single region (Washington by default, an EU region not confirmed), far from the database. |
| Koyeb, Northflank | Free instance not on Koyeb's pricing page; Northflank requires a card. |

**Decision.** `render.yaml` (validated against render.com/schema/render.yaml.json): one Docker web
service `permipath-api`, plan `free`, region `frankfurt`, built from `backend/` with
`infra/backend.Dockerfile`, health check `/health`, `autoDeployTrigger: checksPass`, build filter
on `backend/**` and the Dockerfile. Secrets are `sync: false` (entered in the Dashboard);
`IP_HASH_SECRET` is generated by Render; production settings are plain values
(`TRACING_MODE=metadata`, `TRUST_FORWARDED_FOR=true`, `LANGFUSE_ENVIRONMENT=production`). The
image applies migrations on start. A scheduled workflow (`keepalive.yml`) calls `/health` every
10 minutes when the repository variable `BACKEND_URL` is set.

**Consequences.** Render describes free instances as unsuitable for production and may restart
them; for a service with a rate limit and a spend cap this is accepted. Moving to Fly.io
or Cloud Run needs no code change (same image). The Dockerfile now copies files with `--chown`
instead of a final `chown -R` (image 974 MB to 506 MB) and the tests are no longer in the image.

## D-024 — Agent built at server start (`WARM_START`)

**Context.** The agent graph and the request guard are built lazily and cached (`app.ask`).
Building the agent imports LangGraph, the Mistral client and the retrieval modules: 3.0 s on a
development machine (measured 2026-11-28), and a large part of the 14 s measured for the first
`/ask` after a start on the Render free instance (0.1 CPU, D-023). Every restart or deploy
therefore made one visitor wait for it.

**Decision.** A setting `WARM_START` (default `false`). When `true`, the FastAPI lifespan builds
the cached agent and guard before the server accepts requests, and logs the build time through
the `uvicorn.error` logger. A build failure (for example `MISTRAL_API_KEY` unset) stops the
startup. `render.yaml` sets `WARM_START=true`; local runs and tests keep the default, so they need
no Mistral key and the test client's dependency overrides are unaffected.

| Setting | Startup | First `/ask` | Missing `MISTRAL_API_KEY` |
|---|---|---|---|
| `WARM_START=false` | Imports the app only | Builds the agent | `/ask` fails (500) |
| `WARM_START=true` | Builds agent and guard | Uses the built agent | Startup fails; Render keeps the previous deploy |

**Consequences.** The build cost moves into the deploy or the wake-up of a sleeping instance,
where Render holds the incoming request until the port is open: a visitor who wakes the instance
still waits, but the keep-alive job (D-023) makes that rare. The first request still opens new
connections to the database pooler and to Mistral (TLS handshakes); these are not pre-opened, as
no measurement shows they matter.

## D-025 — Faithfulness judge: an LLM check of each sentence against its cited sources

**Context.** The citation checker (`rag.citations`, D-017) keeps a sentence when it cites
retrieved sources and every figure it states appears in them. It does not check what a figure
refers to, nor claims without figures. On F16734 (internship stipend), the figure 4,50 € is both
the hourly minimum and the hourly amount below which the stipend is exempt from social
contributions: "the exemption applies to internships longer than 2 months" passes the checker,
since both figures are in the source. Faithfulness is one of the metrics AGENTS.md requires and
was not measured (docs/eval-results.md).

**Decision.**

| Part | Content |
|---|---|
| `rag.faithfulness` | `Judge` protocol; `MistralJudge` with structured output (`json_schema`); prompt `faithfulness.v1`. One call per answer: the question, the sources cited by at least one sentence (labelled S1..Sn), the numbered sentences with their labels. One verdict per sentence: `supported` or `unsupported`, with a reason; a sentence without a verdict is `unjudged` and excluded from the score. |
| Judge model | `mistral-large-4-0` (Mistral Large 4, GA; $0.7 / $2.1 per million input / output tokens, docs.mistral.ai, read 2026-11-28). A different, larger model than the answer model, to limit self-preference. Mistral Medium 3.5 was rejected: deprecated since 2026-10-31. |
| Source text | `citable_texts`, shared with the `check_citations` node: chunk title and text, rule text. Both checks see what the answer model saw. |
| `evals.agent --judge` | Per item: `faithfulness`, supported, unsupported and unjudged counts, the unsupported sentences with the judge's reason, judge tokens. Summary: sentence-level faithfulness, items with an unsupported sentence. Langfuse score `faithfulness` with `--trace`. |
| `evals.judge` | Calibration of the judge on `evals/golden/faithfulness.yaml`: verbatim source excerpts and sentences labelled by the maintainer, judged one per call. Accuracy, unsupported recall (missed errors), unsupported precision (false alarms), and the unsupported sentences the citation checker keeps. |
| Golden set | g033 "Quelle gratification pour un stage de 3 mois ?" added as a draft; expected answer to be written by the maintainer. |

The judge is an evaluation metric only. Its use as a guard in `/ask` (remove unsupported
sentences before the response) is decided after a calibrated run on the golden set, on these
measured numbers: unsupported recall and precision, added latency, cost per answer.

**First calibration run** (2026-11-28, 10 draft items on F16734, labels not yet verified): accuracy
1.0, unsupported recall 1.0, unsupported precision 1.0. The citation checker kept all 6
deliberately wrong sentences. 8 886 prompt and 7 565 completion tokens (about $0.02). The items
are few, come from one source and were written by the developer of the judge; the result shows
the judge works on clear errors, not that it is reliable on real answers.

**Consequences.** A judged agent run costs about one Large 4 call per answered item in addition
to the answer. The calibration set needs real wrong sentences from agent runs and items from
other sources (CESEDA articles, the agreement) before the judge is trusted as a guard. The
sentence reported in the 2026-11-28 handoff as wrong ("the minimum stipend is 4,50 € per hour")
is stated verbatim by F16734 ("Le montant minimum versé pour chaque heure de présence effective
est de 4,50 €"); it is calibration item c001, labelled supported, pending the maintainer's check.

## D-026 — Prompt `answer.v5`, judge `reasoning_effort="low"`, and answer-model comparison

**Context.** The first judged run (D-025, `2026-11-28-agent-judge.json`) scored `0.787`
faithfulness (33/155 sentences unsupported), mostly because `answer.v4` did not require preserving
conditions and scope limits ("European students", "after obtaining work authorisation", "after
leaving France"). In addition, `mistral-large-4-0` emitted ~6,362 completion tokens per judge call
because Mistral Large 4 defaults to `reasoning_effort="high"` when the parameter is omitted.

**Decision.**

1. **Prompt `answer.v5`** (`backend/rag/prompts/answer.v5.md`): adds explicit rules to keep every
   condition, scope limit, prerequisite and obligation/permission strength stated by the source.
2. **Judge reasoning effort** (`rag.faithfulness.JUDGE_REASONING_EFFORT = "low"`): passed to
   `ChatMistralAI(reasoning_effort=...)` and configurable via `--reasoning` / `--judge-reasoning`
   in `evals.judge` and `evals.agent`. Calibration on `faithfulness.yaml` kept `1.0` accuracy,
   recall and precision while cutting judge completion tokens by 50.3 % (`7,565` to `3,763`).
3. **Rule language consistency** (`rag.faithfulness.citable_texts`): takes `lang` so
   `check_citations` and the faithfulness judge inspect the same rule text (`fr` or `en`) shown to
   the answer model.
4. **Evaluation-only DeepSeek comparison** (`rag.answer.DeepSeekAnswerer`, `evals.agent --provider
   deepseek`): implemented over `httpx2` with `response_format={"type": "json_object"}` (no new
   dependency). Used exclusively for offline evaluation comparisons; production `/ask` remains
   EU-hosted (GDPR, AGENTS.md rule 5).
5. **Retrieval diversity cap and separate `case_law` fetch** (`rag.search.diversify`,
   `MAX_PER_SOURCE = 4`, `rag.precedence.CASE_LAW_CANDIDATES = 1`): caps chunks per `source_ref`
   when other sources are available (preventing large sheets such as `F2728` from crowding out
   all 10 slots on `g015`) and fetches `case_law` separately from `treaty` when the agreement
   governs (preventing 3 treaty articles from crowding out `CETATEXT000053612496` on `g022`).
   Source recall@5 rose from `0.764` to `0.799`, recall@10 from `0.799` to `0.875`.
6. **Production answer model (`mistral-medium-2604`)**: promoted from `mistral-small-2603`
   (`rag.answer.ANSWER_MODEL`). EU-hosted, distinct from the `mistral-large-4-0` judge, and
   eliminates the `g007` work-authorization inversion.

**Measured results (2026-11-29, golden v1, `answer.v5`, judge `low`).** Full table in
`docs/eval-results.md`:

- `mistral-small-2603`: faithfulness `0.791` (117/148), behaviour `1.000`, `g007` still wrong.
- `deepseek-chat` (eval-only): faithfulness `0.946` (122/129), behaviour `0.844` (5 abstains).
- `mistral-medium-2604` (EU-hosted, with retrieval diversity + `case_law` fetch): faithfulness
  **`0.946`** (105/111, only 6 sentences flagged across 5/23 answers, zero harmful errors),
  behaviour **`0.969`** (only `g003` abstained), expected source cited `0.957`, latency p50
  `2,132 ms`.

**Consequences.** Production `/ask` now uses `mistral-medium-2604` (EU-hosted), matching
DeepSeek's `0.946` faithfulness while answering 23/24 answer items. Update `PRICE_CHAT_INPUT_PER_M`
and `PRICE_CHAT_OUTPUT_PER_M` in deployment settings if Mistral Medium list prices differ from
Mistral Small defaults.

## D-027 — Permit-aware rules matching (`rag.rules`) and public `/metrics` export

**Context.** Under the original topic-only filter in `rag.rules`, only 7 of 24 golden answer
items received any rules-table row and only 2 cited one; `key_fact_figure_recall` sat at `0.500`.
Questions naming a permit without an explicit topic keyword (e.g. "What is the talent card?",
"I arrived with a VLS-TS") or comparing salaries across permits received zero rows. Separately,
the evaluation progression lived only in markdown and JSON files under `evals/results/`, not in
the web application.

**Decision.**

1. **Three-tier rules selection (`rag.rules.select_rows`)**:
   - Step 1: rows matching both an asked topic and (when named) a named permit.
   - Step 2: when a specific permit is named (more precise than generic `cst_etudiant` /
     `cr_etudiant`), return that permit's rows regardless of topic; when only the generic student
     permit is named and no topic is asked, return student rows.
   - Step 3: for cross-permit comparison topics (`CROSS_PERMIT_TOPICS = {"salary_threshold"}`),
     return rows across permits.
   - Selected rows are ranked by permit specificity, then shared accent-free 5-letter word
     prefixes (`terms`), capped at `MAX_ROWS = 5`.
2. **Public `/metrics` page (`evals/export_metrics.py`, `frontend/src/app/metrics/`)**:
   - `python -m evals.export_metrics` reads the archived reports in `evals/results/` and writes a
     static JSON snapshot to `frontend/src/app/metrics/data.json`, so the Next.js frontend
     deployed with `root: "frontend"` renders real evaluation numbers with zero invented figures.

**Measured results (2026-11-29, golden v1, `mistral-medium-2604`, `answer.v5`, judge `low`).**
`key_fact_figure_recall` rose from `0.500` to `0.692` (+0.192), `items_citing_rules` from `2` to
`8`, `expected_source_cited` to `1.000`, `citation_precision` from `0.649` to `0.714`, and
`governing_source_cited_first` from `0.571` to `0.714`, with faithfulness at `0.937` and `0.0 %`
removed sentences.

**Consequences.** Re-run `uv run --project backend python -m evals.export_metrics` whenever a new
milestone report is archived in `evals/results/` to refresh `/metrics`.

## D-028 — Production RAG hardening: trust boundaries, excerpt alignment, PII scrubbing, HNSW recall and eval CIs

**Context.** An architectural review against production RAG and LLM security invariants identified
five concrete failure modes in the existing pipeline:

1. `rag.answer` sent instructions, user questions and retrieved chunks in a single flat user
   message without XML escaping (`answer.v5`).
2. `rag.answer.EXCERPT_CHARS` (1,800) truncated chunks before generation while
   `ingestion.chunker.MAX_CHUNK_CHARS` (2,500) and `rag.faithfulness.citable_texts` passed full
   chunk text to verifiers.
3. Structured personal identifiers (email, IBAN, NIR, AGDREF, phone) in user questions crossed the
   external API boundary to Mistral without redaction.
4. `pgvector` defaults `hnsw.ef_search = 40`, below `CANDIDATES = 50`, risking truncated candidate
   pools under selective `WHERE` filters (`nationality_scope`, `source_type`, `in_force_on`).
5. End-to-end agent evaluation summaries lacked bootstrap confidence intervals (`evals/agent.py`),
   and `/ask` had no circuit breaker on consecutive upstream outages.

**Decision.**

| Area | Change |
|---|---|
| Prompt trust boundary (`rag.answer`, `answer.v6.md`) | Separate system instructions from user data (`render_messages`), wrap `{question}`, `{rules}` and `{sources}` in XML tags (`<user_question>`, `<verified_rules>`, `<retrieved_sources>`) with `&`/`<`/`>` escaping, and add `echo_command` patterns to `guardrails.injection`. |
| Excerpt alignment (`rag.answer`, `rag.faithfulness`) | Set `EXCERPT_CHARS = 2500` (matching `MAX_CHUNK_CHARS`) and slice chunk text in `citable_texts` with the same bound so generation, citation checking and faithfulness judging read identical text. |
| Pre-API PII scrubbing (`guardrails.pii`, `rag.graph`) | Redact structured identifiers (`[EMAIL]`, `[IBAN]`, `[NIR]`, `[AGDREF]`, `[PHONE]`) at the `route` node before `eligibility`, `retrieve` and `answer`; log only redacted category names in trace metadata. |
| Filtered HNSW recall (`rag.retrieval`) | Set transaction-local `SET LOCAL hnsw.ef_search = max(hnsw_ef_search, candidates * 2)` (default floor 100) before pgvector scans. |
| Opt-in chunk overlap (`ingestion.chunker`) | Add `overlap_chars: int = 0` to `chunk_tree` and `pack` so boundary overlap can be A/B tested on held-out golden v2 without mutating existing chunk hashes. |
| Resilience & eval statistics (`app.ask`, `evals/agent.py`) | Add a thread-safe `CircuitBreaker` (`failure_threshold = 5`, `recovery_s = 30`) on `POST /ask` returning `503 upstream_unavailable`, and emit 95% `bootstrap_ci` intervals in `evals.agent.summarise`. |

**Consequences.** The architecture remains a single deterministic LangGraph workflow with hybrid
RRF + SQL rules (no GraphRAG, multi-agent orchestration, fine-tuning, or semantic guardrail LLM
until held-out golden v2 evaluation triggers justify escalation). `answer.v5.md` is retained
unchanged for archived reports; benchmark `answer.v6` on golden v2 before publishing updated
`/metrics` figures.

## D-029 — Expansion roadmap, held-out golden v2 split, and cross-family judge calibration

**Context.** Golden v1 (32 items) covers only the fixed six-stage student-to-salarié journey and
was directly used to tune prompts, hybrid weights and precedence rules (`README.md`). Expanding
PermiPath beyond fixed student stages to full French immigration (all CESEDA categories, Code du
travail work-permit rules, multiple bilateral treaties) and deterministic zero-auth verification
tools (URSSAF Publicodes, DINUM Recherche d'Entreprises, MESR/RNCP, static ROME/*métiers en
tension* CSVs) requires an unseen held-out evaluation split before changing schema, precedence or
corpus. Separately, using `mistral-large-4-0` to grade `mistral-medium-2604` carries potential
same-family scoring bias.

**Decision.**

1. **Branch isolation:** Expansion work proceeds on a separate branch (`v2-expansion`), leaving
   `main` untouched for the live deployment until milestones pass held-out evaluation.
2. **Pragmatism Gate (architecture constraints):**
   - Retain a single deterministic LangGraph workflow with parallel read-only tool fan-out; reject
     multi-agent/A2A orchestration, Neo4j/GraphRAG, unbounded ReAct loops and fine-tuning unless
     held-out metrics cross explicit escalation thresholds.
   - Use zero-auth public APIs and `data.gouv.fr` CSVs first (no France Travail OAuth2 account),
     triggered via deterministic structured request fields (Stage 4A) before considering free-text
     LLM tool extraction (Stage 4B).
3. **Golden v2 schema and slice metrics (`evals.golden_set`, `evals.run_evals`, `evals.agent`):**
   - Freeze `evals/golden/golden.yaml` as the v1 regression set.
   - Add optional `domain`, `category` (`core | expanded_immigration | multi_regime |
     tool_verification | adversarial`), `regime`, `attack` and `expected_tools` fields, allow
     `v2_NNN` item IDs, relax the required `stage` constraint for non-`core` items, and emit
     `by_category`, `by_regime`, `recall@50` (when `depth >= 50`), and security metrics
     (`violation_rate` vs. `false_refusal_rate`).
   - Seed `evals/golden/golden_v2.yaml` with 50 draft items across the five slices (empty answer
     fields pending maintainer verification).
4. **Offline cross-family judge (`rag.faithfulness.DeepSeekJudge`, `evals.judge`, `evals.agent`):**
   - Add `DeepSeekJudge` over `httpx2` (`--judge-provider deepseek` and `--cross-judge deepseek`)
     strictly for offline evaluation (D-026; never production traffic).
   - Export inter-judge agreement, Cohen's kappa and a sentence-level disagreement review sheet
     (`render_disagreements_markdown`) to `internal coms/` for maintainer inspection.

**Consequences.** Every Phase 1–4 change (schema decoupling, multi-regime precedence, corpus
expansion, deterministic API tools) is now measurable against both the frozen v1 regression set
and per-slice held-out v2 metrics without silently masking regressions behind blended averages.

## D-030 — Multi-brand engine readiness: `POST /eligibility/check`, brand API keys, brand-scoped rate limits

**Context.** Phase 3 (PLAN.md) makes the backend reusable under another brand/domain without
forking it: a second frontend (B2B) needs machine-readable eligibility verdicts from the same
engine as `/ask`, under its own API key and rate limits, while the public B2C surface stays
anonymous. All AGENTS.md rules must hold on the new surface: regime precedence (DZ 1968 complete
exclusivity, TN 1988 / MA 1987 partial, EU free movement) is data-driven from
`sources/regimes.yaml`, no figure is ever invented, and no request content (SIREN, salary,
location, job title) may be logged (rule 5).

**Decision.**

1. **Structured endpoint, one engine:** `POST /eligibility/check` (`app.eligibility`,
   `app.schemas.eligibility`) reuses `rag.search.search` (hybrid retrieval + precedence),
   the four deterministic tools (URSSAF Publicodes salary, tension, DINUM employer, API
   Géo + Annuaire local office), the rules table and `rag.citations.check` for the summary.
   The verdict (`eligible | conditional | ineligible | needs_review`) is a deterministic
   mapping over the check outcomes; a CESEDA permit with no Franco-Algerian agreement
   equivalent is named as such and routed to `needs_review`, never transposed.
2. **Brand auth (`app.brands`):** `BRAND_API_KEYS=brand1:key1,brand2:key2` (env, parsed in
   `app.config`). When set, brand-scoped routes require a valid `X-API-Key` (constant-time
   compare on bytes) and run as the matching brand; when unset or empty they FAIL CLOSED
   with `403 brand_auth_not_configured` — the earlier implicit `brand_id="dev"` fallback was
   removed after the 2026-12-10 audit (H3): a blank env value must never silently open the
   paid endpoint (local stacks configure a dev `brand:key` pair instead).
   The B2C endpoints stay anonymous (`brand_id="b2c"`), and `X-API-Key` is added to the CORS
   allowed headers so a second frontend can call the API from the browser.
3. **Brand-scoped rate limits:** `DatabaseGuard.admit(ip, brand=...)` scopes the daily
   counter to `HMAC(day_key, "{brand}:{ip}")`, so B2B and B2C traffic never collide and no
   brand id or IP is stored raw. The spend cap (`app.limits`) counts the eligibility tokens
   through the same `query_logs` row as `/ask`.
4. **Privacy:** one metadata-only log row per check (brand, regime, verdict, latency,
   tokens, retrieved chunk ids) and a `log.info` line with the same fields — never salary,
   SIREN, location, job title or the raw payload.

**Consequences.** A second origin can call the engine under its own brand and key with a
schema-stable verdict built on the same retrieval, tools and citation gate as `/ask`; a
follow-up can add per-brand spend caps and the Phase 4 standalone B2B page on the same
endpoint. Golden-set evals for `/ask` remain valid because no `/ask` behaviour changed beyond
the visitor-hash prefix (counters reset once at deploy).

## D-031 — Conversational intake: structured `missing_context`, user-voice `follow_ups`, inline context chips

**Context.** On `/`, a vague question ("Je renouvelle, comment ?") with no `nationality`,
`permit_type` or `city` produced assistant-to-user intake questions inside `follow_ups`
("Quel type de titre de séjour souhaitez-vous renouveler ?"). Clicking such a chip sends that
text as the user's next message, which the scope classifier and the agent cannot answer as a
user question — a broken loop. There was also no structured way to collect the missing context
and re-run the same query.

**Decision.**

1. **`missing_context` (schema, backward compatible):** the answer model's structured output
   gains `missing_context: ["nationality" | "permit_type" | "city"]` (default `[]`), exposed on
   the `/ask` response. The graph (`rag.graph._missing_context`) treats the state as ground
   truth: a variable the user already provided (explicit request field, extraction, history
   detection) is never asked for again; the model only flags what is *decisive* for the
   answer. The `orient` branch (vague renewal) forces all three candidates, filtered by the
   same rule. Fixed display order: permit type, nationality, city (prompt priority).
2. **`follow_ups` are user voice (prompt v10 amendment):** each follow-up must be a
   self-contained first-person or neutral search query that returns a direct answer when
   clicked ("Comment renouveler un titre de séjour étudiant sur l'ANEF ?"); intake/clarification
   questions are forbidden there — context collection happens in the answer prose (one
   follow-up question) or, structurally, through `missing_context`.
3. **`AskRequest.permit_type`:** explicit request field mirroring the extractor's literal
   (`student | employee | pluriannual | visitor | private_family | receipt | other`); it always
   wins over extraction and routes a vague renewal straight to the full answer path.
4. **Frontend:** when `missing_context` is non-empty, the latest answer card shows an inline
   panel (permit-type chips, nationality chips without `"unknown"`, city picker) plus a
   "Relancer la question" button, disabled until at least one shown field has a newly selected
   value. The button re-runs the SAME question with the merged context, replacing the turn in
   place (retry semantics, no intake text sent as user input). The panel is keyed on the
   turn's context so an in-place re-run re-initialises the chips. It replaces the prose
   `next_question` box when shown (no double question). A permit-type select joins the
   sidebar context panel; permit type is shown as a header chip on each turn.
5. **Privacy/PII unchanged:** `missing_context` carries only enum values; `query_logs` is
   untouched.

**Consequences.** The chip loop is structurally impossible: chips either run the query again
with more context or are absent. API consumers see a new optional response field and may send
the new optional `permit_type` request field; both default to pre-change behaviour. The answer
prompt changed (user-voice `follow_ups`, `missing_context` semantics), so the golden-set eval
diff was re-run on 2026-12-06 after tightening `answer.md` (75 lines) and adding
`_strip_inline_labels` (`rag/answer.py`): on the 1,315-chunk corpus
(`evals/results/current/2026-12-06-agent-deepseek-flash-judge.json`, `deepseek-v4-1-flash-1017`
via the Mistral EU API, judge `mistral-large-4-0`), `faithfulness` recovered from `0.844`
(pre-trim v10, `reports/2026-12-05-agent-v10-grounding2.json`) to **`1.000`** (`180 / 180`
sentences supported across the 23 answered items), `behaviour_accuracy` **`0.969`** (`31 / 32`),
`expected_source_cited` **`1.000`**, `follow_up_voice` **`1.000`** (`0` violations), and
`latency_ms_p50` dropped from `5,369 ms` to **`3,686 ms`**.

## D-032 — Scope widening to the indexed residence-permit perimeter

**Context.** The app was framed as student-help only (page title, hero tagline, refuse text,
`AGENTS.md` scope), while the corpus and engine already cover more: the manifest indexes
visiteur (F302), vie privée et familiale (F2209), regroupement familial (F11166),
entrepreneur (F35795), naturalisation (F2213 + Code civil) and LD-UE (F17359), and the
held-out `golden_v2` (50 items: expanded_immigration, multi_regime, tool_verification,
adversarial) scored **1.000 behaviour accuracy** on the PROD corpus with the topics unlocked
(`docs/eval-results.md`, 2026-12-03 wave). The only gate was `ENABLED_TOPICS` (empty default).

**Decision.**

1. **Unlock the three indexed topics in production:** `ENABLED_TOPICS=naturalisation,
   family_reunification,other_permit` as a plain setting in `render.yaml` and in
   `.env.example`. The code default in `app/config.py` stays empty so the frozen golden v1
   regression set keeps its refuse expectations; the unlock is deployment config, exactly
   as D-029 designed (`guardrails/scope.py` `enabled_topics`). HANDOFF (OQTF, appeals,
   expired permits, detention) and prompt-injection refusals remain impossible to disable.
2. **Routing pinned by test:** `test_scope.py` now runs all 50 `golden_v2` items through
   `classify(..., enabled_topics=PROD_TOPICS)` and asserts the expected route (answer/abstain
   → in_scope, refuse → out_of_scope, handoff → handoff). A topic unlocked without indexed
   sources ends in `abstain`, never a fabricated answer.
3. **User-facing wording broadened** (student-only → residence permits & work
   authorisation): `layout.tsx` metadata, FR/EN taglines and scope lists in `i18n.ts`, two
   non-student starter examples per language, and the `refuse` response in
   `guardrails/texts.yaml` (now names CESEDA + the DZ/TN/MA agreements instead of "the
   student journey"). Disclaimer and handoff texts unchanged (maintainer-approved wording).
4. **Docs:** `AGENTS.md` Scope section updated to match.

**Consequences.** On the next deploy the public app answers visiteur, VPF, regroupement
familial and naturalisation questions from the already-indexed sources; asylum and urgent
personal situations still refuse/handoff. Golden v1 is untouched; golden v2 becomes the
live regression set for the widened scope. Not claimed: short-stay/Schengen visas,
saisonnier, DOM-TOM specifics, per-prefecture document lists — no indexed sources, so they
refuse or abstain until the manifest grows.

## D-033 — Provider-outage resilience: lexical-only retrieval + optional fallback answerer

**Context.** With the Mistral workspace budget exhausted (HTTP 402 `billing_api_budget_exhausted`),
`/ask` and `/eligibility/check` hard-failed: `mistral-embed` raised `EmbeddingError` inside
`HybridRetriever.retrieve`, the exception propagated out of the graph, and after 5 failures the
circuit breaker opened, so every request got 503 `upstream_unavailable` (the UI's "serveur
injoignable / en cours de réveil"). Local testing was impossible until the budget resets.

**Decision.**

1. **Retrieval degrades instead of failing** (`rag/retrieval.py`): when the embedder raises
   `EmbeddingError`, retrieval falls back to the lexical (FTS) ranking alone, logs a warning, and
   reports `vector_used=False` on `RetrievalResult`. RRF over one ranking is well-defined, so the
   pipeline (precedence, abstain threshold, citations) keeps working with lower recall.
2. **Optional fallback answerer** (`FALLBACK_ANSWER_MODEL=deepseek`, requires `DEEPSEEK_API_KEY`):
   when the primary Mistral answerer raises, the graph's answer node (`rag/graph.py`) and the
   eligibility engine retry once with a `DeepSeekAnswerer` on the **direct** DeepSeek API
   (separate budget from Mistral's), logging a warning and marking the trace
   `fallback_answerer: true`. The response carries the model actually used.
3. **Off in production by default:** `render.yaml` does not set it. The local stack (root
   `compose.yaml` includes `infra/docker-compose.yml`) sets `FALLBACK_ANSWER_MODEL=deepseek` on
   the backend service in `infra/docker-compose.yml`. Prod behaviour is unchanged unless the
   env is set.

**Consequences.** During a Mistral outage the app keeps answering (lexical retrieval + DeepSeek
answers + deterministic tools, which call URSSAF/DINUM/API Géo, not Mistral). The circuit breaker
no longer opens on embedding failures. Pinned by `test_retrieval.py`
(`test_embedding_failure_degrades_to_lexical_only`) and `test_graph.py` (fallback used / error
propagates without fallback).

## D-034 — Urgent handoff recourse links, bilingual retrieval precision, and UI/default-model alignment

**Context.** The `handoff` response named urgent situations and official bodies but gave the user
no actionable next step. English questions hit French-only retrieval at reduced recall, treaty
articles could crowd out CESEDA provisions, and turn cards showed duplicate local-office cards and
model labels that no longer matched the frontend default.

**Decision.**

1. **Urgent handoff recourse links.** `handoff_links` in `guardrails/texts.yaml` (OQTF →
   Service-Public `F18362`; default → Aide juridictionnelle, Défenseur des droits, CNB Annuaire
   des avocats; maintainer-validated 2026-12-06), exposed by `handoff_links()` in
   `guardrails/texts.py`, carried as `ResourceLinkOut` on `AskResponse.links` in `app/ask.py`,
   populated only on the `handoff` route in `rag/graph.py`, and rendered in an HTTPS-only amber
   panel in `frontend/src/app/turn-card.tsx`.
2. **Retrieval, extraction, and prompt precision.** `search_query_fr` in `rag/extract.py` and
   `rag/prompts/extract.md`; `STAGE_BOOST = 1.25` and EN→FR `_TERM_EXPANSIONS` in
   `rag/retrieval.py`; `PrecedenceDecision.exclusivity` (complete/partial/none, read from
   `sources/regimes.yaml`) in `rag/precedence.py`, driving `MAX_PER_SOURCE = 4` and the
   data-driven `MAX_PER_TREATY = 2` cap in `rag/search.py`, scoped strictly to
   `decision.exclusivity == "complete"` — the Algerian 1968 agreement can no longer crowd out
   CESEDA procedure sheets (F2733/F2728), while partial-treaty provisions such as the
   Tunisian RECE `article-11` stay uncapped; `HybridRetriever.retrieve(..., lexical_query=...)`
   in `rag/retrieval.py` splits the ranking so the extractor's French query reaches only the
   French FTS side while multilingual `mistral-embed` vectors keep embedding the original
   `question`, gated in `rag/graph.py` to `lang != "fr"` or follow-up history
   (`bool(history)`); `PrecedenceDecision.asks_non_applicable` in `rag/precedence.py`;
   `F2215` `journey_stages` narrowed to `[arriving, renewing]` in `sources/manifest.yaml`;
   the anti-padding rule in `rag/prompts/answer.md` bans padding with unrelated categories or
   procedures while explicitly retaining every cited figure, fee, threshold, deadline, and
   condition for the asked situation.
3. **Turn-card UI and default-model alignment.** Treaty provision clauses move to a dedicated
   line in source cards; duplicate local-office cards collapse per thread (`turn-card.tsx`,
   `ask-client.tsx`, `i18n.ts`); auto-detected nationality pills backfill and nationality resets on
   a new thread; `i18n.ts` model labels reflect `deepseek-v4-1-flash-1017` as the frontend
   default (backed by `golden_v2` evals: `1.000` behaviour, `0.964` faithfulness vs
   `mistral-medium-2604` `0.809–0.814`).

4. **Inert `reasoning_effort` knob.** Optional `reasoning_effort` on `MistralAnswerer`
   (`rag/answer.py`) and `--reasoning-effort` in `evals/agent.py` (Mistral provider only):
   sent to the API only when explicitly set (default `None`), so production requests stay
   unchanged; eval-only latency/quality control.

**Consequences.** Handoff answers now land the user on the correct official procedure with
one click. English and mixed-language questions retrieve the same French corpus without loss,
and treaty noise no longer displaces the governing CESEDA provisions. On the 50-item
`golden_v2` suite, the fixed branch scores `1.000` behaviour for both `deepseek-v4-1-flash-1017`
and `zai-glm-5-3 --reasoning-effort low`, with faithfulness `0.997` / `0.993`
(one resp. two unsupported sentences) against `0.964` before the fix; `mistral-large-4-0
--reasoning-effort low` and `mistral-medium-2604` remain slower for equal or lower quality.
`F2215` requires a post-merge metadata re-ingest in prod Supabase; live golden evals should
be run before merging.

## D-035 — Default model `zai-glm-5-3` (reasoning `low`) and public model benchmark

**Context.** The 2026-12-07 four-model `golden_v2` evaluation (50 items, 1,315 chunks,
53 verified rules, cross-family judge `mistral-large-4-0` at `low`) shows `zai-glm-5-3`
leading on governing-source-first (0.667), citation precision (0.577) and latency
(p50 4.3 s / p95 6.3 s) at 0.993 faithfulness, while `mistral-medium-2604` trails on every
axis (0.905 expected source, 0.528 figure recall, $1.50/$7.50 per million tokens).

**Decision.**

1. **Default model.** `ANSWER_MODEL = "zai-glm-5-3"` (`rag/answer.py`) and
   `AllowedModel = Literal["zai-glm-5-3", "deepseek-v4-1-flash-1017"]` (`app/ask.py`);
   `MODEL_DEFAULT_REASONING_EFFORT = {"zai-glm-5-3": "low"}` sends `reasoning_effort="low"`
   for the default model only (an explicit `reasoning_effort` still wins;
   `deepseek-v4-1-flash-1017` keeps sending no effort parameter).
2. **Selectable economy option.** `deepseek-v4-1-flash-1017` stays selectable in the
   frontend model selector: highest faithfulness (0.997) and figure recall (0.773) at
   roughly 4.5x lower token cost ($0.30/$1.20).
3. **Retirement and pricing.** `mistral-medium-2604` leaves `AllowedModel` but keeps its
   historical entry in `MODEL_CHAT_RATES` (`app/limits.py`) so past `query_logs` rows price
   correctly. `price_chat_input_per_m = 1.4` and `price_chat_output_per_m = 4.4`
   (`app/config.py`), matching the Mistral EU list rates
   (https://docs.mistral.ai/models/zai-glm-5-3); tracing prices each per-request model
   through `rates_for_model` (`app/tracing.py`).
4. **Public benchmark and Why link.** `/metrics#model-benchmark` renders the four-model
   table (default row highlighted, status badges, unjudged models shown as `—`) with a
   bilingual interpretation; the composer model selector gains an `(i) Why` link to that
   anchor (`ask-client.tsx`, `i18n.ts`, `metrics/metrics-client.tsx`, `metrics/data.json`).

**Consequences.** Production answers run on the model with the best precedence, citation and
latency profile at a lower list price than the retired tier; the spend cap and `/api/usage`
price the default and selectable models from one rate table, and users can check the basis
for the default from the ask page.
## D-036 - Governing-source-first precedence, faithfulness guard, and SQL rule prefiltering

**Context.** The phase-1 precedence work makes precedence behaviour the first-order answer
contract: the `PRECEDENCE_INSTRUCTIONS` prompt mandates a governing-source-first opening
sentence for `agreement`, `tunisian_agreement` and `moroccan_agreement` items, drafted from
the `([GOVERNING])`-tagged Draft A rather than Draft B or the reordered Draft C. On the
12-item precedence comparison, governing-source-cited-first rises from `8/12` to `10/12`,
citation precision from `0.656` to `0.728` and figure recall from `0.592` to `0.664`.

**Decision.**

1. **Prompt guard.** `backend/rag/prompts/answer.md` adds a general group-extension and
   treaty-article attribution faithfulness guard plus a `VERIFIED RULES` citation cue,
   so group statements and treaty articles are attributed to the sheet that carries them.
2. **Retrieval filter.** `backend/rag/rules.py` pre-filters `nationality_scope` in SQL
   (`_allowed_scopes`) instead of post-filtering in Python, with selectivity and parity
   tests; the bilingual `TOPICS` regex expands to general (non-immigration-jargon) phrasing.
3. **Golden hygiene.** Stale `lookup_diploma_rncp` references are cleared from
   `evals/golden/golden_v2.yaml` (per `AGENTS.md`, the diploma tool no longer exists).

**Consequences.** On the full 50-item judged `golden_v2` run (`zai-glm-5-3`, `low`, judge
`mistral-large-4-0`), behaviour accuracy holds at `1.000` while citation precision moves to
`0.596` and faithfulness to `0.989`; the remaining unsupported sentences concentrate in
`multi_regime` (`0.936`, was `0.959` before the rules filter). The next gains target the
precedence opening-sentence hit rate (`10/12`) and multi-regime faithfulness.

## D-037 - Corpus expansion, lexical SQL CTE materialization, and Step B isolated retrieval (2026-12-07)

**Context.** Step B of the corpus-expansion track widens the indexed residence-permit
perimeter and removes a query-planner latency regression exposed by the larger index.
Isolated `evals.run_evals --set golden_v2 --pipeline hybrid-precedence` (50 items,
42 scored, 12 precedence) quantifies the change before and after.

**Decision.**

1. **Corpus expansion (`sources/manifest.yaml`).** Added 12 verified live DILA
   Service-Public fact sheets (`F2208` Carte de résident de 10 ans `[settling]`,
   `F2726` Déclaration de nationalité par mariage `civil_status` pulling Code civil
   art. `21-2`, `F2718` DCEM, `F21032` perte, `F22312` vol, `F35807` changement
   d'adresse, `F35808` changement d'état civil, `F11892` retrait de titre, `F17048`
   CIR, `F39530` examen civique, `F34501` niveau de français, `F35792` talent-famille),
   refreshed 2 drifted live titles (`F2209`, `F19315`), and expanded CESEDA Annexe 10
   from 11 to 35 regular-stay points (+24 points: `3, 7-15, 24, 27, 29-30, 33-35, 37,
   49, 52, 55, 59, 63, 65`). Dead feed IDs are explicitly excluded (`F35797`, `F2731`
   absent from live DILA `vosdroits-latest.zip`), as are out-of-scope Annexe 10 point 66
   (*admission exceptionnelle au séjour* - irregular-stay regularisation outside
   `AGENTS.md` scope), asylum/protection (`38-43`) and overseas territories (`67-69`).
2. **Stage assignments.** Expanded/transversal sheets and non-core Annexe 10 points
   carry `journey_stages: []` (only `F2208`/`52` -> `[settling]` and `27` ->
   `[finishing]`), because `STAGE_BOOST = 1.25` in `backend/rag/retrieval.py` is a
   post-fusion soft rank multiplier rather than a hard filter; empty stages keep these
   sources fully retrievable without crowding core student/job-offer sheets (notably
   keeping `F16922` at rank 3 on `v2_020` while surfacing `F35792` at rank 4).
3. **Lexical SQL CTE materialization (`backend/rag/retrieval.py`).** Profiling the
   expanded index exposed a PostgreSQL 12+ query-planner regression in
   `HybridRetriever._lexical`: because the `q` CTE was referenced once, PostgreSQL
   inlined `tsvector_to_array(to_tsvector('french', question))` inside the per-row
   `ORDER BY` `matched_terms` correlated subplan, re-parsing the question tsvector for
   every matching candidate row (~80% of retrieval latency). Wrapping `q.c.arr` in
   `cast(select(q.c.arr).scalar_subquery(), ARRAY(Text))` introduces a second CTE
   reference so PostgreSQL evaluates `q` once (InitPlan/materialized CTE), producing
   bit-for-bit identical rankings across all 50 `golden_v2` items while cutting
   `hybrid-precedence` latency from `p50 1,892.2 ms / p95 2,860.8 ms` (and BEFORE
   `1,547.8 ms / 2,223.8 ms`) to `p50 357.5 ms / p95 942.6 ms` (5.3x p50 speedup vs
   pre-fix; 4.3x vs BEFORE). Guarded by compiled-SQL unit tests in
   `backend/tests/test_retrieval_sql.py`.
4. **Evaluation trade-off.** The single rank movement on `v2_042` (`tool_verification`,
   generic Lyon prefecture question with `stage: null`) is accepted: student sheet
   `F2231` moved from rank 10 to rank 12 behind newly indexed `F2208` and a new law
   chunk (`tool_verification` `recall@10` `0.5625 -> 0.5000`); all `25/25` previously
   passing `recall@10 == 1.0` items remained `1.0` and global `recall@5`, `ndcg@10`,
   and `mrr` all improved.
5. **Deployment.** Render auto-deploys the `backend/rag/retrieval.py` latency fix;
   `.github/workflows/nightly.yml` (`dry_run=false`) must be triggered after merge to
   ingest the expanded manifest into production Supabase.

**Consequences.** The local index grows from `1,315` to `1,621` chunks (`+306`: `+196`
`fact_sheet` across 41 sheets, `+110` `law` across 474 sources including Code civil
art. `21-2` `LEGIARTI000006419780` and 75 Annexe 10 chunks across 35 points; 560
distinct sources, 0 null embeddings). Isolated `hybrid-precedence` retrieval improves on
`recall@5`, `ndcg@10` and `mrr` while p50 latency drops 4.3x below the pre-expansion
baseline; the one `recall@10` regression is confined to a `tool_verification` item
whose answers come from deterministic tools and the rules table, not chunk retrieval.
Full BEFORE vs AFTER numbers are recorded in `docs/eval-results.md`.

## D-038 - Dual-vector query translation, balanced partial-regime retrieval, LLM intent topic, and eval observability (2026-12-07)

**Context.** After Step B corpus expansion (`D-037`), retrieval on `golden_v2` left three
structural issues: (1) `search_query_fr` from the intent extractor only fed the French
lexical side while `vector` embedded raw English; (2) partial-exclusivity bilateral
agreements (`tunisian_1988`, `moroccan_1987`) had uncapped treaty slots that pushed
CESEDA/Service-Public sheets out on uncovered topics, while `algerian_1968`'s `MAX_PER_TREATY = 2`
evicted `article-7` (`v2_031`) and equal-priority `AGREEMENT_FIRST = ("treaty", "case_law")`
allowed Conseil d'État decisions to precede the treaty text; and (3) `evals.run_evals`
lacked `recall@20`/pool diagnostics and penalized `tool_verification` items for
unretrievable `tool:*` pseudo-sources.

**Decision.**

1. **Dual-vector query fusion with dedup (`backend/rag/retrieval.py`).** When
   `lexical_query` is present and differs from `question` after whitespace/case
   normalization, `HybridRetriever.retrieve` batches `embed([question, lexical_query])` in
   a single HTTP call, runs two dense rankings (`vector_q`, `vector_fr`) each weighted at
   `0.5` (preserving total `1.0` vector weight vs `0.5` lexical), and returns the French
   vector as `query_vector` for treaty/case-law supplement reuse. Matching or blank
   queries embed `[question]` once at full `1.0` weight.
2. **Balanced dual-bucket partial-regime retrieval (`backend/rag/search.py`,
   `sources/regimes.yaml`, `backend/rag/answer.py`).** Partial-exclusivity agreements
   (`tunisian_1988`, `moroccan_1987`) fetch `PARTIAL_TREATY_CANDIDATES = 20` treaty
   chunks and select `PARTIAL_TREATY_SLOTS = 4` treaty chunks (guaranteeing the static
   `residual_clause_source_id` — `article-11` / `article-9` — in the final treaty slot
   when not already in top `4`) plus `depth - 4` general CESEDA/Service-Public chunks
   without topic-guessing regexes. `tunisian_agreement` and `moroccan_agreement` answer
   instructions direct the model to inspect both buckets side-by-side and lead with the
   governing text.
3. **Complete-exclusivity cap & strict treaty priority (`backend/rag/precedence.py`,
   `backend/rag/search.py`, `backend/rag/answer.py`).** Raised `MAX_PER_TREATY` from `2`
   to `3` so complete-exclusivity Algerian retrieval retains `article-7` alongside
   `article-7-ter`/`article-7-bis`, removed `AGREEMENT_FIRST` in favor of strict
   `treaty -> 0, case_law -> 1, scope -> 2, else -> 3`, and reinforced
   `PRECEDENCE_INSTRUCTIONS["agreement"]` so governing treaty articles always precede
   supporting case law.
4. **LLM-driven `intent_topic` with regex fallback (`backend/rag/extract.py`,
   `backend/rag/prompts/extract.md`, `backend/rag/graph.py`).** Added optional
   `ExtractedIntent.intent_topic` (`"rights" | "procedure" | None`, classifying
   residence/marriage durations as `"rights"` and administrative filing steps as
   `"procedure"`) passed via `topic_override` into `precedence.decide`, keeping `_PROCEDURE`
   as the fallback for non-LLM callers (`app/eligibility.py`, `evals/retrievers.py`, or
   extractor timeouts) and preserving the complete-exclusivity `non_applicable_permits`
   guard.
5. **Eval observability & label sync (`evals/run_evals.py`, `evals/retrievers.py`,
   `evals/golden/golden_v2.yaml`, `.env.example`).** Captured pre-precedence `pool_chunks`,
   added `recall@20`, `pool_recall@20`, `pool_recall@all`, and `chunk_ranking` to retrieval
   reports, excluded non-document `tool:*` refs from document-retrieval scoring via
   `split_ref` (while leaving `evals.agent` tool checks intact), updated `v2_020`
   `must_cite` to Step B's dedicated `fact_sheet:F35792` (*talent-famille*), and synced
   `.env.example` chat prices to `1.4` / `4.4` (`zai-glm-5-3`).

**Consequences.** Isolated `golden_v2` retrieval (`hybrid-precedence`, `depth = 20`)
improves from Step B `recall@5 0.7262 / recall@10 0.7897 / right_source_wins 0.8333` to
`0.8056 / 0.8571 / 0.9167` (`11/12`) while `p95` latency drops `32%` (`942.6 -> 636.9 ms`)
and `golden` v1 holds `7/7` `right_source_wins` with zero regressions. Live verification
on the bilateral slice flips `v2_031` and `v2_032` to `governing_first = True`, isolating
remaining English/lay-French lexical vocabulary gaps (e.g., `v2_030` `F2209`) for
ingestion-time contextual enrichment and BM25 scoring.

## D-039 - Ingestion-time Contextual Retrieval prefixes and Pure-SQL Okapi BM25 (2026-12-07)

**Context.** After `D-038` (PR 1), two core retrieval limits remained: (1) Postgres FTS
ranked lexical matches using length-blind cover density (`ts_rank_cd` with no IDF and
without corpus term/length statistics), and (2) raw chunks omitted document/regime context
and everyday bilingual phrasing (e.g., *conjoint de Français* vs *époux de Français* on
`F2209`). Replacing `ts_rank_cd` with proper corpus-wide Okapi BM25 and enriching chunks
at ingestion time closes both gaps without modifying verbatim legal text.

**Decision.**

1. **Schema & trigger-free BM25 tables (`backend/db/migrations/versions/0012_contextual_bm25.py`,
   `backend/db/models.py`).** Added `chunks.search_context`,
   `chunks.search_context_hash`, and `chunks.tsv_len` (`INTEGER NOT NULL DEFAULT 0`), and
   rebuilt the generated `tsv` column using `translate(coalesce(title, '') || ' ' ||
   coalesce(search_context, '') || ' ' || text, '/', ' ')`. Added `chunk_terms`
   (`PRIMARY KEY (lexeme, chunk_id)` plus covering `ix_chunk_terms_lexeme_tf` with
   `INCLUDE (tf)` for index-only scans), `term_idf`, and singleton `doc_stats` with RLS
   and `REVOKE` grants matching `0010`. Stats are maintained explicitly via
   `refresh_bm25_stats()` (`LATERAL unnest(c.tsv)` with `GREATEST(COALESCE(cardinality(t.positions), 1), 1)`
   for exact term frequencies and `GREATEST(COALESCE(AVG(tsv_len), 1.0), 1.0)` empty-DB
   guard) rather than row/statement triggers, avoiding full-corpus rebuilds on per-chunk
   commits.
2. **Contextual Retrieval ingestion (`backend/ingestion/contextualize.py`,
   `backend/ingestion/prompts/contextualize.md`, `backend/ingestion/embed.py`,
   `backend/ingestion/store.py`, `backend/ingestion/__main__.py`, `backend/app/config.py`,
   `.env.example`).** `mistral-small-2506` (`CONTEXT_MODEL`) generates a 40–70 token
   administrative/bilingual prefix per chunk grounded strictly in `<document_metadata>`,
   `<document_outline>`, and `<chunk>` (never inventing legal figures per `AGENTS.md`
   rule 6). Outputs are cached by `content_hash` and invalidate `chunks.embedding = NULL`
   so `ingestion embed` re-embeds `title + "\n\n" + search_context + "\n\n" + text`.
   `contextualize_chunks` uses a bounded `ThreadPoolExecutor` sliding window with
   `cancel_futures=True`, parses float `Retry-After` headers with 6-retry exponential
   `429` backoff, and refreshes BM25 stats in a `finally:` block (`ingestion sync` and
   `ingestion refresh-bm25` invoke the same refresh). `search_context` is strictly
   index-only and never exposed in `RetrievedChunk.text`, LLM answer prompts, or citations.
3. **Pure-SQL Okapi BM25 & RRF calibration (`backend/rag/retrieval.py`).** Replaced
   `ts_rank_cd` in `HybridRetriever._lexical` with Okapi BM25 (`BM25_K1 = 1.2`,
   passage-level `BM25_B = 0.4` down from document-level `0.75` for uniform
   contextualized chunks) over the InitPlan-materialized `q` CTE, and upgraded
   `DEFAULT_WEIGHTS` from `{"lexical": 0.5, "vector": 1.0}` (`D-016`) to
   `{"lexical": 0.8, "vector": 1.0}` calibrated jointly across `golden_v2` and `golden` v1.
4. **Retained EN→FR `_TERM_EXPANSIONS` (`backend/rag/retrieval.py`).** Read-only A/B
   evaluation on the contextualized BM25 index showed removing the 6 remaining generic
   EN→FR term expansions regressed both `golden_v2` (`recall@10 0.8849 -> 0.8730`,
   `ndcg@10 0.7611 -> 0.7465`, `mrr 0.8044 -> 0.7825`) and `golden` v1 (`recall@5
   0.8067 -> 0.7867`, `ndcg@10 0.8005 -> 0.7847`), because `search_context` prefixes are
   predominantly French while raw English queries enter French-stemmed BM25 when no
   `search_query_fr` is supplied.

**Consequences.** Backfilling and re-embedding all `1,621` corpus chunks leaves `0` null
contexts or embeddings (`doc_stats`: `n_docs=1,621`, `avg_len=151.57` vs `114.35`;
`term_idf=3,631` vs `3,326`; `chunk_terms=130,288` vs `115,974`, `max_tf=28`). Isolated
`golden_v2` retrieval improves over PR 1 on `recall@5` (`0.8056 -> 0.8095`), `recall@10`
(`0.8571 -> 0.8849`), `pool_recall@all` (`0.9008 -> 0.9087`), `ndcg@10`
(`0.7461 -> 0.7611`), `mrr` (`0.7901 -> 0.8044`), and p50 latency (`298.5 -> 280.3 ms`)
while preserving `right_source_wins 11/12` and `golden` v1 `7/7` (`recall@10 0.8800`,
`ndcg@10 0.8005`, `p50 256.8 ms`). In full 50-item judged `golden_v2` execution,
`expected_source_cited` reaches `1.000` (`41/41`), `faithfulness` holds at `0.989`
(`261/264`, $0 offline `mistral-large-4-0` judge), and `removed_sentence_rate` drops
(`0.028 -> 0.022`), while exposing a single-sheet `depth=10` flooding edge case on
`v2_024` addressed immediately in the follow-up `rag.search` pool change.


## D-040 - Jev System One control loop: dual-regime retrieval, Noul reranker, 1-retry evidence gate, lazy-prompt triage (2026-12-08)

**Context.** D-039 closed retrieval quality gaps with contextual BM25, but the Jev router (step-8) was still a basic upfront classifier: it discarded the `subject_regime` distribution after taking `.choice`, always ran the `mistral-small-2506` extract call, and had no post-retrieval verification. Ambiguous regime seams (e.g. Algerian + EU spouse) hard-committed to one bucket; vague real-world queries silently assumed a default profile; irrelevant chunks survived RRF fusion.

**Decision.**

1. **Single-call expansion (`backend/rag/jev_router.py`).** `classify_routing` still makes ONE parallel `client.system_one(...)` call but now exposes the full `subject_regime` probability distribution (`regime_probabilities: dict[str, float]`) and adds three triage questions: `needs_slot_extraction` (Noul), `missing_critical_context` (Noul), `missing_field` (Choice: nationality | permit_type | salary_or_diploma | none).

2. **Conditional extract skip (`backend/rag/graph.py`).** When Jev is active and `needs_slot_extraction < 0.30` (`EXTRACT_SKIP_THRESHOLD`) with no explicit tool-triggering request fields, the `mistral-small-2506` extract LLM call is skipped entirely — cutting p50 latency and token spend on general-rule questions.

3. **Dual-regime retrieval + soft-routing rule (`backend/rag/graph.py`, `dual_regimes()`).** Regimes with probability >= 0.25 (`DUAL_REGIME_THRESHOLD`, max 2) are retrieved in parallel and merged before fusion/reranking. **Soft-routing rule:** explicit request fields (`nationality`, `regime_id` set in the panel, captured as `explicit_regime_set` in `route` before `clarify` overwrites them) are HARD filters — only that regime is searched. An INFERRED regime (Jev or regex fallback) is a SOFT label: always unioned with `"general"` (`inferred ∪ {"general"}`) so no inferred classifier label can erase valid general CESEDA evidence before reranking. The deterministic `detect_regime(question)` treaty hit joins the same soft union (a Jev "general" never removes it from the retrieval pool; "general" is never hard-excluded either). The Jev Score reranker then prunes irrelevant chunks and `precedence.order` (re-applied after the merge and after the rerank) still enforces treaty superiority and `governing_source_cited_first` on the merged pool.

4. **Lazy-prompt clarify routing.** `missing_critical_context >= 0.70` (`MISSING_CONTEXT_THRESHOLD`) + `missing_field` feeds the `clarify` node's `missing_context` chips so vague queries surface the right clarification instead of assuming a default profile.

5. **Post-retrieval Score reranker (`rerank_chunks` in `jev_router.py`).** After RRF fusion, the top 20 candidates are scored concurrently via `asyncio.gather` with a single 4-level `Score` question ("Irrelevant to the user's question" / "Tangential background or wrong legal regime" / "Supports procedural or secondary details" / "Directly governs or answers the core legal rule asked about"). Chunks with `score >= 1.2` (`RERANK_THRESHOLD`) are kept, sorted descending; below-threshold chunks inside the top 20 are dropped — only the un-reranked tail beyond the top slice survives, after the kept ones. Timeout/error falls back silently to un-reranked RRF order. `precedence.order` is re-applied after the dual-regime merge and after the rerank, so governing treaty chunks always rank ahead of general CESEDA chunks.

6. **Bounded 1-retry evidence gate (`backend/rag/graph.py`).** If zero chunks pass the reranker threshold, exactly one retry fires with widened filters (drop `domain` filter, broaden `regime` to `general`), then reranks once more before allowing `abstain`. `retrieval_retried: bool` and `reranker_kept_count: int` are recorded in graph state/telemetry.

**Thresholds.** `DUAL_REGIME_THRESHOLD = 0.25`, `EXTRACT_SKIP_THRESHOLD = 0.30`, `MISSING_CONTEXT_THRESHOLD = 0.70`, `RERANK_THRESHOLD = 1.2` (4-level `Score`, not a Noul), `RERANK_TIMEOUT_S = 2.0`.

**Fallback contract.** Everything stays behind `jev_router.enabled()` (requires `TYPESAFE_API_KEY`, respect `JEV_ROUTER_DISABLED`). All Jev calls use strict timeouts (2s default); on any error/timeout the caller falls back silently to the deterministic path. All 1037 offline tests pass without `TYPESAFE_API_KEY`. The v3_004 renewal case is now handled by Jev's own calibrated `handoff` criteria plus a strict Noul gate (`HANDOFF_OVERRIDE_THRESHOLD = 0.85`, no text regexes): only a confident handoff signal may flip an in-scope question to a handoff.

**Consequences.** See `evals/results/current/` benchmark diff vs `2026-12-08-v3-agent-judge.json` on branch `step-9-jev-control-loop`.

### D-040 addendum - `Score` reranker disabled by default; upfront triage retained (2026-12-08)

**A/B ablation.** golden_v3 (56 verified items), `deepseek-flash` answerer + `deepseek-flash`
judge, same commit and DB: `evals/results/current/2026-12-08-v3-ablation-jev-off.json` vs
`2026-12-08-v3-ablation-jev-on.json` (Jev FULL = triage + reranker). Jev OFF → Jev FULL:

| metric | Jev OFF | Jev FULL | delta |
|---|---|---|---|
| governing_source_cited_first | 0.929 | 0.786 | **-0.143** |
| key_fact_figure_recall | 0.820 | 0.738 | **-0.082** |
| expected_source_cited | 0.979 | 0.936 | -0.043 |
| behaviour_accuracy | 1.000 | 0.964 | -0.036 |
| removed_sentence_rate | 0.003 | 0.020 | +0.017 |
| faithfulness | 0.904 | 0.915 | +0.011 |
| citation_precision | 0.499 | 0.506 | +0.007 |
| extract_skipped_rate | 0.000 | 0.304 | +0.304 |

Pruning inside the top-20 drops governing treaty chunks that hybrid BM25 + vector +
`precedence.order` would have ranked first, which is exactly what
`governing_source_cited_first` (-0.143) and `key_fact_figure_recall` (-0.082) measure. The
upfront triage half is a pure win on the messy slice (`2026-12-08-messy-triage-jev-{off,on}.json`,
10 items): handoff accuracy 0.500 → 1.000 (**+0.500**), and on golden_v3 30% of items skip
the `mistral-small-2506` extract call (`extract_skipped_rate` 0.304).

**Decision.**

1. The post-retrieval `Score` reranker is now **opt-in**: `JEV_RERANK_ENABLED=1` re-enables it;
   unset/`0` (the default) bypasses `_apply_reranker` in `backend/rag/graph.py` and makes
   `rerank_chunks` (`backend/rag/jev_router.py`) return chunks unchanged without any Jev call.
   The bounded 1-retry evidence gate fires only when the reranker is on. Hybrid BM25 + vector
   + `precedence.order` (re-applied after the dual-regime merge) is therefore untouched, and
   `reranker_kept_count` equals the full chunk count when the reranker is off.
2. **Upfront triage stays active whenever `jev_router.enabled()` is True**: `route`,
   `handoff_override` (strict 0.85 Noul gate), extract-skip (`EXTRACT_SKIP_THRESHOLD`), dual-
   regime soft union, and lazy-prompt clarify routing are unchanged.
3. Setting added: `jev_rerank_enabled` in `backend/app/config.py` (default False, `.env` via
   `JEV_RERANK_ENABLED`, documented in `.env.example`).

**Verification.** Re-run with the reranker off (`JEV_ROUTER_DISABLED=0`, default flag):
`evals/results/current/2026-12-08-v3-ablation-jev-triage-only.json` — 3-way comparison
Jev OFF vs Jev FULL vs Jev triage-only is in the commit message; `/metrics` refreshed via
`evals.export_metrics`.

**Tuning follow-up (branch `jev-golden-v3-tuning`).** The triage-only run still trailed Jev
OFF on golden_v3 (behaviour 0.982 vs 1.000, governing-first 0.857 vs 0.929). Item-level diff
pinned three causes, fixed with Jev signals used more carefully:

1. **Extract-skip vs the orient gate** (`extract_entities`): a renewal question whose permit
   type no deterministic pattern catches (e.g. "renouveler la RECE une deuxième fois ?",
   v2_009) now always runs the extractor — without a `permit_type` the `after_clarify` orient
   gate misroutes it to the generic `vague_renewal` answer.
2. **Jev regime fan-out only on a non-general argmax** (`retrieve`): when Jev's argmax regime
   is `general`, a secondary regime at the 0.25 dual threshold (eu_eea_swiss on the Blue-Card
   question, v2_022) no longer joins the fan-out and pollutes the merged pool. A deterministic
   `detect_regime` hit still joins the soft union first, unchanged.
3. **Confident Jev `topic` as retrieval override** (`retrieve`, `JEV_TOPIC_MIN_CONFIDENCE =
   0.90`): when the extract call was skipped, a confident Jev `topic` stands in for the
   extractor's `intent_topic` — `topic` also drives `governing` for treaty regimes in
   `precedence.decide`, so governing-source ranking survives without the extractor.


## D-041 - DeepSeek (CN, direct API) as default answerer, `GET /models` catalog with EU/CN region badges (2026-12-08)

**Context.** D-035 made `zai-glm-5-3` the Mistral-hosted default. Cross-family evaluation
(step-9, commit 8bdc344) showed the direct DeepSeek API (`deepseek-flash`, China-hosted)
matching or beating the EU-hosted candidates on the golden sets at a lower list price, so
the default answerer moved to DeepSeek when its key is configured, while keeping every
model selectable per request and the hosting region visible to the user (GDPR
transparency: immigration status is sensitive data, AGENTS.md rule 5).

**Decision.**

1. **Default answerer (`backend/app/ask.py`, `rag/answer.py`).** `deepseek-flash` via the
   direct DeepSeek API (CN-hosted) is the `/ask` default when `DEEPSEEK_API_KEY` is set;
   otherwise the Mistral EU API model (`ANSWER_MODEL`, `zai-glm-5-3`). The `model` request
   field keeps selecting any catalog id; a key is required only for the provider actually
   selected.

2. **Model catalog (`backend/app/models.py`, `GET /models`).** Single source of truth for
   selectable answer models: id, label, provider, hosting region (`EU`/`CN`) and the
   resolved default. The frontend fetches it once via its `/api/models` proxy and
   initialises the switcher to `response.default` — no hardcoded default in the client;
   the request payload omits `model` when it equals the default so backend-side default
   changes apply without a frontend redeploy.

3. **Pricing (`backend/app/limits.py`).** `deepseek-flash` is priced in `MODEL_CHAT_RATES`
   at the DeepSeek list rates ($0.30 / $1.20 per 1M input/output tokens), same as the
   Mistral-EU-hosted flash variant; `app/usage.py` reports the resolved default via
   `app.models.default_model_id()` and the embedding model from `rag.embeddings`.

4. **GDPR / region note.** With `DEEPSEEK_API_KEY` set, answers are generated by a
   China-hosted provider; the UI labels every model with an EU/CN region badge
   (`ModelSwitcher`) so users can see and choose where processing happens. Regardless of
   provider, no user text is persisted (rule 5): `query_logs` stays metadata-only.

**Consequences.** Deployment sets `DEEPSEEK_API_KEY` to ship the CN default; leaving it
unset keeps the EU-hosted Mistral default. `mistral-medium-2604` keeps its historical
pricing for past `query_logs` rows. Eval cross-checks (`--provider deepseek`,
`--judge` on DeepSeek) continue to work offline comparisons aside.

## D-042 - Two-tier daily question limit and minimal accounts (2026-12-09)

> **Superseded by D-044** (2026-12-09): the custom stdlib accounts (`backend/app/auth.py`,
> `/auth/*` routes, the `users` table) are replaced by Supabase Auth; the two-tier limits,
> the spend cap and the trusted-proxy client-IP rule are kept unchanged by D-044.

**Context.** The anonymous daily limit was 20 questions (`DAILY_QUESTION_LIMIT`, D-020), a
single tier for every visitor. The product wants 10 questions per day for anonymous visitors
and a higher tier for registered users, which requires accounts. AGENTS.md rule 5 said
"no accounts"; this entry records the user-approved amendment: accounts are allowed, but
every privacy invariant of rule 5 is preserved — no user text is persisted, no raw IP, the
email is stored only as an HMAC, the anonymous identity remains the daily-salted IP HMAC,
and all new tables carry RLS (D-022).

**Decision.**

1. **Two tiers.** `DAILY_QUESTION_LIMIT=10` questions per anonymous visitor per UTC day
   (default changed from 20); `ACCOUNT_DAILY_QUESTION_LIMIT=100` per registered user per
   UTC day, keyed by `HMAC(secret, "{brand}:user:{id}")` instead of the IP hash
   (`backend/app/limits.py`, `config.py`, migration 0013).
2. **Minimal accounts.** Email + password only, stdlib only: scrypt password hashing and
   HMAC-SHA256 signed bearer tokens (30-day TTL, secret `AUTH_SECRET`). The email is
   persisted only as `HMAC-SHA256(secret, normalized email)` in the `users` table — never
   the raw email, never user text. Endpoints: `POST /auth/register`, `POST /auth/login`,
   `GET /auth/me` (`backend/app/auth.py`).
3. **`POST /ask`** accepts an optional `Authorization: Bearer` header and returns the quota
   `{limit, used, remaining}` on 200; on 429/503 it returns `X-Quota-Limit`,
   `X-Quota-Used` and `X-Quota-Remaining` headers.
4. **Global backstop unchanged.** The monthly spend cap (`MONTHLY_SPEND_CAP_EUR`, D-020)
   still applies to everyone, anonymous and registered alike.
5. **Account tier scope.** The account tier applies to `POST /ask` only;
   `/eligibility/check` keeps its per brand+IP daily counter (D-030).
6. **Accepted enumeration trade-off on register.** Login is non-enumerable by body and
   timing (unknown email and wrong password are indistinguishable), but register
   necessarily returns 409 `email_taken` when an email already exists, so account
   existence is enumerable by design. The mitigation is a per-IP throttle of 20 auth
   attempts / 15 min on `/auth/register` and `/auth/login`.
7. **`AUTH_SECRET` in production.** `AUTH_SECRET` must be set in production
   (`render.yaml` `generateValue`); when unset it is derived from `IP_HASH_SECRET`, so a
   holder of `IP_HASH_SECRET` could forge bearer tokens. Rotating `IP_HASH_SECRET`
   without `AUTH_SECRET` also orphans accounts (tokens and the account email HMAC stop
   verifying). The config validator fails closed: with `TRUST_FORWARDED_FOR=true` the
   service refuses to start without `AUTH_SECRET` instead of deriving one.
8. **Account counter keys.** Account counter keys are day-salted HMACs of the user id,
   never linkable across days or to an IP.
9. **Trusted-proxy client IP, no hop counting.** Instead of counting proxy hops, the
   frontend proxy authenticates itself with a shared secret: it sends
   `X-Proxy-Secret: INTERNAL_PROXY_SECRET` (`generateValue` in `render.yaml`; the SAME
   value is set on the frontend service) plus `X-Client-IP` (the rightmost inbound XFF
   entry). The backend trusts `X-Client-IP` only on a constant-time (`compare_digest`)
   match of the secret and a value that parses as an IP address; otherwise it falls back
   to the rightmost `X-Forwarded-For` entry (when `TRUST_FORWARDED_FOR=true`) or the peer
   host, so a direct caller can never spoof its client IP.

**Consequences.** `render.yaml` and `.env.example` are updated (daily limit "10", account
limit "100", `AUTH_SECRET` `generateValue`). The frontend stores only the bearer token in
localStorage and shows the remaining questions. Rotating `AUTH_SECRET` invalidates all
tokens. Login is non-enumerable by body and timing (unknown email and wrong password are
indistinguishable); register necessarily returns 409 `email_taken` for an existing email, so
account existence is enumerable by design — the mitigation is a per-IP throttle of 20 auth
attempts / 15 min on `/auth/register` and `/auth/login`.

## D-043 - Aggregate-only usage analytics (visits, prompts) (2026-12-09)

**Context.** `GET /usage` already aggregated `query_logs`, but nothing measured distinct
daily visitors or refusals: 429/503 refusals were invisible to the public metrics, so there
was no way to see traffic levels or the effect of limit changes.

**Decision.**

1. **New table `analytics_daily`** (`day` primary key, columns `visitors`, `questions`,
   `refused`; `backend/db/models.py`, migration 0013), upserted by `backend/app/limits.py`
   in the same transaction as the rate-limit admission check: `visitors` +1 on a visitor's
   first question of the day, `questions` +1 when admitted, `refused` +1 on
   `rate_limited` or `spend_cap`.
2. **Exposure.** `GET /usage` (`backend/app/usage.py`) returns
   `account_daily_question_limit`, `today` (`{day, visitors, questions, refused}`) and
   `last_30_days` (the last 29 days plus today); the frontend `/metrics` page renders a
   "Visitors & questions (last 30 days)" section.
3. **Strategy.** What is collected, the metric definitions and how each metric is used are
   documented in `docs/analytics.md`.

**Consequences.** The table is aggregate-only: no visitor hashes or any per-visitor row are
persisted, and the `/usage` privacy contract is unchanged. The new table carries RLS per the
migration test policy (D-022).

## D-044 - Supabase Auth, 30-day query_logs and thumbs feedback (2026-12-09)

**Context.** D-042 shipped custom stdlib accounts (scrypt hashes, HMAC-signed bearer tokens, a
local `users` table) to give signed-in users a higher daily limit. AGENTS.md rule 5 was amended
again: accounts and billing are delegated to Supabase Auth (Stripe-ready), and `query_logs` may
store user prompts, rewritten retrieval queries, retrieval diagnostics and thumbs up/down
feedback for product debugging on a **30-day rolling retention**, auto-purged, with a clear UI
notice. That amendment supersedes D-005's metadata-only `query_logs` stance and D-042's custom
account stack.

**Decision.**

1. **Supabase Auth replaces the custom accounts.** The frontend uses `@supabase/ssr`
   (cookie-based SSR for the App Router: `src/lib/supabase/client.ts`, `server.ts`,
   `proxy.ts` + `src/proxy.ts`, the Next 16 proxy convention) configured with
   `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`. The auth modal
   supports sign-up, sign-in, sign-out and password reset. Removed: `backend/app/auth.py`,
   the `/auth/*` routes, the `users` table (migration 0013) and all localStorage token
   plumbing — no token is handled in browser JS and no account PII is stored locally.
   In `frontend/src/app/api/ask/route.ts` the Supabase server client reads the session from
   the cookies and forwards `Authorization: Bearer <access_token>` to FastAPI.
2. **The backend verifies the JWT against the project JWKS.** `backend/app/supabase_auth.py`
   checks the Bearer token against `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`
   (RS256/ES256, `aud=authenticated`, `iss={SUPABASE_URL}/auth/v1`, 30 s leeway) with a
   process-local JWKS cache (1 h TTL, one forced refetch on an unknown `kid`, stale keys served
   if the endpoint is down); `sub` becomes the account user id. Any verification failure
   resolves to the anonymous tier — fail closed, never a 500. `SUPABASE_URL` is a backend env
   var (`.env.example`, `render.yaml`); unset means a presented token is unverifiable and
   treated as anonymous.
3. **Limits keep their shape.** Anonymous visitors get `DAILY_QUESTION_LIMIT=10` per UTC day,
   verified accounts `ACCOUNT_DAILY_QUESTION_LIMIT=100` (day-salted HMAC counter keys,
   `app/limits.py`), and `MONTHLY_SPEND_CAP_EUR=5` remains the global backstop for both tiers.
4. **30-day `query_logs`.** Migration 0013 extends `query_logs` with `tier` (`anon`/`account`),
   `question_text`, `rewritten_query`, `top_score`, `cited_sources` (JSONB), `outcome`
   (`ok`/`refused`/`rate_limited`/`error`) and `feedback` (`up`/`down`/NULL), guarded by check
   constraints; the table keeps RLS enabled and `REVOKE ALL` from `anon`, `authenticated` and
   `service_role` (D-022 policy, asserted by the migration tests). `app/retention.py` runs
   `DELETE FROM query_logs WHERE created_at < now() - interval '30 days'` once at startup and
   then every 6 h. `analytics_daily`, `GET /usage`, `/metrics` and `docs/analytics.md` keep
   their aggregate-only contract.
5. **Feedback.** `POST /feedback {query_log_id, feedback}` records the first vote on a log row
   (409 `already_voted` on a repeat, 404 `not_found` on an unknown or already-purged id);
   `POST /ask` responses carry `query_log_id`, and the `/ask` UI shows minimal thumbs up/down
   buttons on each answer. A short notice under the composer reads: "Queries are kept for 30
   days to improve accuracy. Avoid entering full names or ID numbers."
6. **Two-edge anonymous IP forwarding (kept from D-042 item 9).** `INTERNAL_PROXY_SECRET`
   (documented in `.env.example`, `generateValue` in `render.yaml`, the SAME value on the
   frontend service): with `FORWARD_CLIENT_IP=true` the Next.js proxy sends `X-Proxy-Secret`
   plus `X-Client-IP` (the rightmost inbound `X-Forwarded-For` entry); `app.ask.client_ip`
   honours `X-Client-IP` only when the secret matches via `hmac.compare_digest` and the value
   parses as an IP, otherwise it falls back to the rightmost `X-Forwarded-For`. Unit tests
   cover the valid proxy secret + `X-Client-IP`, a forged `X-Client-IP` with a missing or
   wrong secret, and a direct caller spoofing `X-Forwarded-For`.

**Consequences.** `AUTH_SECRET` is gone from `.env.example` and `render.yaml` (replaced by
`SUPABASE_URL` on the backend and the two `NEXT_PUBLIC_SUPABASE_*` vars on the frontend);
rotating the Supabase project keys means updating both services. The `users` table disappears,
so deleting a user in the Supabase dashboard removes their account tier (the day-salted counter
key is simply never used again — no local cleanup needed). Question text is now persisted for up
to 30 days: the UI notice and the startup/scheduled purge are the GDPR/CNIL mitigation, and the
migration tests pin the exact column set and the RLS/revoke posture.

**Addendum (self-service account deletion, 2026-12-09).** The account dialog offers a two-step
"delete my account" flow backed by `DELETE /api/account`
(`frontend/src/app/api/account/route.ts`): the route verifies the caller from the SSR session
cookies and calls `auth.admin.deleteUser(user.id)` through a server-only admin client built with
the OPTIONAL `SUPABASE_SERVICE_ROLE_KEY` (a `[frontend]` server-only var in `.env.example`,
never `NEXT_PUBLIC_*`, so the browser never sees it), then clears the session cookies. The
backend itself stays JWKS-only (`SUPABASE_URL` + public JWKS, no service-role key, no stored
PII — unchanged). When the service-role key is unset the route answers 501 and the UI disables
the delete button with a note; deleting the user in the Supabase dashboard remains the fallback.
A read-only `GET /quota` (backend `app/ask.py` + `app/limits.py` `DatabaseGuard.peek`, proxied by
`frontend/src/app/api/quota/route.ts`) reports `{tier, limit, used, remaining}` without
incrementing any counter, so the account dialog shows accurate daily usage before the first
`/ask`.
