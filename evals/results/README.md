# Evaluation results (tracked)

Milestone reports kept as reference points for `evals.compare` and for the public `/metrics`
page. `reports/` holds working runs and is git-ignored; a run is copied here when it closes a
milestone. Superseded experiment and smoke runs are removed and recoverable from git history
(precedent: D-032, 2026-12-06).

`evals/export_metrics.py` reads exactly the files below to build
`frontend/src/app/metrics/data.json`:

| File | Milestone |
|---|---|
| `current/2026-12-09-v3-hybrid-precedence.json` | Production retrieval (hybrid FTS + vector + precedence) on golden_v3, 56 items |
| `current/2026-12-09-v3-polished.json` | Production end-to-end agent (deepseek-flash + Jev triage) on golden_v3, 56 items |
| `current/2026-12-06-v2-agent-judge.json` | Reference: end-to-end agent on golden_v2, 50 items |
| `current/2026-12-06-agent-deepseek-flash-judge.json` | Reference: agent on golden v1, 33 items |
| `current/2026-12-08-vector.json` | Corpus chunk-count source for the export (1,511 chunks) |

Compare a new run against a current reference:

    uv run --project backend python -m evals.compare evals/results/current/2026-12-09-v3-hybrid-precedence.json \
        reports/<date>-<pipeline>.json --append docs/eval-results.md
