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

RESULTS_DIR = REPO_ROOT / "evals" / "results"
DEFAULT_OUT = REPO_ROOT / "frontend" / "src" / "app" / "metrics" / "data.json"
EXPORT_SCHEMA = "permipath.public-metrics.v1"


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
        id="baseline-sp",
        step="Step 3",
        label_fr="Baseline Service-Public pré-vectorisé (bge-m3)",
        label_en="Pre-vectorised Service-Public baseline (bge-m3)",
        report="step-3/2026-11-27-baseline-sp.json",
    ),
    Milestone(
        id="vector",
        step="Step 3",
        label_fr="Index PermiPath vectoriel (mistral-embed)",
        label_en="PermiPath vector index (mistral-embed)",
        report="step-3/2026-11-27-vector.json",
    ),
    Milestone(
        id="hybrid-precedence",
        step="Step 4",
        label_fr="Hybride FTS + vecteur + préséance algérienne",
        label_en="Hybrid FTS + vector + Algerian precedence",
        report="step-4/2026-11-27-hybrid-precedence.json",
    ),
    Milestone(
        id="hybrid-precedence-div",
        step="Step 6",
        label_fr="Hybride + préséance + plafond par source + jurisprudence",
        label_en="Hybrid + precedence + per-source cap + case law",
        report="step-6/2026-11-29-hybrid-precedence-div.json",
        production=True,
    ),
)

AGENT_MILESTONES: tuple[Milestone, ...] = (
    Milestone(
        id="small-v4-high",
        step="Step 6",
        label_fr="mistral-small-2603 (prompt v4, baseline jugée)",
        label_en="mistral-small-2603 (prompt v4, judged baseline)",
        report="step-6/2026-11-28-agent-judge.json",
    ),
    Milestone(
        id="small-v5-low",
        step="Step 6",
        label_fr="mistral-small-2603 (prompt v5, juge low)",
        label_en="mistral-small-2603 (prompt v5, judge low)",
        report="step-6/2026-11-29-agent-v5-judge.json",
    ),
    Milestone(
        id="deepseek-v5-low",
        step="Step 6",
        label_fr="deepseek-chat (prompt v5, comparaison hors prod)",
        label_en="deepseek-chat (prompt v5, eval-only comparison)",
        report="step-6/2026-11-29-agent-v5-deepseek-judge.json",
        eval_only=True,
    ),
    Milestone(
        id="medium-v5-div",
        step="Step 6",
        label_fr="mistral-medium-2604 (prompt v5 + diversité + jurisprudence)",
        label_en="mistral-medium-2604 (prompt v5 + diversity + case law)",
        report="step-6/2026-11-29-agent-v5-medium-div-judge.json",
    ),
    Milestone(
        id="medium-v5-rules",
        step="Step 6",
        label_fr="mistral-medium-2604 (prompt v5 + diversité + matching règles)",
        label_en="mistral-medium-2604 (prompt v5 + diversity + rules matching)",
        report="step-6/2026-11-29-agent-v5-rules-judge.json",
        production=True,
    ),
    Milestone(
        id="deepseek-flash-v7",
        step="Step 6",
        label_fr="deepseek-v4-1-flash-1017 (API Mistral UE, prompt v7)",
        label_en="deepseek-v4-1-flash-1017 (Mistral EU API, prompt v7)",
        report="step-6/2026-12-03-agent-v7-deepseek-flash-judge.json",
    ),
)


def _round3(value: Any) -> float | None:
    return None if value is None else round(float(value), 3)


def _round1(value: Any) -> float | None:
    return None if value is None else round(float(value), 1)


def load_retrieval(milestone: Milestone, results_dir: Path) -> dict[str, Any]:
    data = json.loads((results_dir / milestone.report).read_text(encoding="utf-8"))
    summary = data["summary"]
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
        "recall_at_5": _round3(summary["recall@5"]),
        "recall_at_10": _round3(summary["recall@10"]),
        "mrr": _round3(summary["mrr"]),
        "right_source_wins": _round3(summary["right_source_wins"]),
        "latency_ms_p50": _round1(summary["latency_ms_p50"]),
        "latency_ms_p95": _round1(summary["latency_ms_p95"]),
    }


def load_agent(milestone: Milestone, results_dir: Path) -> dict[str, Any]:
    data = json.loads((results_dir / milestone.report).read_text(encoding="utf-8"))
    summary = data["summary"]
    agent = data.get("agent", {})
    items = data.get("items", [])
    supported = sum(int(i.get("sentences_supported", 0)) for i in items)
    unsupported = sum(int(i.get("sentences_unsupported", 0)) for i in items)
    judge_tokens = summary.get("judge_tokens") or {}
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
    }


def build_snapshot(
    results_dir: Path = RESULTS_DIR,
    retrieval_milestones: tuple[Milestone, ...] = RETRIEVAL_MILESTONES,
    agent_milestones: tuple[Milestone, ...] = AGENT_MILESTONES,
) -> dict[str, Any]:
    retrieval = [load_retrieval(m, results_dir) for m in retrieval_milestones]
    agent = [load_agent(m, results_dir) for m in agent_milestones]
    return {
        "schema": EXPORT_SCHEMA,
        "golden_set": {"name": "golden", "version": 1, "verified_items": 32},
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
