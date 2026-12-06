from pathlib import Path

from evals import REPO_ROOT
from evals.export_metrics import EXPORT_SCHEMA, RESULTS_DIR, build_snapshot


def test_export_metrics_builds_valid_snapshot_from_archived_reports() -> None:
    snapshot = build_snapshot()
    assert snapshot["schema"] == EXPORT_SCHEMA
    assert snapshot["golden_set"] == {"name": "golden_v2", "version": 2, "verified_items": 50}

    # Retrieval: the production hybrid run on the live golden_v2 set.
    assert len(snapshot["retrieval"]) == 1
    ret = snapshot["retrieval"][0]
    assert ret["production"] is True
    assert ret["items"] == 50
    assert 0.0 < (ret["recall_at_10"] or 0.0) <= 1.0
    assert ret["by_category"] is not None and "expanded_immigration" in ret["by_category"]

    # Agent: at least the golden v1 reference run; the golden_v2 production run joins as soon
    # as its report lands in evals/results/current/.
    assert len(snapshot["agent"]) >= 1
    v2_agent = next((a for a in snapshot["agent"] if a["id"] == "v2-agent-current"), None)
    if v2_agent is not None:
        assert v2_agent["production"] is True
        assert v2_agent["behaviour_accuracy"] is not None and v2_agent["behaviour_accuracy"] >= 0.9
    v1_agent = next(a for a in snapshot["agent"] if a["id"] == "v1-agent-current")
    assert v1_agent["production"] is False
    assert v1_agent["faithfulness"] is not None and v1_agent["faithfulness"] >= 0.9


def test_export_skips_milestones_with_missing_reports(tmp_path: Path) -> None:
    snapshot = build_snapshot(
        results_dir=RESULTS_DIR,
        retrieval_milestones=(),
        agent_milestones=(),
    )
    assert snapshot["retrieval"] == [] and snapshot["agent"] == []
    assert (REPO_ROOT / "evals" / "results" / "current").is_dir()
