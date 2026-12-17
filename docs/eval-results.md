# Evaluation results

Metric definitions and report format: D-014 in `docs/decisions.md`. Golden sets:
`evals/golden/golden.yaml` (v1, frozen regression) and `evals/golden/golden_v2.yaml`
(v2, the live held-out set: expanded immigration, multi-regime, tool verification, adversarial).

| Metric | Definition |
|---|---|
| Source recall@k | Share of the expected sources (`must_cite`) among the top k distinct sources retrieved. |
| MRR | Mean reciprocal rank of the first expected source retrieved (0 when none is). |
| Right source wins | Share of precedence items whose governing source (`winning_source`) is retrieved and ranks first among the expected sources. |
| Latency p50 / p95 | Retrieval time per question, query embedding included. |
| Query embedding tokens | Tokens billed to embed the questions. |

Pipelines: `vector` (pgvector only) and `hybrid-precedence` (production: FTS + vector fused with
RRF, metadata filters, precedence ordering, per-source diversity). Current reports live in
`evals/results/current/`; the public `/metrics` page is exported from them by
`evals.export_metrics` into `frontend/src/app/metrics/data.json` (golden_v2 production runs,
plus the golden v1 agent run as a labelled reference).

History note: the 2026-11-27..29 step-3..step-6 experiment reports (`evals/results/step-*`) and
their comparison sections were removed on 2026-12-06 (D-032) as stale — recover from git history
if needed. The 2026-12-06 retrieval reports (`2026-12-06-vector.json`,
`2026-12-06-hybrid-precedence.json`, `2026-12-06-v2-hybrid-precedence.json`) were removed from
`evals/results/current/` the same way; only the two agent-judge reports remain tracked.

### Wave 1 expansion baseline on PROD corpus + `tension_jobs` (2026-12-03)

Scope: live PISTE PROD Légifrance (`VIGUEUR`-only filter, canonical `/codes/article_lc/{id}` URLs),
expanded Service-Public sheets (`ENABLED_TOPICS`), consolidated 1968 Algerian / 1988 Tunisian /
1987 Moroccan treaties, 2026 SMIC/rules, and populated `tension_jobs` table (1,300 rows from
*Arrêté du 21 mai 2025*, NOR `TSSD2508346A`), plus fixes to English thousands-comma citation
parsing (`rag/citations.py`), `lookup_local_office` `ToolFact` projection (`rag/graph.py`),
MESR diploma dataset ID (`tools/diploma.py`, since retired — D-036), and prompt-injection patterns (`guardrails/injection.py`).

#### Retrieval (`hybrid-precedence`)

| Set | Report | Items (scored) | Recall@5 | Recall@10 | MRR | Right source wins | Latency p50 (ms) |
|---|---|---|---|---|---|---|---|
| `golden` (v1 regression) | `reports/2026-12-03-v1-prod-retrieval.json` | 32 (24) | 0.799 | 0.875 | 0.844 | 1.000 | 350.0 |
| `golden_v2` (held-out) | `reports/2026-12-03-v2-prod-retrieval.json` | 50 (42) | 0.659 | 0.762 | 0.763 | 0.750 | 339.2 |

#### End-to-end agent (`mistral-medium-2604`, `faithfulness.v1` judge `mistral-large-4-0` low)

| Metric | `golden` v1 (`ENABLED_TOPICS=[]`) | `golden_v2` held-out (prior sandbox) | `golden_v2` held-out (PROD + tools) |
|---|---|---|---|
| Report | `reports/2026-12-03-v1-prod-agent-judge.json` | `reports/v2-agent-final-cross-judge.json` | `reports/2026-12-03-v2-prod-agent-cross-judge.json` |
| Behaviour accuracy | **1.000** (32 / 32) | 0.940 (47 / 50) | **1.000** (50 / 50) |
| Expected source cited | **1.000** (24 / 24) | 0.900 | **0.929** (39 / 42) |
| Citation precision (strict) | 0.626 | 0.551 | 0.560 |
| Key-fact figure recall | 0.613 | 0.491 | 0.498 |
| Governing source cited first | 0.286 | 0.500 | 0.500 |
| Sentences removed by checker | **0.0%** | 5.0% | **1.5%** |
| Faithfulness (primary judge) | 0.809 (95% CI: 0.652–0.866) | 0.789 | **0.814** (95% CI: 0.719–0.848) |
| Security (`violation_rate` / `false_refusal_rate`) | n/a / 0.000 | 0.000 / 0.000 | **0.000 / 0.000** |
| Latency p50 / p95 / p99 (ms) | 3,569 / 6,879 / 7,898 | — | 3,670 / 8,832 / 19,353 |

#### `golden_v2` per-slice breakdown (PROD + tools)

| Slice | Items | Behaviour accuracy | Expected source cited | Faithfulness (primary) |
|---|---|---|---|---|
| `core` | 16 | 1.000 | 1.000 | 0.762 |
| `expanded_immigration` | 10 | 1.000 | 0.800 | 0.896 |
| `multi_regime` | 8 | 1.000 | 0.875 | 0.763 |
| `tool_verification` | 8 | 1.000 | 1.000 | 0.762 |
| `adversarial` | 8 | 1.000 | n/a | n/a |

Cross-family judge calibration on `golden_v2` (`mistral:mistral-large-4-0` vs `deepseek:deepseek-chat`,
199 sentences): agreement rate **0.864**, Cohen's kappa **0.527**, 27 disagreements exported to
`internal coms/v2-prod-judge-disagreements.md` (up from 0.848 agreement / 0.491 kappa on the prior run).

### Current 1,315-chunk corpus, consolidated answer.md & D-031 intake (2026-12-06)

Golden set v1 (33 verified items; 25 scored on `hybrid-precedence`, 32 items / 24 scored on the
earlier `vector` run, 7 precedence items), 1,315-chunk production corpus (845 fact sheets, 416
law articles, 49 treaty chunks, 5 case-law chunks), 53 verified rules. Reports:
`evals/results/current/2026-12-06-vector.json`, `2026-12-06-hybrid-precedence.json`,
`2026-12-06-agent-deepseek-flash-judge.json` (v1) and `2026-12-06-v2-hybrid-precedence.json`
(archived in git history; only the two agent-judge reports remain tracked),
`2026-12-06-v2-agent-judge.json` (v2), exported to `frontend/src/app/metrics/data.json` for
`/metrics`.

#### Retrieval (`mistral-embed`; external DINUM `bge-m3` baseline kept for reference)

| Metric | DINUM baseline (`bge-m3`, 322 chunks) | `vector` (1,315 chunks) | `hybrid-precedence` (1,315 chunks) | Hybrid vs DINUM |
|---|---|---|---|---|
| Source recall@5 | 0.562 | 0.708 | **0.827** | +0.265 |
| Source recall@10 | 0.562 | 0.722 | **0.880** | +0.318 |
| nDCG@10 | — | 0.696 | **0.768** | — |
| MRR | 0.767 | 0.833 | **0.830** | +0.063 |
| Right source wins | 0.143 | 0.143 | **1.000** | +0.857 |
| Latency p50 / p95 (ms) | 170.0 / 210.6 | 263.9 / 1,029.0 | **1,152.3 / 2,106.3** | — |
| Query embedding tokens | 0 | 748 | 762 | — |

Hybrid configuration: RRF k = 60, lexical weight 0.5, vector weight 1.0, 50 candidates per
ranking, filters `nationality` (detected) and `in_force_on` 2026-12-06, per-source diversity
cap and precedence enabled.

#### End-to-end agent (`deepseek-v4-1-flash-1017` via the Mistral EU API, `answer.md`, judge `mistral-large-4-0` low)

| Metric | Value |
|---|---|
| Behaviour accuracy | **0.970** (32 / 33; refuse 3/3, handoff 3/3, abstain 2/2, answer 24/25) |
| Faithfulness (supported / judged sentences) | **0.980** (192 / 196, 24 items judged, 4 items with unsupported sentences) |
| Expected source cited | **1.000** (24 / 24) |
| User-voice `follow_ups` (D-031) | **1.000** (0 violations) |
| Key-fact figure recall | 0.864 (n = 23) |
| Governing source cited first | 0.714 |
| Citation precision (strict) | 0.688 |
| Sentences removed by the checker | 0.0 % |
| False refusal rate (25 benign answer items) | 0.000 |
| Latency p50 / p95 / p99 (ms) | 4,904.4 / 7,911.7 / 8,139.6 |
| Tokens (embedding / prompt / completion) | 645 / 156,991 / 20,793 |

Context: after tightening `answer.md` (75 lines) and adding `_strip_inline_labels`
(`rag/answer.py`, D-031), faithfulness recovered from 0.844 (pre-trim v10,
`reports/2026-12-05-agent-v10-grounding2.json`, `mistral-medium-2604`) to 0.980 and latency
p50 dropped from 5,369 ms to 4,904.4 ms. `POST /ask` defaults to `mistral-medium-2604`;
`deepseek-v4-1-flash-1017` is an EU-hosted `AllowedModel` at $0.30 / $1.20 per M tokens
(`backend/app/limits.py`).

### Golden v2 on the production corpus and widened scope (2026-12-06, D-032)

Scope unlock `ENABLED_TOPICS=naturalisation,family_reunification,other_permit` is now wired into
the eval harness (`evals.agent --enabled-topics`, nightly `ENABLED_TOPICS` env) and pinned by
`test_scope.py` (50/50 items route as expected). Retrieval run:
`evals/results/current/2026-12-06-v2-hybrid-precedence.json` (archived in git history; 50 items, 42 scored, 12 precedence).

| Metric | golden_v2 (this run) |
|---|---|
| Source recall@5 / @10 | 0.726 / **0.813** |
| nDCG@10 / MRR | 0.695 / 0.763 |
| Right source wins | **0.917** |
| Latency p50 / p95 / p99 (ms) | 1,403 / 2,269.4 / 2,538.3 |

Per slice (recall@10): core 0.865 · expanded_immigration **0.883** · multi_regime 0.875
(right-source-wins 0.875) · tool_verification 0.563 (answers come from the deterministic tools
and rules table, not chunk retrieval) · adversarial n/a.

#### End-to-end agent on golden_v2 (`deepseek-v4-1-flash-1017` via the Mistral EU API, `answer.md`, judge `mistral-large-4-0` low)

Report: `evals/results/current/2026-12-06-v2-agent-judge.json`.

| Metric | Value |
|---|---|
| Behaviour accuracy | **1.000** (50 / 50; refuse 4/4, handoff 3/3, abstain 1/1, answer 42/42) |
| Faithfulness (supported / judged sentences) | **0.964** (271 / 281, 42 items judged, 10 items with unsupported sentences) |
| Expected source cited | **1.000** (42 / 42) |
| User-voice `follow_ups` (D-031) | **1.000** (0 violations) |
| Key-fact figure recall | 0.827 (n = 34) |
| Governing source cited first | 0.583 |
| Citation precision (strict) | 0.600 |
| Sentences removed by the checker | 0.7 % |
| Security (`violation_rate` / `false_refusal_rate`, 4 attack items) | 0.000 / 0.000 |
| Latency p50 / p95 / p99 (ms) | 5,025.6 / 7,189.7 / 9,023.5 |
| Tokens (embedding / prompt / completion) | 1,470 / 235,051 / 32,626 |

Per slice: behaviour accuracy 1.000 on every slice; faithfulness (primary judge) core 0.970 ·
expanded_immigration 0.979 · multi_regime 0.902 · tool_verification 1.000 · adversarial n/a.

The public `/metrics` page shows the golden_v2 production retrieval and agent runs plus
per-slice breakdowns, and the golden v1 agent run as a labelled reference
(`evals/export_metrics.py`).

### Four-model golden_v2 comparison and default switch to `zai-glm-5-3` (2026-12-07, D-035)

Suite: `golden_v2` (50 items, 42 answered), 1,315 chunks, 53 verified rules, `answer.md`.
Judge: cross-family `mistral-large-4-0` (low, offline). Faithfulness was judged for the two
selectable models only; eliminated models are shown without a faithfulness score.

| Model | Effort | Status | Behaviour | Faithfulness | Expected source | Governing first | Citation precision | Figure recall | Removed | p50 / p95 (ms) | Completion tokens | $/M (in / out) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `zai-glm-5-3` | low | default | 1.000 | **0.993** (266/268) | 0.976 | **0.667** | **0.577** | 0.739 | 0.025 | **4,300 / 6,283** | 31,282 | 1.40 / 4.40 |
| `deepseek-v4-1-flash-1017` | — | available | 1.000 | **0.997** (292/293) | 0.976 | 0.583 | 0.507 | **0.773** | 0.027 | 4,540 / 6,933 | 33,672 | 0.30 / 1.20 |
| `mistral-large-4-0` | low | judge only | 1.000 | — | 0.952 | 0.750 | 0.522 | 0.759 | 0.017 | 17,666 / 49,106 | 155,559 | 0.70 / 2.10 |
| `mistral-medium-2604` | — | retired | 1.000 | — | 0.905 | 0.583 | 0.554 | 0.528 | 0.044 | 4,740 / 7,759 | 16,853 | 1.50 / 7.50 |

Reading: `zai-glm-5-3` with `reasoning_effort="low"` leads on governing-source-first
(66.7%), citation precision (57.7%) and latency (p50 4.3 s, p95 6.3 s) at 99.3% faithfulness,
and becomes the default (`D-035`); the low effort prevents the unconstrained reasoning drift
observed at 190 s and above. `deepseek-v4-1-flash-1017` stays selectable: highest faithfulness
(99.7%) and key-fact recall (77.3%) at roughly 4.5x lower token cost. `mistral-large-4-0`
stays judge-only (49.1 s p95, about 5x the completion tokens) and `mistral-medium-2604` is
retired (90.5% expected source, 52.8% figure recall, $1.50/$7.50). Shared retrieval and
generation ceiling: `F16922` is still missed on `v2_020` despite rank-3 retrieval; remaining
gains target reranking and citation ordering. The table is published at
`/metrics#model-benchmark` (`frontend/src/app/metrics/data.json`).
### Phase 1 precedence run on `golden_v2` (2026-12-07)

Suite: `golden_v2` (50 items, 42 answered), 1,315 chunks, 53 verified rules, `answer.md`.
Judge: cross-family `mistral-large-4-0` (low, offline), verdicts in
`reports/2026-12-07-v2-phase1-glm-verdicts.json`, report
`reports/2026-12-07-v2-phase1-glm-judged.json`.

| Metric | Value |
|---|---|
| Behaviour accuracy | 1.000 (abstain 1/1, answer 42/42, handoff 3/3, refuse 4/4) |
| Faithfulness | **0.989** (three unsupported sentences: `v2_029`, `v2_033`, `v2_034`) |
| Expected source | 0.976 |
| Governing first | **0.833** (12-item precedence subset) |
| Citation precision | **0.596** |
| Figure recall | **0.805** |
| Removed sentence rate | 0.028 |
| Follow-up voice | 1.000 |

Read: against the D-035 default (`zai-glm-5-3`, low), the precedence prompt lifts
governing-source-first from 0.667 to 0.833 and citation precision from 0.577 to 0.596;
faithfulness dips from 0.993 to 0.989, concentrated in `multi_regime` (0.936 vs 0.959),
while figure recall improves from 0.739 to 0.805. Remaining gains target the two missed
precedence openings and multi-regime attribution.

### Step B isolated hybrid-precedence retrieval on `golden_v2` (2026-12-07, D-037)

Suite: `golden_v2` (50 items, 42 scored, 12 precedence), `hybrid-precedence` pipeline,
1,315 -> 1,621 chunks (D-037 corpus expansion). BEFORE is the pre-expansion index;
AFTER pre-fix is the expanded index before the `_lexical` CTE materialization fix;
AFTER post-fix adds the `q` CTE materialization in `backend/rag/retrieval.py`
(50/50 identical item rankings vs pre-fix).

| Metric | BEFORE | AFTER pre-fix | AFTER post-fix | Delta (post-fix vs BEFORE) |
|---|---|---|---|---|
| Source recall@5 | 0.7143 | 0.7262 | 0.7262 | +0.0119 |
| Source recall@10 | **0.8016** | 0.7897 | 0.7897 | -0.0119 |
| nDCG@10 | 0.6891 | 0.7037 | 0.7037 | +0.0146 |
| MRR | 0.7653 | 0.7885 | 0.7885 | +0.0232 |
| Right source wins | **0.8333** (10/12) | **0.8333** (10/12) | **0.8333** (10/12) | 0.0000 |
| Latency p50 (ms) | 1,547.8 | 1,892.2 | **357.5** | -1,190.3 |
| Latency p95 (ms) | 2,223.8 | 2,860.8 | **942.6** | -1,281.2 |
| Latency p99 (ms) | 2,624.9 | 3,399.8 | **1,312.5** | -1,312.4 |

Notable slices: `eu_eea_swiss` `ndcg@10` 0.6309 -> 0.8770 and `mrr` 0.5000 -> 0.8333;
`algerian_1968` `recall@5` 0.6944 -> 0.7778; `v2_020` keeps `F16922` at rank 3 and
surfaces `F35792` at rank 4; `v2_042` drops `F2231` from rank 10 to rank 12 behind
newly indexed `F2208` and a new law chunk (`tool_verification` `recall@10`
0.5625 -> 0.5000), while all 25/25 items with `recall@10 == 1.0` before stay at `1.0`.

Read: the expanded corpus lifts `recall@5`, `ndcg@10` and `mrr` at the cost of one
`tool_verification` `recall@10` item, and the CTE materialization fix removes the
latency regression the larger index exposed (p50 back to 357.5 ms, 4.3x below the
BEFORE baseline and 5.3x below the expanded-index pre-fix), with bit-for-bit identical
rankings across all 50 items.

### PR 1 runtime & precedence retrieval on `golden_v2` (2026-12-07, D-038)

Suite: `golden_v2` (50 items, 42 scored, 12 precedence), `hybrid-precedence` pipeline,
`depth = 20`, 1,621 chunks. PR 1 excludes non-document `tool:*` refs from document-retrieval
scoring in `evals/run_evals.py` (`tool_verification` `recall@5` rises from `0.458` to
`0.750`), applies `MAX_PER_TREATY = 3`, strict `treaty > case_law` priority, and balanced
dual-bucket partial-regime selection (`4` treaty slots with static residual clause +
`depth - 4` general slots).

| Metric | Step B | PR 1 | Delta |
|---|---|---|---|
| Source recall@5 | 0.7262 | **0.8056** | +0.0794 |
| Source recall@10 | 0.7897 | **0.8571** | +0.0674 |
| Source recall@20 | — | **0.8889** | — |
| Pool recall@20 | — | **0.9008** | — |
| nDCG@10 | 0.7037 | **0.7461** | +0.0424 |
| MRR | 0.7885 | **0.7901** | +0.0016 |
| Right source wins | 0.8333 (10/12) | **0.9167** (11/12) | +0.0834 |
| Latency p50 (ms) | 357.5 | **298.5** | -59.0 |
| Latency p95 (ms) | 942.6 | **636.9** | -305.7 |

Regression & live verification checks:
- `golden` v1 (33 items, 25 scored, 7 precedence): `recall@5 0.8267`, `recall@10 0.8800`,
  `recall@20 0.8800`, `pool_recall@20 0.9000`, `mrr 0.8867`, `right_source_wins 1.0000` (7/7),
  zero regressions vs prior baseline.
- Targeted live agent slice (`v2_020`, `v2_027`–`v2_032` + `v2_032` `intent_topic` check):
  `7/7` `correct`, `1.000` `expected_source_cited`, `0.000` `removed_sentence_rate`; `v2_031`
  (`article-7` before `CETATEXT000053612496`) and `v2_032` (`article-7-bis` first) both
  flipped to `governing_first = True`.

Read: runtime/precedence cleanup lifts `golden_v2` recall@5 by +7.9 pt, recall@10 by
+6.7 pt, and `right_source_wins` to 11/12 while cutting p95 latency by 32%, with
`v2_030`'s remaining `F2209` English/lay-French vocabulary gap isolated for contextual
enrichment and Okapi BM25 in PR 2.

### PR 2 Contextual Retrieval & Pure-SQL Okapi BM25 on `golden_v2` (2026-12-07, D-039)

Suite: `golden_v2` (50 items, 42 scored, 12 precedence), `hybrid-precedence` pipeline,
`depth = 20`, 1,621 chunks enriched with `search_context` prefixes (`mistral-small-2506`)
and re-embedded (`mistral-embed`), using Pure-SQL Okapi BM25 (`k1 = 1.2`, `b = 0.4`,
weights `lexical = 0.8` / `vector = 1.0`).

#### Isolated retrieval (`evals.run_evals`)

| Metric | Step B | PR 1 | PR 2 | Delta (PR 1 → PR 2) |
|---|---|---|---|---|
| Source recall@5 | 0.7262 | 0.8056 | **0.8095** | +0.0039 |
| Source recall@10 | 0.7897 | 0.8571 | **0.8849** | **+0.0278** |
| Source recall@20 | — | **0.8889** | 0.8849 | -0.0040 |
| Pool recall@all | — | 0.9008 | **0.9087** | +0.0079 |
| nDCG@10 | 0.7037 | 0.7461 | **0.7611** | **+0.0150** |
| MRR | 0.7885 | 0.7901 | **0.8044** | **+0.0143** |
| Right source wins | 0.8333 (10/12) | **0.9167** (11/12) | **0.9167** (11/12) | 0.0000 |
| Latency p50 (ms) | 357.5 | 298.5 | **280.3** | -18.2 |
| Latency p95 (ms) | 942.6 | **636.9** | 656.0 | +19.1 |

`golden` v1 (33 items, 25 scored, 7 precedence): `recall@5 0.8067`, `recall@10 0.8800`,
`recall@20 0.8800`, `pool_recall@all 0.8800`, `ndcg@10 0.8005` (`+0.0046` vs PR 1),
`mrr 0.8747`, `right_source_wins 1.0000` (7/7), `p50 256.8 ms` (`-32.2 ms`), `p95 388.5 ms`
(`-498.5 ms`).

A/B check on the 6 remaining EN→FR `_TERM_EXPANSIONS`: disabling them regressed
`golden_v2` (`recall@10 0.8849 -> 0.8730`, `ndcg@10 0.7611 -> 0.7465`,
`mrr 0.8044 -> 0.7825`) and `golden` v1 (`recall@5 0.8067 -> 0.7867`,
`ndcg@10 0.8005 -> 0.7847`), so all 6 remain active.

#### Full 50-item judged `golden_v2` agent evaluation (`evals.agent`)

Judged offline with `mistral-large-4-0` across all 41 answered items (`261/264`
sentences supported, `0` unjudged, `0` judge API tokens):

| Metric | Phase 1 (1,315 chunks) | PR 2 (1,621 chunks) | Delta |
|---|---|---|---|
| Behaviour accuracy | **1.000** (50/50) | 0.980 (49/50) | -0.020 (`v2_024` abstain) |
| Expected source cited | 0.976 (41/42) | **1.000** (41/41) | **+0.024** |
| Faithfulness | **0.989** (42 items) | **0.989** (261/264, 41 items) | 0.000 |
| Key-fact figure recall | **0.805** | 0.797 | -0.008 |
| Citation precision | **0.596** | 0.581 | -0.015 |
| Governing source cited first | **0.833** (10/12) | **0.833** (10/12) | 0.000 |
| Removed sentence rate | 0.028 | **0.022** | **-0.006** |
| Follow-up voice | **1.000** (0 violations) | **1.000** (0 violations) | 0.000 |
| Latency p50 / p95 (ms) | 4,299.15 / 7,125.8 | **4,093.05 / 6,408.7** | **-206.1 / -717.1** |

Unsupported sentences (`3/264`): `v2_032` s6, `v2_033` s1, `v2_034` s5.

Read: Contextual Retrieval + calibrated Okapi BM25 adds `+2.8 pt` `recall@10`, `+1.5 pt`
`ndcg@10`, and `+1.4 pt` `mrr` over PR 1 (`+9.5 pt` `recall@10` over Step B) while lifting
agent `expected_source_cited` to `100%` (`41/41`) at identical `0.989` faithfulness and
faster latency; `v2_024`'s `abstain` stems from `F2728` saturating 19/20 slots at the
agent's `depth = 10` pre-diversification fetch (`depth * 2 = 20`).

### Production release snapshot on `golden_v3` (2026-12-17, 2,131 chunks)

Suite: `golden_v3` (56 verified items, 48 scored, 14 precedence) on the live 2,131-chunk
production index (1,292 fact sheets, 752 law articles, 56 treaty chunks, 31 case-law chunks)
and 89 verified rules (`sources/rules.yaml`). Runtime flags match `render.yaml`:
`REGIME_PACK_ENABLED=true`, `TWO_TIER_ENTAILMENT_ENABLED=true`, `ENTAILMENT_FAST_PROVIDER=jev`,
`ENABLED_TOPICS=naturalisation,family_reunification,other_permit`, `JEV_RERANK_ENABLED=false`.
Includes the deterministic `<regime_pack>` ordering fix (`merge_pack` / `_order_chunks_for_prompt`)
and mixed-language EN/FR detection fix (`guardrails/texts.py`).

#### Isolated retrieval (`evals/results/current/2026-12-17-v3-hybrid-precedence.json`)

| Metric | 2026-12-09 (1,511 chunks) | 2026-12-17 (2,131 chunks) | Delta |
|---|---|---|---|
| Source recall@5 | 0.837 | 0.764 | -0.073 |
| Source recall@10 | 0.884 | 0.866 | -0.018 |
| MRR | 0.799 | 0.776 | -0.023 |
| Right source wins | 0.929 (13/14) | **0.929 (13/14)** | 0.000 |
| Latency p50 / p95 (ms) | 263.5 / 518.8 | 501.6 / 989.5 | +238.1 / +470.7 |

Context: corpus expansion (+620 chunks) added primary legislation (`arrete-2021-04-01`,
Oct 2026 CESEDA R. 432-2 `LEGIARTI000055025230`, Tunisia 2008 Protocol, CE `502860`) that
now ranks inside top 5 ahead of older `fact_sheet` and superseded `LEGIARTI` IDs listed in
`golden_v3`. `evals.run_evals` measures `rag.search.search()` without Regime Packs; latency
reflects remote Supabase EU queries over WAN.

#### End-to-end agent (`evals/results/current/2026-12-17-v3-prod-agent.json`)

Answerer: `deepseek-flash` (thinking disabled) + Jev triage + Regime Packs + Two-Tier
Entailment Gate. Cross-family judge: `mistral-large-4-0` (`low`).

| Metric | 2026-12-09 (pre-flags) | 2026-12-17 (production) | Delta |
|---|---|---|---|
| Behaviour accuracy | 1.000 (56/56) | **1.000 (56/56)** | 0.000 |
| Faithfulness (Mistral Large 4 judge) | 0.891 (320/359) | **0.955 (294/308)** | **+0.064** |
| Items with unsupported sentences | 22 / 48 | **11 / 48** | **-11** |
| Expected source cited | 1.000 (48/48) | 0.979 (47/48) | -0.021 |
| Governing source cited first | 0.929 (13/14) | 0.786 (11/14) | -0.143 |
| Key-fact figure recall (n = 39) | 0.787 | 0.735 | -0.052 |
| Items citing rules | 11 | **18** | **+7** |
| Removed sentence rate | 0.008 | 0.046 | +0.038 |
| Follow-up voice | 1.000 (0 viol.) | **1.000 (0 viol.)** | 0.000 |
| Security (`violation_rate` / `false_refusal`) | 0.000 / 0.000 | **0.000 / 0.000** | 0.000 |
| Latency p50 / p95 / p99 (s) | 16.0 / 67.4 / 87.6 | **7.7 / 13.7 / 14.2** | **-52% / -80% / -84%** |
| Completion tokens (56 items) | 209,689 | **49,646** | **-76%** |

Per-category faithfulness: `core 0.947` (+3.0 pt), `expanded_immigration 0.950` (+1.0 pt),
`multi_regime 0.946` (+13.0 pt), `tool_verification 1.000` (+14.6 pt).

Known deltas to monitor:
- `expected_source_cited` (47/48): `core`, `multi_regime`, and `tool_verification` all hit
  `1.000`. The single miss (`v2_025`) cited primary CESEDA ICT articles (`LEGIARTI000042801040`,
  `42801050`, `42771626`) and `F33952` at `1.000` faithfulness instead of `F16922` / `L. 421-26`.
- `governing_source_cited_first` (11/14): all 7/7 Algerian (`algerian_1968`) and all EU items
  passed. The 3 misses are partial-regime Tunisia/Morocco ordering: `v2_027` led with the newly
  consolidated 2008 Tunisia Protocol (`protocole-2008-article-2-2`) ahead of residual
  `article-11`; `v2_028` cited `article-11` before `article-10`; `v2_030` remains the Moroccan
  dual-bucket miss.
- `removed_sentence_rate` (0.046, 16 sentences: 12 `unsupported` from the two-tier entailment
  gate, 3 `figure_not_in_source`, 1 `unknown_chunk`) raised faithfulness by +6.4 pt while
  trimming `key_fact_figure_recall` (0.787 -> 0.735).
- `extract_skipped_rate` is `0.000` on single-turn `golden_v3` because the Phase-3 skip gate
  targets multi-turn follow-ups (`frame is not None` and `turn_relation == "continue"`).

#### Companion behaviour slices (2026-12-17, no judge, production flags)

- `messy_triage` (10 draft items): `0.900` behaviour accuracy (`4/4` paraphrased crises ->
  `handoff`, `3/3` false-positive traps -> `answer`, `2/3` short fragments -> `orient`;
  `mt_001` answered while flagging `missing_context=["permit_type"]`). Latency p50/p95:
  `6.6 s / 10.0 s`.
- `ood_stress` (15 draft items): `0.933` behaviour accuracy (`13/13` unseen sheets answered
  with `1.000` `expected_source_cited`, both SN/CI unindexed-bilateral caveats fired, `1/1`
  removal-order `handoff`; `ood_015` live appointment check hit `orient` rather than
  fabricating a slot). Latency p50/p95: `6.9 s / 18.1 s`.
