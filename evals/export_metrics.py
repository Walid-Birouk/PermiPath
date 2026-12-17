"""Export curated evaluation milestones from `evals/results/` for the public `/metrics` page.

    uv run --project backend python -m evals.export_metrics

Reads the archived JSON reports under `evals/results/` (never invents metrics) and writes a
compact, typed snapshot to `frontend/src/app/metrics/data.json` so the Next.js frontend can
render the progression statically without needing runtime access to `evals/`.
"""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals import REPO_ROOT
from evals.golden_set import load_golden_set, set_path
from ingestion.rules import load_rules_file

RESULTS_DIR = REPO_ROOT / "evals" / "results"
DEFAULT_OUT = REPO_ROOT / "frontend" / "src" / "app" / "metrics" / "data.json"
EXPORT_SCHEMA = "permipath.public-metrics.v1"
CHUNKS_FALLBACK_REPORT = "current/2026-12-08-vector.json"
"""Sibling report holding the corpus chunk count when a retrieval report does not embed it
(the hybrid-precedence report records its pipeline config only, not the corpus). Refreshed
after the Step B ingestion (D-037): 1,511 chunks."""


@dataclass(frozen=True)
class Milestone:
    id: str
    step: str
    label_fr: str
    label_en: str
    report: str
    production: bool = False
    eval_only: bool = False


RETRIEVAL_MILESTONES: tuple[Milestone, ...] = (
    Milestone(
        id="v3-hybrid-precedence-current",
        step="Production",
        label_fr=(
            "Hybride BM25 + vecteur + préséance + diversité (golden_v3 · 56 q. · 2 131 chunks)"
        ),
        label_en=(
            "Hybrid BM25 + vector + precedence + diversity (golden_v3 · 56 items · 2,131 chunks)"
        ),
        report="current/2026-12-17-v3-hybrid-precedence.json",
        production=True,
    ),
)

AGENT_MILESTONES: tuple[Milestone, ...] = (
    Milestone(
        id="v3-agent-prod",
        step="Production",
        label_fr=(
            "Agent production deepseek-flash + Jev + Regime Packs + entailment · golden_v3 56 q."
        ),
        label_en=(
            "Production agent, deepseek-flash + Jev + Regime Packs + entailment · golden_v3 56"
        ),
        report="current/2026-12-17-v3-prod-agent.json",
        production=True,
    ),
    Milestone(
        id="v3-agent-jev-polished",
        step="Reference",
        label_fr="Agent deepseek-flash + triage Jev (pré-packs/entailment) · golden_v3 56 q.",
        label_en="Agent, deepseek-flash + Jev triage (pre-packs/entailment) · golden_v3 56",
        report="current/2026-12-09-v3-polished.json",
    ),
    Milestone(
        id="v2-agent-current",
        step="Reference",
        label_fr="Agent bout en bout (answer.md · golden_v2 50 questions)",
        label_en="End-to-end agent (answer.md · golden_v2 50 items)",
        report="current/2026-12-06-v2-agent-judge.json",
    ),
    Milestone(
        id="v1-agent-current",
        step="Reference",
        label_fr="deepseek-v4-1-flash-1017 (API Mistral UE · answer.md · golden v1 33 questions)",
        label_en="deepseek-v4-1-flash-1017 (Mistral EU API · answer.md · golden v1 33 items)",
        report="current/2026-12-06-agent-deepseek-flash-judge.json",
    ),
)


def _round3(value: Any) -> float | None:
    return None if value is None else round(float(value), 3)


def _round1(value: Any) -> float | None:
    return None if value is None else round(float(value), 1)


def _report_chunks(data: dict[str, Any]) -> int | None:
    """Chunk count of the corpus a report ran on, wherever the report stores it."""
    for section in ("corpus", "index", "pipeline"):
        value = data.get(section, {}).get("chunks")
        if value is not None:
            return int(value)
    return None


def _fallback_chunks(results_dir: Path) -> int | None:
    """Chunks from the sibling vector baseline report (same corpus snapshot), so a retrieval
    run never exports `chunks: null` while the baseline report exists in `current/`."""
    try:
        data = json.loads((results_dir / CHUNKS_FALLBACK_REPORT).read_text(encoding="utf-8"))
    except OSError:
        return None
    return _report_chunks(data)


def load_retrieval(milestone: Milestone, results_dir: Path) -> dict[str, Any]:
    data = json.loads((results_dir / milestone.report).read_text(encoding="utf-8"))
    summary = data["summary"]
    chunks = _report_chunks(data)
    if chunks is None:
        chunks = _fallback_chunks(results_dir)
    return {
        "id": milestone.id,
        "step": milestone.step,
        "label_fr": milestone.label_fr,
        "label_en": milestone.label_en,
        "report": milestone.report,
        "date": str(data.get("created_at", ""))[:10],
        "production": milestone.production,
        "items": int(summary["items"]),
        "items_scored": int(summary["items_scored"]),
        "chunks": chunks,
        "recall_at_5": _round3(summary["recall@5"]),
        "recall_at_10": _round3(summary["recall@10"]),
        "mrr": _round3(summary["mrr"]),
        "right_source_wins": _round3(summary["right_source_wins"]),
        "latency_ms_p50": _round1(summary["latency_ms_p50"]),
        "latency_ms_p95": _round1(summary["latency_ms_p95"]),
        "by_category": summary.get("by_category"),
    }


def load_agent(milestone: Milestone, results_dir: Path) -> dict[str, Any]:
    data = json.loads((results_dir / milestone.report).read_text(encoding="utf-8"))
    summary = data["summary"]
    agent = data.get("agent", {})
    items = data.get("items", [])
    supported = sum(int(i.get("sentences_supported", 0)) for i in items)
    unsupported = sum(int(i.get("sentences_unsupported", 0)) for i in items)
    judge_tokens = summary.get("judge_tokens") or {}
    tokens = summary.get("tokens") or {}
    return {
        "id": milestone.id,
        "step": milestone.step,
        "label_fr": milestone.label_fr,
        "label_en": milestone.label_en,
        "report": milestone.report,
        "date": str(data.get("created_at", ""))[:10],
        "production": milestone.production,
        "eval_only": milestone.eval_only,
        "model": agent.get("answer_model"),
        "prompt": agent.get("prompt"),
        "judge_model": agent.get("judge_model"),
        "items": int(summary["items"]),
        "prompt_tokens": int(tokens.get("prompt_tokens", 0)),
        "completion_tokens": int(tokens.get("completion_tokens", 0)),
        "embedding_tokens": int(tokens.get("embedding_tokens", 0)),
        "behaviour_accuracy": _round3(summary["behaviour_accuracy"]),
        "expected_source_cited": _round3(summary["expected_source_cited"]),
        "citation_precision": _round3(summary["citation_precision"]),
        "key_fact_figure_recall": _round3(summary["key_fact_figure_recall"]),
        "follow_up_voice": _round3(summary.get("follow_up_voice")),
        "items_citing_rules": int(summary.get("items_citing_rules", 0)),
        "removed_sentence_rate": _round3(summary["removed_sentence_rate"]),
        "faithfulness": _round3(summary.get("faithfulness")),
        "sentences_supported": supported,
        "sentences_judged": supported + unsupported,
        "items_with_unsupported": len(summary.get("items_with_unsupported") or []),
        "items_judged": int(summary.get("items_judged", 0)),
        "latency_ms_p50": _round1(summary["latency_ms_p50"]),
        "latency_ms_p95": _round1(summary["latency_ms_p95"]),
        "judge_completion_tokens": int(judge_tokens.get("judge_completion_tokens", 0)),
        "by_category": summary.get("by_category"),
    }


def _existing(milestones: tuple[Milestone, ...], results_dir: Path) -> list[Milestone]:
    """Milestones whose report exists; missing ones are skipped (e.g. a run still pending)."""
    kept = []
    for m in milestones:
        if (results_dir / m.report).is_file():
            kept.append(m)
        else:
            print(f"warning: report not found, skipping milestone {m.id}: {m.report}")
    return kept


def _corpus(results_dir: Path, retrieval: list[dict[str, Any]]) -> dict[str, Any]:
    """Corpus-level counts, derived from the checked-in sources (no DB, no live API).

    `chunks` comes from the retrieval runs (each already falling back to the vector baseline
    report), `verified_rules` from `sources/rules.yaml`, and the verified-item counts from the
    golden sets themselves.
    """
    rules = load_rules_file()
    v1 = load_golden_set(set_path("golden"))
    v2 = load_golden_set(set_path("golden_v2"))
    v3 = load_golden_set(set_path("golden_v3"))
    chunks = next((run["chunks"] for run in retrieval if run["chunks"] is not None), None)
    if chunks is None:
        chunks = _fallback_chunks(results_dir)
    return {
        "chunks": chunks,
        "verified_rules": sum(
            1 for r in rules.rules if r.verified_by is not None and r.verified_at is not None
        ),
        "v1_verified_items": sum(1 for i in v1.items if i.verified),
        "v2_verified_items": sum(1 for i in v2.items if i.verified),
        "v3_verified_items": sum(1 for i in v3.items if i.verified),
    }


def build_snapshot(
    results_dir: Path = RESULTS_DIR,
    retrieval_milestones: tuple[Milestone, ...] = RETRIEVAL_MILESTONES,
    agent_milestones: tuple[Milestone, ...] = AGENT_MILESTONES,
) -> dict[str, Any]:
    retrieval = [
        load_retrieval(m, results_dir) for m in _existing(retrieval_milestones, results_dir)
    ]
    agent = [load_agent(m, results_dir) for m in _existing(agent_milestones, results_dir)]
    return {
        "schema": EXPORT_SCHEMA,
        "golden_set": {"name": "golden_v3", "version": 3, "verified_items": 56},
        "corpus": _corpus(results_dir, retrieval),
        "retrieval": retrieval,
        "agent": agent,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.export_metrics")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    snapshot = build_snapshot()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
    args.out.write_text(text, encoding="utf-8", newline="\n")
    n_ret, n_agent = len(snapshot["retrieval"]), len(snapshot["agent"])
    print(f"Exported {n_ret} retrieval and {n_agent} agent runs -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
