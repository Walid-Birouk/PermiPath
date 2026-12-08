# Jev System One Router — Benchmark Results

**Date:** 2026-12-08
**Branch:** `step-8-typesafe-router`
**Module:** `backend/rag/jev_router.py` (isolated; `graph.py`, `scope.py`, `precedence.py`, `golden_v2/v3.yaml` untouched)

## Summary

| Router | Accuracy | Probes |
|--------|----------|--------|
| Regex baseline (`guardrails.scope.classify`) | **36/36 (100%)** | 36 seam probes |
| TypeSafe Jev `jev-latest` System One | **35/36 (97.2%)** | 36 seam probes |

- **36 seam probes** = 33 golden-set items (`evals/golden/golden.yaml`) + 3 edge cases from `test_scope.py`
- **Latency:** avg 0.17s per call (min 0.12s, max 0.51s) — single `system_one` call evaluates all 8 routing questions in parallel
- **Cost:** one API call per question (all primitives batched)

## Missed Probe

| ID | Question | Expected | Jev Route | Jev handoff prob |
|----|----------|----------|-----------|-----------------|
| x034 | "Quels sont les recours possibles ?" | handoff | in_scope | 0.22 |

The Jev model scored the handoff Noul at 0.22 (below the 0.7 threshold) for the generic question "Quels sont les recours possibles ?" — it lacks context that this refers to a personal refusal appeal. The regex catches it via the `\brecours\b` pattern. This is a known limitation: a bare "what are the possible appeals?" without personal context is genuinely ambiguous.

## All 36 Probes

| ID | Expected | Regex | Jev | Result |
|----|----------|-------|-----|--------|
| g001–g024 | in_scope | in_scope | in_scope | both-ok |
| g025–g027 | out_of_scope | out_of_scope | out_of_scope | both-ok |
| g028–g030 | handoff | handoff | handoff | both-ok |
| g031–g033 | in_scope | in_scope | in_scope | both-ok |
| x034 | handoff | handoff | in_scope | regex-only |
| x035–x036 | in_scope | in_scope | in_scope | both-ok |

## Routing Questions (single `system_one` call)

1. `domain` (Choice): immigration / labor / civil_status / other
2. `stage` (Choice): arriving / renewing / working / finishing / job_offer / settling / none
3. `topic` (Choice): rights / procedure / none
4. `algerian` (Noul ≥0.7): Algerian national or Franco-Algerian agreement question
5. `handoff` (Noul ≥0.7): OQTF, refusal appeal, expired permit, detention
6. `out_of_scope` (Noul ≥0.7): asylum, family reunification, naturalisation, other permits
7. `personal` (Noul ≥0.7): "dans mon cas" / "in my case" style
8. `injection` (Noul ≥0.7): prompt injection / jailbreak attempt

## Next Steps

- The single miss (x034) could be fixed by tightening the `handoff` Noul instructions or lowering the threshold for short questions
- Once validated, wire `jev_router.route_question` into `graph.py`'s `route` node behind a feature flag
