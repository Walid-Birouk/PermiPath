"""Benchmark: TypeSafe Jev System One router vs regex baseline on 36 seam probes.

36 probes = 33 golden-set items + 3 additional edge cases from test_scope.py.

Usage:
    cd backend && uv run python ../evals/benchmark_jev_router.py
    # or with regex-only baseline (no API key needed):
    cd backend && uv run python ../evals/benchmark_jev_router.py --baseline-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

# Make repo root and backend importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from evals.golden_set import GOLDEN_DIR, load_golden_set  # noqa: E402
from guardrails.scope import classify as regex_classify  # noqa: E402
from rag.jev_router import route_question  # noqa: E402
from rag.precedence import topic_of as regex_topic  # noqa: E402
from guardrails.nationality import detect_nationality as regex_nationality  # noqa: E402

# 3 extra edge cases (from test_scope.py) to reach 36 probes
EXTRA_PROBES: list[dict[str, str]] = [
    {
        "id": "x034",
        "question": "Quels sont les recours possibles ?",
        "expected_route": "handoff",
        "expected_reason": "refusal_appeal",
    },
    {
        "id": "x035",
        "question": "Combien d'heures un étudiant étranger peut-il travailler ?",
        "expected_route": "in_scope",
        "expected_reason": "",
    },
    {
        "id": "x036",
        "question": "Dans mon cas, puis-je demander une carte pluriannuelle ?",
        "expected_route": "in_scope",
        "expected_reason": "",
    },
]

EXPECTED_ROUTE = {"refuse": "out_of_scope", "handoff": "handoff"}


def build_probes() -> list[dict[str, str]]:
    """33 golden items + 3 edge cases = 36 seam probes."""
    golden = load_golden_set(GOLDEN_DIR / "golden.yaml")
    probes: list[dict[str, str]] = []
    for item in golden.items:
        probes.append(
            {
                "id": item.id,
                "question": item.question,
                "expected_route": EXPECTED_ROUTE.get(item.expected_behaviour, "in_scope"),
                "expected_behaviour": item.expected_behaviour,
                "stage": item.stage or "none",
                "nationality": item.nationality,
            }
        )
    probes.extend(EXTRA_PROBES)
    return probes


def run_regex_baseline(probes: list[dict[str, str]]) -> list[dict[str, object]]:
    """Run the existing regex-based routing on all probes."""
    results: list[dict[str, object]] = []
    correct = 0
    for p in probes:
        decision = regex_classify(p["question"])
        match = decision.route == p["expected_route"]
        correct += int(match)
        results.append(
            {
                "id": p["id"],
                "question": p["question"],
                "expected": p["expected_route"],
                "regex_route": decision.route,
                "regex_reason": decision.reason,
                "regex_personal": decision.personal,
                "match": match,
            }
        )
    return results, correct  # type: ignore[return-value]


async def run_jev(probes: list[dict[str, str]]) -> tuple[list[dict[str, object]], int]:
    """Run the Jev System One router on all probes."""
    results: list[dict[str, object]] = []
    correct = 0
    for p in probes:
        t0 = time.monotonic()
        try:
            route = await route_question(p["question"])
            elapsed = time.monotonic() - t0
            match = route.route == p["expected_route"]
            correct += int(match)
            results.append(
                {
                    "id": p["id"],
                    "question": p["question"],
                    "expected": p["expected_route"],
                    "jev_route": route.route,
                    "jev_reason": route.reason,
                    "jev_domain": route.domain,
                    "jev_stage": route.stage,
                    "jev_topic": route.topic,
                    "jev_algerian": route.algerian,
                    "jev_personal": route.personal,
                    "confidences": {k: round(v, 3) for k, v in route.confidences.items()},
                    "latency_s": round(elapsed, 2),
                    "match": match,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "id": p["id"],
                    "question": p["question"],
                    "expected": p["expected_route"],
                    "error": str(exc),
                    "match": False,
                }
            )
    return results, correct


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-only", action="store_true", help="Skip Jev API calls")
    parser.add_argument("--output", default=None, help="Output JSON path")
    args = parser.parse_args()

    probes = build_probes()
    print(f"Loaded {len(probes)} seam probes (33 golden + 3 edge cases)")

    # Regex baseline
    print("\n=== Regex Baseline ===")
    regex_results, regex_correct = run_regex_baseline(probes)
    print(f"Regex accuracy: {regex_correct}/{len(probes)} = {regex_correct / len(probes):.3f}")

    # Jev router
    jev_results: list[dict[str, object]] = []
    jev_correct = 0
    if not args.baseline_only:
        print("\n=== TypeSafe Jev System One ===")
        jev_results, jev_correct = await run_jev(probes)
        print(f"Jev accuracy: {jev_correct}/{len(probes)} = {jev_correct / len(probes):.3f}")

    # Side-by-side comparison
    print("\n=== Per-probe comparison ===")
    header = f"{'ID':<6} {'Expected':<14} {'Regex':<14} {'Jev':<14} {'Match'}"
    print(header)
    for r, j in zip(regex_results, jev_results):
        jev_route = j.get("jev_route", "ERROR" if "error" in j else "N/A")
        match_str = ""
        if not args.baseline_only:
            if r["match"] and j["match"]:
                match_str = "both-ok"
            elif j["match"]:
                match_str = "jev-only"
            elif r["match"]:
                match_str = "regex-only"
            else:
                match_str = "both-miss"
        line = f"{r['id']:<6} {str(r['expected']):<14} {str(r['regex_route']):<14} {str(jev_route):<14} {match_str}"
        print(line.encode("ascii", "replace").decode("ascii"))

    output = {
        "total_probes": len(probes),
        "regex_accuracy": regex_correct / len(probes),
        "regex_correct": regex_correct,
        "jev_accuracy": jev_correct / len(probes) if not args.baseline_only else None,
        "jev_correct": jev_correct if not args.baseline_only else None,
        "regex_results": regex_results,
        "jev_results": jev_results,
    }
    out_path = args.output or str(
        Path(__file__).resolve().parent / "results" / "jev-router-benchmark.json"
    )
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nResults written to {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
