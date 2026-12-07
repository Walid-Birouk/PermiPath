"""Runs a golden set through a retriever and writes a JSON report.

    uv run --project backend python -m evals.run_evals --set golden --pipeline vector \\
        [--depth 20] [--include-drafts] [--out reports/YYYY-MM-DD-vector.json]
    uv run --project backend --group baseline python -m evals.run_evals --pipeline baseline-sp

Pipelines: `vector` (the index of build step 2, `evals.retrievers`), `baseline-sp` (the
pre-vectorised service-public dataset, `evals.baseline`; run `python -m evals.baseline fetch`
first) and `bge-m3-index` (the index's chunks embedded locally with bge-m3,
`evals.model_comparison`; the last two need `--group baseline`).

Scope (build step 3): retrieval only. Items expecting an answer and listing `must_cite` are
scored for source recall@k, reciprocal rank and, when `winning_source` is set, whether the
governing source wins. Every item records its top similarity score, the reference data for the
abstain threshold of build step 4. Answer-level metrics (correctness, faithfulness, citation
accuracy, refusal/abstain accuracy) need generated answers and are listed as not measured.

Only verified items run unless `--include-drafts` is given; draft results are flagged in the
report. Exit codes: 0 success, 1 run failure, 2 configuration or empty set.
"""

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evals import REPO_ROOT
from evals.golden_set import GoldenItem, GoldenSet, load_golden_set, set_path, split_ref
from evals.metrics import (
    bootstrap_ci,
    first_rank,
    mean_of,
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank,
    right_source_wins,
    source_ranking,
)
from evals.retrievers import Retriever
from rag.embeddings import EmbeddingError

REPORT_SCHEMA = 1
KS = (5, 10)
DEFAULT_DEPTH = 20
RANKING_KEPT = 10
NOT_MEASURED = (
    "answer_correctness",
    "faithfulness",
    "citation_accuracy",
    "refusal_abstain_accuracy",
)
"""Need generated answers (build step 4)."""

EXIT_OK, EXIT_RUN_ERROR, EXIT_CONFIG_ERROR = 0, 1, 2


def score_item(
    item: GoldenItem,
    retriever: Retriever,
    depth: int,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    started = clock()
    retrieval = retriever.retrieve(item.question, depth)
    latency_ms = (clock() - started) * 1000
    ranking = source_ranking(retrieval.hits)
    expected_all = [ref for ref in item.must_cite if split_ref(ref)[0] != "tool"]
    scored = item.expected_behaviour == "answer" and bool(expected_all)
    expected = list(expected_all) if scored else []
    result: dict[str, Any] = {
        "id": item.id,
        "verified": item.verified,
        "expected_behaviour": item.expected_behaviour,
        "category": item.category,
        "domain": item.domain,
        "regime": item.effective_regime,
        "nationality": item.nationality,
        "lang": item.lang,
        "scored": scored,
        "must_cite": list(item.must_cite),
        "winning_source": item.winning_source,
        "ranking": ranking[:RANKING_KEPT],
        "top_score": retrieval.hits[0].score if retrieval.hits else None,
        "first_rank": first_rank(ranking, expected) if scored else None,
        "reciprocal_rank": reciprocal_rank(ranking, expected),
        "right_source_wins": right_source_wins(
            ranking, expected, item.winning_source if scored else None
        ),
        "latency_ms": round(latency_ms, 1),
        "embedding_tokens": retrieval.embedding_tokens,
        "chunk_ranking": [h.chunk_id for h in retrieval.hits[:RANKING_KEPT]],
        "pool_recall@20": recall_at_k(
            source_ranking(retrieval.pool_hits or []), expected, 20
        )
        if (scored and retrieval.pool_hits is not None)
        else None,
        "pool_recall@all": recall_at_k(
            source_ranking(retrieval.pool_hits or []),
            expected,
            max(1, len(retrieval.pool_hits or [])),
        )
        if (scored and retrieval.pool_hits is not None)
        else None,
    }
    for k in KS:
        result[f"recall@{k}"] = recall_at_k(ranking, expected, k)
    if depth >= 20:
        result["recall@20"] = recall_at_k(ranking, expected, 20) if scored else None
    if depth >= 50:
        result["recall@50"] = recall_at_k(ranking, expected, 50)
    result["ndcg@10"] = ndcg_at_k(ranking, expected, 10)
    return result


def _slice_summary(items: Sequence[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(str(item.get(key, "unknown")), []).append(item)
    return {
        name: {
            "items": len(group),
            "items_scored": sum(1 for i in group if i["scored"]),
            "recall@5": mean_of(i["recall@5"] for i in group),
            "recall@10": mean_of(i["recall@10"] for i in group),
            "ndcg@10": mean_of(i.get("ndcg@10") for i in group),
            "mrr": mean_of(i["reciprocal_rank"] for i in group),
            "right_source_wins": mean_of(i["right_source_wins"] for i in group),
        }
        for name, group in sorted(groups.items())
    }


def summarise(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    latencies = [float(i["latency_ms"]) for i in items]
    summary: dict[str, Any] = {
        "items": len(items),
        "items_scored": sum(1 for i in items if i["scored"]),
        "precedence_items": sum(1 for i in items if i["right_source_wins"] is not None),
    }
    for k in KS:
        summary[f"recall@{k}"] = mean_of(i[f"recall@{k}"] for i in items)
    if any("recall@50" in i for i in items):
        summary["recall@50"] = mean_of(i.get("recall@50") for i in items)
    if any("recall@20" in i for i in items):
        summary["recall@20"] = mean_of(i.get("recall@20") for i in items)
    if any(i.get("pool_recall@20") is not None for i in items):
        summary["pool_recall@20"] = mean_of(i.get("pool_recall@20") for i in items)
    if any(i.get("pool_recall@all") is not None for i in items):
        summary["pool_recall@all"] = mean_of(i.get("pool_recall@all") for i in items)
    summary["ndcg@10"] = mean_of(i.get("ndcg@10") for i in items)
    summary["mrr"] = mean_of(i["reciprocal_rank"] for i in items)
    summary["right_source_wins"] = mean_of(i["right_source_wins"] for i in items)
    summary["by_category"] = _slice_summary(items, "category")
    summary["by_regime"] = _slice_summary(items, "regime")
    summary["confidence_95"] = {
        "recall@5": bootstrap_ci(i["recall@5"] for i in items),
        "recall@10": bootstrap_ci(i["recall@10"] for i in items),
        "ndcg@10": bootstrap_ci(i.get("ndcg@10") for i in items),
        "mrr": bootstrap_ci(i["reciprocal_rank"] for i in items),
        "right_source_wins": bootstrap_ci(i["right_source_wins"] for i in items),
    }
    summary["latency_ms_p50"] = percentile(latencies, 50)
    summary["latency_ms_p95"] = percentile(latencies, 95)
    summary["latency_ms_p99"] = percentile(latencies, 99)
    summary["embedding_tokens"] = sum(int(i["embedding_tokens"]) for i in items)
    summary["not_measured"] = list(NOT_MEASURED)
    return summary


def run(
    golden: GoldenSet,
    set_name: str,
    retriever: Retriever,
    depth: int = DEFAULT_DEPTH,
    include_drafts: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    selected = [i for i in golden.items if include_drafts or i.verified]
    items = [score_item(item, retriever, depth) for item in selected]
    return {
        "schema": REPORT_SCHEMA,
        "created_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "set": {
            "name": set_name,
            "version": golden.version,
            "items": len(selected),
            "verified": sum(1 for i in selected if i.verified),
            "includes_drafts": any(not i.verified for i in selected),
        },
        "pipeline": {**retriever.describe(), "depth": depth, "ks": list(KS)},
        "summary": summarise(items),
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        golden = load_golden_set(set_path(args.set))
    except (OSError, ValidationError) as exc:
        print(f"Config error: golden set {args.set}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if not any(args.include_drafts or i.verified for i in golden.items):
        print(
            f"Config error: no verified item in set {args.set} (use --include-drafts to run "
            "draft items)",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR

    out = args.out or _default_out(args.pipeline)
    try:
        with ExitStack() as stack:
            retriever = _retriever(args.pipeline, stack)
            report = run(golden, args.set, retriever, args.depth, args.include_drafts)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except EmbeddingError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return EXIT_RUN_ERROR
    out.parent.mkdir(parents=True, exist_ok=True)
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    out.write_text(report_text, encoding="utf-8", newline="\n")  # LF on every OS
    _print_summary(report, out)
    return EXIT_OK


class ConfigError(Exception):
    pass


def _retriever(pipeline: str, stack: ExitStack) -> Retriever:
    """Builds the retriever; resources are closed by `stack`."""
    if pipeline == "baseline-sp":
        from evals.baseline import (
            SNAPSHOT_PATH,
            BaselineRetriever,
            SentenceTransformerEncoder,
            load_snapshot,
        )

        if not SNAPSHOT_PATH.exists():
            raise ConfigError(f"no snapshot at {SNAPSHOT_PATH}; run python -m evals.baseline fetch")
        try:
            encoder = SentenceTransformerEncoder()
        except ImportError as exc:
            raise ConfigError(f"{exc}; run with --group baseline") from exc
        return BaselineRetriever(load_snapshot(SNAPSHOT_PATH), encoder)

    from app.config import get_settings
    from db.session import make_engine

    settings = get_settings()
    if pipeline == "bge-m3-index":
        from evals.baseline import SentenceTransformerEncoder
        from evals.model_comparison import IndexModelRetriever

        try:
            local_encoder = SentenceTransformerEncoder()
        except ImportError as exc:
            raise ConfigError(f"{exc}; run with --group baseline") from exc
        local_engine = make_engine(settings.database_url)
        stack.callback(local_engine.dispose)
        return IndexModelRetriever.from_database(local_engine, local_encoder)

    from evals.retrievers import VectorRetriever
    from rag.embeddings import MistralEmbedder

    if settings.mistral_api_key is None:
        raise ConfigError("MISTRAL_API_KEY is not set in .env")
    engine = make_engine(settings.database_url)
    stack.callback(engine.dispose)
    embedder = stack.enter_context(MistralEmbedder(settings.mistral_api_key.get_secret_value()))
    if pipeline in ("hybrid", "hybrid-precedence"):
        from evals.retrievers import HybridEvalRetriever
        from rag.retrieval import HybridRetriever

        return HybridEvalRetriever(
            HybridRetriever(engine, embedder),
            datetime.now(UTC).date(),
            precedence=pipeline == "hybrid-precedence",
        )
    return VectorRetriever(engine, embedder)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evals.run_evals")
    parser.add_argument("--set", default="golden", help="golden set name (evals/golden/NAME.yaml)")
    parser.add_argument(
        "--pipeline",
        choices=("vector", "hybrid", "hybrid-precedence", "baseline-sp", "bge-m3-index"),
        default="vector",
    )
    parser.add_argument("--depth", type=int, default=DEFAULT_DEPTH, help="chunks retrieved")
    parser.add_argument("--include-drafts", action="store_true", help="also run draft items")
    parser.add_argument("--out", type=Path, default=None, help="report path (JSON)")
    return parser


def _default_out(pipeline: str) -> Path:
    return REPO_ROOT / "reports" / f"{datetime.now(UTC).date().isoformat()}-{pipeline}.json"


def _print_summary(report: dict[str, Any], out: Path) -> None:
    summary = report["summary"]
    shown = ("items", "items_scored", "recall@5", "recall@10", "mrr", "right_source_wins")
    for key in (*shown, "latency_ms_p50", "embedding_tokens"):
        value = summary[key]
        print(f"{key:>18}: {value:.3f}" if isinstance(value, float) else f"{key:>18}: {value}")
    if report["set"]["includes_drafts"]:
        print("Note: the report includes draft (unverified) items.")
    print(f"Report: {out}")


if __name__ == "__main__":
    raise SystemExit(main())
