# Evaluation results (tracked)

Reports kept as reference points for later comparisons (`evals.compare`) and for the public
metrics page. `reports/` holds working runs and is git-ignored; a run is copied here when it
closes a milestone.

| Folder | Golden set | Index | Content |
|---|---|---|---|
| `current/` | v1 (33 items) + v2 (50 items) | 1,315 chunks, 53 verified rules | Current-corpus benchmarks (2026-12-06): v1 `vector`, `hybrid-precedence`, `agent-deepseek-flash-judge`; v2 `v2-hybrid-precedence` (production retrieval) and `v2-agent-judge` (end to end, `deepseek-v4-1-flash-1017`, judge `mistral-large-4-0`). The v2 runs feed the public `/metrics` page via `evals.export_metrics`. |

The 2026-11-27..29 `step-3`..`step-6` experiment reports were removed on 2026-12-06 (D-032) as
stale; recover them from git history. Compare a later run against a current reference:

    uv run --project backend python -m evals.compare evals/results/current/2026-12-06-v2-hybrid-precedence.json \
        reports/<date>-<pipeline>.json --append docs/eval-results.md
