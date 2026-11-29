from evals.export_metrics import EXPORT_SCHEMA, build_snapshot


def test_export_metrics_builds_valid_snapshot_from_archived_reports() -> None:
    snapshot = build_snapshot()
    assert snapshot["schema"] == EXPORT_SCHEMA
    assert len(snapshot["retrieval"]) >= 4
    assert len(snapshot["agent"]) >= 4
    latest_ret = snapshot["retrieval"][-1]
    assert latest_ret["production"] is True
    assert latest_ret["recall_at_10"] >= snapshot["retrieval"][0]["recall_at_10"]
    assert latest_ret["right_source_wins"] == 1.0
    latest_agent = snapshot["agent"][-1]
    assert latest_agent["production"] is True
    assert latest_agent["faithfulness"] >= snapshot["agent"][0]["faithfulness"]
