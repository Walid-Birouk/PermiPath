import json
from pathlib import Path

from evals import REPO_ROOT
from evals.export_metrics import (
    CHUNKS_FALLBACK_REPORT,
    EXPORT_SCHEMA,
    RESULTS_DIR,
    Milestone,
    build_snapshot,
    load_retrieval,
)
from evals.golden_set import load_golden_set, set_path
from ingestion.rules import load_rules_file


def test_export_metrics_builds_valid_snapshot_from_archived_reports() -> None:
    snapshot = build_snapshot()
    assert snapshot["schema"] == EXPORT_SCHEMA
    assert snapshot["golden_set"] == {"name": "golden_v3", "version": 3, "verified_items": 56}

    # Corpus: chunks resolved from the reports (never null while the vector baseline report is
    # in current/), counts derived from sources/rules.yaml and the golden sets themselves.
    corpus = snapshot["corpus"]
    assert corpus["chunks"] is not None and corpus["chunks"] > 0
    assert corpus["verified_rules"] == sum(
        1
        for r in load_rules_file().rules
        if r.verified_by is not None and r.verified_at is not None
    )
    v1, v2, v3 = (
        load_golden_set(set_path("golden")),
        load_golden_set(set_path("golden_v2")),
        load_golden_set(set_path("golden_v3")),
    )
    assert corpus["v1_verified_items"] == sum(1 for i in v1.items if i.verified)
    assert corpus["v2_verified_items"] == sum(1 for i in v2.items if i.verified)
    assert corpus["v3_verified_items"] == sum(1 for i in v3.items if i.verified)

    # Retrieval: the production hybrid run on the live golden_v3 set.
    assert len(snapshot["retrieval"]) == 1
    ret = snapshot["retrieval"][0]
    assert ret["production"] is True
    assert ret["items"] == 56
    assert 0.0 < (ret["recall_at_10"] or 0.0) <= 1.0
    assert ret["by_category"] is not None and "expanded_immigration" in ret["by_category"]
    # The hybrid-precedence report has no embedded chunk count: it falls back to the
    # sibling vector baseline report instead of exporting null.
    assert ret["chunks"] is not None and ret["chunks"] > 0

    # Agent: the golden_v3 production run is the active milestone (deepseek-flash + Jev +
    # Regime Packs + two-tier entailment, judged by mistral-large-4-0); older runs stay references.
    assert len(snapshot["agent"]) >= 2
    v3_agent = next(a for a in snapshot["agent"] if a["id"] == "v3-agent-prod")
    assert v3_agent["production"] is True
    assert v3_agent["model"] == "deepseek-flash"
    assert v3_agent["judge_model"] == "mistral-large-4-0"
    assert v3_agent["items"] == 56
    assert v3_agent["behaviour_accuracy"] is not None and v3_agent["behaviour_accuracy"] >= 0.9
    assert v3_agent["faithfulness"] is not None and v3_agent["faithfulness"] >= 0.9
    v3_prev = next(a for a in snapshot["agent"] if a["id"] == "v3-agent-jev-polished")
    assert v3_prev["production"] is False
    v2_agent = next((a for a in snapshot["agent"] if a["id"] == "v2-agent-current"), None)
    if v2_agent is not None:
        assert v2_agent["production"] is False
        assert v2_agent["behaviour_accuracy"] is not None and v2_agent["behaviour_accuracy"] >= 0.9
    v1_agent = next(a for a in snapshot["agent"] if a["id"] == "v1-agent-current")
    assert v1_agent["production"] is False
    assert v1_agent["faithfulness"] is not None and v1_agent["faithfulness"] >= 0.9


def test_export_resolves_per_run_chunks_with_vector_fallback(tmp_path: Path) -> None:
    (tmp_path / "current").mkdir()
    summary = {
        "items": 2,
        "items_scored": 2,
        "recall@5": 1.0,
        "recall@10": 1.0,
        "mrr": 1.0,
        "right_source_wins": 1.0,
        "latency_ms_p50": 10,
        "latency_ms_p95": 20,
    }
    (tmp_path / CHUNKS_FALLBACK_REPORT).write_text(
        json.dumps({"pipeline": {"chunks": 1511}}), encoding="utf-8"
    )
    report = tmp_path / "current" / "hybrid.json"
    report.write_text(
        json.dumps(
            {"created_at": "2026-12-06", "summary": summary, "pipeline": {"name": "hybrid"}}
        ),
        encoding="utf-8",
    )
    milestone = Milestone(
        id="test-hybrid",
        step="Production",
        label_fr="test",
        label_en="test",
        report="current/hybrid.json",
    )
    # No chunk count anywhere in the report: falls back to the sibling vector baseline.
    run = load_retrieval(milestone, tmp_path)
    assert run["chunks"] == 1511
    # The report's own count wins, wherever it is stored.
    for section, chunks in (
        ("corpus", 42),
        ("index", 43),
        ("pipeline", 44),
    ):
        report.write_text(
            json.dumps(
                {
                    "created_at": "2026-12-06",
                    "summary": summary,
                    section: {"chunks": chunks},
                }
            ),
            encoding="utf-8",
        )
        assert load_retrieval(milestone, tmp_path)["chunks"] == chunks


def test_export_skips_milestones_with_missing_reports(tmp_path: Path) -> None:
    snapshot = build_snapshot(
        results_dir=RESULTS_DIR,
        retrieval_milestones=(),
        agent_milestones=(),
    )
    assert snapshot["retrieval"] == [] and snapshot["agent"] == []
    assert (REPO_ROOT / "evals" / "results" / "current").is_dir()
    # Corpus counts are derived from checked-in sources, so they survive an empty run list;
    # chunks still resolve from the vector baseline report in current/.
    corpus = snapshot["corpus"]
    assert corpus["verified_rules"] > 0
    assert corpus["v1_verified_items"] > 0
    assert corpus["v2_verified_items"] > 0
    assert corpus["v3_verified_items"] > 0
    assert corpus["chunks"] is not None and corpus["chunks"] > 0
