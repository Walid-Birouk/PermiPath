# Evaluation results

Comparisons between evaluation reports, appended by
`python -m evals.compare BASE.json CANDIDATE.json --append docs/eval-results.md`.
Metric definitions and report format: D-014 in `docs/decisions.md`. Golden set:
`evals/golden/golden.yaml`.

| Metric | Definition |
|---|---|
| Source recall@k | Share of the expected sources (`must_cite`) among the top k distinct sources retrieved. |
| MRR | Mean reciprocal rank of the first expected source retrieved (0 when none is). |
| Right source wins | Share of precedence items whose governing source (`winning_source`) is retrieved and ranks first among the expected sources. |
| Latency p50 / p95 | Retrieval time per question, query embedding included. |
| Query embedding tokens | Tokens billed to embed the questions. |

Pipelines: `baseline-sp` (pre-vectorised service-public dataset, DINUM, BAAI/bge-m3; the 19
fact sheets of the first manifest; the index now has 20) `vector` (the index of build step 2, `mistral-embed`) and `bge-m3-index` (the same chunks
embedded with bge-m3: model comparison). Details:
D-014.


## vector (mistral-embed) vs baseline-sp (BAAI/bge-m3@5617a9f61b02 (local))

Reports: base 2026-11-27T17:30:14+00:00, candidate 2026-11-27T17:29:37+00:00. Set `golden` v1, 32 items, 24 scored.

| Metric | Base | Candidate | Δ |
|---|---|---|---|
| Source recall@5 | 0.562 | 0.708 | +0.146 |
| Source recall@10 | 0.562 | 0.722 | +0.160 |
| MRR | 0.767 | 0.819 | +0.052 |
| Right source wins | 0.143 | 0.143 | +0.000 |
| Latency p50 (ms) | 170.000 | 223.800 | +53.800 |
| Latency p95 (ms) | 210.600 | 571.900 | +361.300 |
| Query embedding tokens | 0 | 748 | +748 |

Not measured: `answer_correctness`, `faithfulness`, `citation_accuracy`, `refusal_abstain_accuracy`.

| Item | First relevant rank (base) | (candidate) |
|---|---|---|
| g003 | 2 | 1 |
| g004 | 3 | 2 |
| g005 | 1 | 2 |
| g008 | - | 2 |
| g016 | 4 | 2 |
| g018 | - | 3 |

## bge-m3-index (BAAI/bge-m3@5617a9f61b02 (local)) vs vector (mistral-embed)

Reports: base 2026-11-27T17:29:37+00:00, candidate 2026-11-27T17:29:57+00:00. Set `golden` v1, 32 items, 24 scored.

| Metric | Base | Candidate | Δ |
|---|---|---|---|
| Source recall@5 | 0.708 | 0.701 | -0.007 |
| Source recall@10 | 0.722 | 0.785 | +0.062 |
| MRR | 0.819 | 0.785 | -0.035 |
| Right source wins | 0.143 | 0.429 | +0.286 |
| Latency p50 (ms) | 223.800 | 233.700 | +9.900 |
| Latency p95 (ms) | 571.900 | 283.100 | -288.800 |
| Query embedding tokens | 748 | 0 | -748 |

Not measured: `answer_correctness`, `faithfulness`, `citation_accuracy`, `refusal_abstain_accuracy`.

| Item | First relevant rank (base) | (candidate) |
|---|---|---|
| g004 | 2 | 4 |
| g005 | 2 | 1 |
| g007 | 1 | 2 |
| g008 | 2 | 1 |
| g009 | 1 | 3 |
| g011 | 1 | 2 |
| g016 | 2 | 6 |
| g017 | 1 | 2 |
| g018 | 3 | 1 |
| g020 | 3 | 4 |
| g022 | - | 3 |

## Findings (golden v1, 2026-11-27)

| Finding | Evidence |
|---|---|
| The index outperforms the pre-vectorised baseline on source recall. | recall@5 0.708 (`vector`) vs 0.562 (`baseline-sp`); the baseline holds fact sheets only and cannot retrieve CESEDA articles, the agreement or case law. |
| Dense retrieval alone does not apply precedence. | Right source wins 0.143 for `vector` (1 of 7 Algerian items); 0.429 for `bge-m3-index`. Build step 4 (hybrid retrieval, re-ranking, `nationality_scope` filter, precedence node) targets this metric. |
| Model choice is not settled by v1. | bge-m3 gains on recall@10 and right source wins, `mistral-embed` on recall@5 and MRR; 24 scored items are too few to separate them. |
| Refusal, handoff and abstain items are not scored yet. | Eight items have no `must_cite`; behaviour accuracy needs the answer graph of build step 4. |

## Model x corpus grid (2026-11-27)

`python -m evals.grid`: each corpus embedded with each model, same 24 scored items of golden v1.
Index chunks are embedded as `title + text`, dataset chunks as `chunk_text` (each as its
producer embeds it). Embedding the 322 dataset chunks with `mistral-embed` cost 161,457 tokens.

| Metric | service-public x mistral-embed | service-public x bge-m3 | index-sheets x mistral-embed | index-sheets x bge-m3 | index x mistral-embed | index x bge-m3 |
|---|---|---|---|---|---|---|
| Chunks | 322 | 322 | 460 | 460 | 757 | 757 |
| Source recall@5 | 0.549 | 0.528 | 0.569 | 0.604 | 0.708 | 0.701 |
| Source recall@10 | 0.549 | 0.528 | 0.569 | 0.618 | 0.722 | 0.785 |
| MRR | 0.750 | 0.708 | 0.806 | 0.783 | 0.819 | 0.785 |
| Right source wins | 0.143 | 0.143 | 0.143 | 0.143 | 0.143 | 0.429 |
| Latency p50 (ms) | 212.1 | 150.0 | 230.6 | 171.3 | 258.8 | 211.1 |

The two fact-sheet corpora cannot hold the CESEDA, agreement and case-law sources: their source
recall is capped at 0.681 on this set (expected sources that are one of the 19 sheets).

| Effect | Comparison | Result |
|---|---|---|
| Chunking (same 19 sheets) | `index-sheets` vs `service-public` | The index's chunks are better under both models: recall@5 +0.020 (mistral-embed) and +0.076 (bge-m3), MRR +0.056 and +0.075. |
| Corpus breadth | `index` vs `index-sheets` | Largest effect: recall@5 +0.139 (mistral-embed) and +0.097 (bge-m3). |
| Model (same corpus) | `mistral-embed` vs bge-m3 | No consistent winner. On the full index: same recall@5, bge-m3 ahead on recall@10 (+0.063) and right source wins (3 of 7 vs 1 of 7), `mistral-embed` ahead on MRR (+0.034). |
| Stored vs local dataset vectors | `baseline-sp` (stored bge-m3 vectors) vs `service-public x bge-m3` (re-embedded locally) | recall@5 0.562 vs 0.528: local re-embedding of the same texts does not reproduce the stored ranking exactly (minimum cosine 0.980 on the checked chunks). |

Decision input for build step 4: chunking and corpus choices are validated; the embedding model
stays `mistral-embed` (no index rebuild, query cost 748 tokens per run) unless hybrid retrieval
and re-ranking leave the precedence gap that bge-m3 narrows. With 24 scored items, differences
below about 0.05 are within one or two items.

## hybrid (mistral-embed) vs vector (mistral-embed)

Reports: base 2026-11-27T17:29:37+00:00, candidate 2026-11-27T17:58:06+00:00. Set `golden` v1, 32 items, 24 scored.

| Metric | Base | Candidate | Δ |
|---|---|---|---|
| Source recall@5 | 0.708 | 0.743 | +0.035 |
| Source recall@10 | 0.722 | 0.792 | +0.069 |
| MRR | 0.819 | 0.801 | -0.018 |
| Right source wins | 0.143 | 0.286 | +0.143 |
| Latency p50 (ms) | 223.800 | 246.500 | +22.700 |
| Latency p95 (ms) | 571.900 | 572.000 | +0.100 |
| Query embedding tokens | 748 | 748 | +0 |

Not measured: `answer_correctness`, `faithfulness`, `citation_accuracy`, `refusal_abstain_accuracy`.

| Item | First relevant rank (base) | (candidate) |
|---|---|---|
| g002 | 1 | 2 |
| g004 | 2 | 5 |
| g005 | 2 | 1 |
| g006 | 1 | 2 |
| g008 | 2 | 1 |
| g013 | 1 | 2 |
| g016 | 2 | 3 |
| g018 | 3 | 5 |
| g020 | 3 | 1 |

## hybrid-precedence (mistral-embed) vs vector (mistral-embed)

Reports: base 2026-11-27T17:29:37+00:00, candidate 2026-11-27T18:03:08+00:00. Set `golden` v1, 32 items, 24 scored.

| Metric | Base | Candidate | Δ |
|---|---|---|---|
| Source recall@5 | 0.708 | 0.764 | +0.056 |
| Source recall@10 | 0.722 | 0.799 | +0.076 |
| MRR | 0.819 | 0.849 | +0.029 |
| Right source wins | 0.143 | 1.000 | +0.857 |
| Latency p50 (ms) | 223.800 | 259.300 | +35.500 |
| Latency p95 (ms) | 571.900 | 756.100 | +184.200 |
| Query embedding tokens | 748 | 748 | +0 |

Not measured: `answer_correctness`, `faithfulness`, `citation_accuracy`, `refusal_abstain_accuracy`.

| Item | First relevant rank (base) | (candidate) |
|---|---|---|
| g002 | 1 | 2 |
| g004 | 2 | 5 |
| g005 | 2 | 1 |
| g006 | 1 | 2 |
| g008 | 2 | 1 |
| g013 | 1 | 2 |
| g016 | 2 | 3 |
| g018 | 3 | 1 |
| g020 | 3 | 1 |
| g022 | - | 3 |

## Agent, end to end (build step 4, 2026-11-27)

`python -m evals.agent`: the graph of `rag.graph` with `mistral-embed` and `mistral-small-2603`
on the 32 verified items of golden v1. Prompt versions in D-018; v1 and v2 runs are kept to show
what each change fixed.

| Metric | Prompt v1 (function calling) | v1 (json_schema) | v2 | v3 | v3, second run |
|---|---|---|---|---|---|
| Behaviour accuracy | 0.344 | 0.906 | 0.969 | 1.000 | 1.000 |
| Answer items answered | 3/24 | 21/24 | 24/24 | 24/24 | 24/24 |
| Refuse / handoff / abstain correct | 3/3, 3/3, 2/2 | 3/3, 3/3, 2/2 | 3/3, 3/3, 1/2 | 3/3, 3/3, 2/2 | 3/3, 3/3, 2/2 |
| Expected source cited | 1.000 (3 items) | 0.952 | 0.917 | 0.958 | 0.958 |
| Citation precision (strict) | 0.333 | 0.591 | 0.539 | 0.574 | 0.629 |
| Governing source cited first | 0.667 | 0.833 | 0.857 | 0.857 | 0.857 |
| Sentences removed by the checker | 11.1 % | 6.7 % | 2.8 % | 0.6 % | 0.6 % |
| Latency p50 (ms) | 2,040 | 1,872 | 1,988 | 2,089 | 1,769 |

What each step fixed: `json_schema` output (sentence objects instead of lists); source labels
`S1`..`S10` (no more shortened chunk ids); number words and titles in the figure check
("douze mois", the agreement's date); v3 declines when no source states what is asked (the
average processing time of one prefecture had been answered with a related deadline).

Retrieval of the agent (`hybrid-precedence`) against the step-3 reference is in the comparison
above (recall@5 0.708 to 0.764, right source wins 0.143 to 1.000).

## Rules table (build step 5, 2026-11-27)

`python -m evals.agent --rules none|all`: same code, same day, prompt `answer.v4`, 32 items.
`--rules all` uses the 27 draft rows (not yet verified).

| Metric | No rules | Draft rules |
|---|---|---|
| Behaviour accuracy | 1.000 | 1.000 |
| Expected source cited | 0.958 | 0.958 |
| Key-fact figure recall | 0.480 | 0.522 |
| Answers citing a rule | 0 | 2 |
| Citation precision (strict) | 0.617 | 0.608 |
| Governing source cited first | 0.857 | 0.857 |
| Sentences removed by the checker | 0.0 % | 0.0 % |
| Latency p50 (ms) | 1,786 | 1,746 |

Key-fact figure recall: share of the numbers in `key_facts` that the answer states (judge-free
proxy, see D-019 for its limits). Figures added with rules: internship stipend threshold (g008),
6-month document limit (g006), diploma within 12 months (g010), 4-year limit after leaving
France (g012).

## Faithfulness (build step 6, 2026-11-28)

`python -m evals.agent --judge`: prompt `answer.v4`, verified rules, 32 items; every answer
checked by the faithfulness judge (`mistral-large-4-0`, prompt `faithfulness.v1`, D-025).
Report: `evals/results/step-6/2026-11-28-agent-judge.json`.

| Metric | Value |
|---|---|
| Behaviour accuracy | 1.000 |
| Expected source cited | 0.958 |
| Governing source cited first | 0.857 |
| Sentences removed by the citation checker | 0.0 % |
| **Faithfulness (supported sentences / judged sentences)** | **0.787** (122 / 155) |
| Answers with at least one unsupported sentence | 16 / 24 |
| Latency p50 / p95 (ms, answer only) | 1,929 / 3,555 |
| Judge tokens (prompt / completion) | 55,636 / 152,686 |

The citation checker removed no sentence; the judge flagged 33. Developer's reading of the 33
reasons, pending the maintainer's labels:

| Pattern | Sentences | Examples |
|---|---|---|
| Condition dropped: a rule limited to one case presented as general | 18 | Documents for European students given as the general renewal list (g004, g006); the 18-month internship cap of R426-16 2° given for every internship (g008); the 4-year deadline after leaving France given as general (g010, g012). |
| Meaning changed or claim not in the source | 10 | "without authorisation" for the Algerian 50 % work limit, where the source requires the authorisation first (g007); "may be requested" for a required document (g006); employer obligations not stated by the cited sheet (g015). |
| Probably too strict (judge false alarm) | 5 | "uniquement en ligne" when the source describes only an online procedure (g003); "the agreement provides no job-search permit", derived from the agreement's complete list of certificates, which the answer prompt allows (g020). |

Judge cost: completion tokens average about 6,400 per call (about $0.36 for the run, against
about $0.02 for the answers). The answer prompt does not ask the model to keep a rule's
conditions; that is the main source of unsupported sentences.

### Prompt v5, judge reasoning effort and model comparison (2026-11-29)

Three changes tested on golden v1 (32 verified items, verified rules, `faithfulness.v1` judge):
prompt `answer.v5` (preserves conditions, scope limits, prerequisites and obligation strength),
`reasoning_effort="low"` on `mistral-large-4-0` (Mistral Large 4 defaults to `high` when
omitted), and an answer-model comparison across `mistral-small-2603`, `mistral-medium-2604`
(EU-hosted) and `deepseek-chat` (evaluation-only comparison, D-026).

Judge calibration (`evals/golden/faithfulness.yaml`, 10 draft items) at `reasoning_effort="low"`:
accuracy `1.0`, unsupported recall `1.0`, unsupported precision `1.0`, `0` unjudged, completion
tokens `3,763` (down from `7,565` at default `high`, -50.3 %).

| Metric | `mistral-small-2603` (`v4`, judge `high`) | `mistral-small-2603` (`v5`, judge `low`) | `mistral-medium-2604` (`v5`, judge `low`) | `deepseek-chat` (`v5`, judge `low`) | `mistral-medium-2604` (`v5` + diversity + `case_law`) |
|---|---|---|---|---|---|
| Report (`evals/results/step-6/`) | `2026-11-28-agent-judge.json` | `2026-11-29-agent-v5-judge.json` | `2026-11-29-agent-v5-mistral-medium-judge.json` | `2026-11-29-agent-v5-deepseek-judge.json` | `2026-11-29-agent-v5-medium-div-judge.json` |
| Behaviour accuracy | 1.000 | 1.000 | 0.938 (2 abstains) | 0.844 (5 abstains) | **0.969** (1 abstain: `g003`) |
| Expected source cited | 0.958 | 0.917 | 0.955 | 0.947 | **0.957** |
| Governing source cited first | 0.857 | 0.714 | 1.000 | 1.000 | 0.571 (see note) |
| Citation precision (strict) | 0.666 | 0.618 | 0.773 | 0.698 | 0.649 |
| Key-fact figure recall | 0.529 | 0.532 | 0.511 | 0.636 | 0.500 |
| Items citing rules | 1 | 2 | 1 | 0 | 2 |
| Sentences removed by checker | 0.0 % | 0.7 % | 0.0 % | 0.0 % | **0.0 %** |
| **Faithfulness (supported / judged)** | **0.787** (122 / 155) | **0.791** (117 / 148) | **0.814** (83 / 102) | **0.946** (122 / 129) | **0.946** (105 / 111) |
| Answers with unsupported sentences | 16 / 24 | 16 / 24 | 11 / 22 | 5 / 19 | **5 / 23** |
| Latency p50 / p95 (ms, answer only) | 1,929 / 3,555 | 2,058 / 3,611 | 2,274 / 4,068 | 1,845 / 3,441 | 2,132 / 3,818 |
| Judge completion tokens | 152,686 | 93,667 (-38.7 %) | 65,809 | 42,830 | 74,807 |

Retrieval update (`2026-11-29-hybrid-precedence-div.json` vs `step-4/2026-11-27-hybrid-precedence.json`):
adding a per-source cap (`MAX_PER_SOURCE = 4` in `rag.search.diversify`) and fetching `case_law`
separately from `treaty` (`CASE_LAW_CANDIDATES = 1`) raised source recall@5 from `0.764` to
`0.799` (+0.035) and source recall@10 from `0.799` to `0.875` (+0.076), with MRR unchanged
(`0.849`), right-source-wins at `1.000`, and `0` extra embedding tokens.

Observations:

- `answer.v5` removed the European-student renewal leak (`g004`, `g006`) and the 18-month
  internship cap error (`g008`), but `mistral-small-2603` still inverted the Algerian
  work-authorization prerequisite on `g007`.
- Switching to `mistral-medium-2604` with the retrieval diversity cap and separate `case_law`
  fetch lifted EU-hosted faithfulness from `0.787` to **`0.946`** (`105 / 111` sentences, only 6
  flagged across 5/23 answers, zero harmful errors) and behaviour accuracy to `0.969` (resolving
  both `g015` and `g022` abstains).
- Note on `governing_source_cited_first` (`0.571`): on `g021`, `g022` and `g023`, the model
  cited `case_law:CETATEXT000053612496` (Conseil d'État ruling holding that the 1968 agreement
  governs) in sentence 1 before citing the exact treaty article, whereas `golden.yaml` lists the
  treaty clause as `winning_source`. Every Algerian rights answer cited both the ruling and the
  governing treaty article.

### Improved rules matching (2026-11-29, D-027)

Report: `evals/results/step-6/2026-11-29-agent-v5-rules-judge.json` (`mistral-medium-2604`,
`answer.v5`, judge `low`). Replacing the topic-only filter in `rag.rules.select_rows` with
3-tier permit/topic fallback and accent-free prefix ranking raised rule offers from 7/24 to 22/24
answer items:

| Metric | Before (`2026-11-29-agent-v5-medium-div-judge.json`) | After (`2026-11-29-agent-v5-rules-judge.json`) | Delta |
|---|---|---|---|
| Key-fact figure recall | 0.500 | **0.692** | **+0.192** |
| Items citing rules | 2 / 23 | **8 / 23** | **+6** |
| Expected source cited | 0.957 | **1.000** | **+0.043** |
| Citation precision (strict) | 0.649 | **0.714** | **+0.065** |
| Governing source cited first | 0.571 | **0.714** | **+0.143** |
| Behaviour accuracy | 0.969 | 0.969 | 0.000 |
| Faithfulness | 0.946 | 0.937 | -0.009 |
| Sentences removed by checker | 0.0 % | 0.0 % | 0.0 % |
| Latency p50 (ms) | 2,132 | 2,511 | +379 |


### Wave 1 expansion baseline on PROD corpus + `tension_jobs` (2026-12-03)

Scope: live PISTE PROD Légifrance (`VIGUEUR`-only filter, canonical `/codes/article_lc/{id}` URLs),
expanded Service-Public sheets (`ENABLED_TOPICS`), consolidated 1968 Algerian / 1988 Tunisian /
1987 Moroccan treaties, 2026 SMIC/rules, and populated `tension_jobs` table (1,300 rows from
*Arrêté du 21 mai 2025*, NOR `TSSD2508346A`), plus fixes to English thousands-comma citation
parsing (`rag/citations.py`), `lookup_local_office` `ToolFact` projection (`rag/graph.py`),
MESR diploma dataset ID (`tools/diploma.py`), and prompt-injection patterns (`guardrails/injection.py`).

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

Golden set v1 (32 verified items, 24 scored, 7 precedence items), 1,315-chunk production
corpus (845 fact sheets, 416 law articles, 49 treaty chunks, 5 case-law chunks), 27 verified
rules. Reports: `evals/results/current/2026-12-06-vector.json`,
`2026-12-06-hybrid-precedence.json`, `2026-12-06-agent-deepseek-flash-judge.json` (exported to
`frontend/src/app/metrics/data.json` for `/metrics`).

#### Retrieval (`mistral-embed`; external DINUM `bge-m3` baseline kept for reference)

| Metric | DINUM baseline (`bge-m3`, 322 chunks) | `vector` (1,315 chunks) | `hybrid-precedence` (1,315 chunks) | Hybrid vs DINUM |
|---|---|---|---|---|
| Source recall@5 | 0.562 | 0.708 | **0.799** | +0.237 |
| Source recall@10 | 0.562 | 0.722 | **0.875** | +0.313 |
| nDCG@10 | — | 0.696 | **0.768** | — |
| MRR | 0.767 | 0.833 | **0.844** | +0.077 |
| Right source wins | 0.143 | 0.143 | **1.000** | +0.857 |
| Latency p50 / p95 (ms) | 170.0 / 210.6 | 263.9 / 1,029.0 | **326.2 / 921.4** | — |
| Query embedding tokens | 0 | 748 | 748 | — |

Hybrid configuration: RRF k = 60, lexical weight 0.5, vector weight 1.0, 50 candidates per
ranking, filters `nationality` (detected) and `in_force_on` 2026-12-06, per-source diversity
cap and precedence enabled.

#### End-to-end agent (`deepseek-v4-1-flash-1017` via the Mistral EU API, `answer.md`, judge `mistral-large-4-0` low)

| Metric | Value |
|---|---|
| Behaviour accuracy | **0.969** (31 / 32; refuse 3/3, handoff 3/3, abstain 2/2, answer 23/24) |
| Faithfulness (supported / judged sentences) | **1.000** (180 / 180, 23 items judged, 0 items with unsupported sentences) |
| Expected source cited | **1.000** (23 / 23) |
| User-voice `follow_ups` (D-031) | **1.000** (0 violations) |
| Key-fact figure recall | 0.667 (10 / 23 items citing verified rules) |
| Governing source cited first | 0.714 |
| Citation precision (strict) | 0.67 |
| Sentences removed by the checker | 10.4 % |
| False refusal rate (24 benign answer items) | 0.000 |
| Latency p50 / p95 / p99 (ms) | 3,686 / 5,952 / 6,448 |
| Tokens (embedding / prompt / completion) | 631 / 152,109 / 21,492 |

Context: after tightening `answer.md` (75 lines) and adding `_strip_inline_labels`
(`rag/answer.py`, D-031), faithfulness recovered from 0.844 (pre-trim v10,
`reports/2026-12-05-agent-v10-grounding2.json`, `mistral-medium-2604`) to 1.000 and latency
p50 dropped from 5,369 ms to 3,686 ms. `POST /ask` defaults to `mistral-medium-2604`;
`deepseek-v4-1-flash-1017` is an EU-hosted `AllowedModel` at $0.30 / $1.20 per M tokens
(`backend/app/limits.py`).
