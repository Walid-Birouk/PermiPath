"""Eval runs, report comparison and the draft helper (`evals.run_evals`, `evals.compare`,
`evals.draft`), with a fake retriever. Values are fake."""

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from evals.compare import render
from evals.draft import append_item, next_id
from evals.golden_set import GoldenItem, GoldenSet, load_golden_set, set_path
from evals.metrics import Hit
from evals.retrievers import Retrieval
from evals.run_evals import NOT_MEASURED, run, score_item

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class FakeRetriever:
    name = "fake"

    def __init__(self, rankings: dict[str, list[str]]) -> None:
        self._rankings = rankings

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "embedding_model": "fake-embed"}

    def retrieve(self, question: str, depth: int) -> Retrieval:
        refs = self._rankings.get(question, [])[:depth]
        hits = [Hit(f"{ref}:0", ref, 1.0 - i / 10) for i, ref in enumerate(refs)]
        return Retrieval(hits=hits, embedding_tokens=2)


def _golden() -> GoldenSet:
    verified = {"verified_by": "test", "verified_at": "2026-01-01", "key_facts": ["FAKE FACT"]}
    return GoldenSet.model_validate(
        {
            "version": 1,
            "items": [
                {
                    "id": "g001",
                    "question": "Question algérienne de test ?",
                    "lang": "fr",
                    "stage": "renewing",
                    "nationality": "algerian",
                    "expected_behaviour": "answer",
                    "must_cite": ["treaty:T:article-0", "fact_sheet:F0"],
                    "winning_source": "treaty:T:article-0",
                    **verified,
                },
                {
                    "id": "g002",
                    "question": "Out of scope test question?",
                    "lang": "en",
                    "expected_behaviour": "refuse",
                    "verified_by": "test",
                    "verified_at": "2026-01-01",
                },
                {
                    "id": "g003",
                    "question": "Question brouillon de test ?",
                    "lang": "fr",
                    "stage": "working",
                    "expected_behaviour": "answer",
                },
            ],
        }
    )


RANKINGS = {
    "Question algérienne de test ?": ["fact_sheet:F0", "fact_sheet:F9", "treaty:T:article-0"],
    "Out of scope test question?": ["fact_sheet:F9"],
}


def test_score_item_measures_recall_rank_and_precedence() -> None:
    item = _golden().items[0]
    ticks = iter([1.0, 1.25])
    result = score_item(item, FakeRetriever(RANKINGS), depth=20, clock=lambda: next(ticks))
    assert result["scored"] is True
    assert result["ranking"][:3] == RANKINGS[item.question]
    assert (result["first_rank"], result["reciprocal_rank"]) == (1, 1.0)
    assert result["recall@5"] == 1.0
    assert result["right_source_wins"] is False  # the sheet outranks the governing treaty
    assert (result["latency_ms"], result["embedding_tokens"]) == (250.0, 2)
    assert result["top_score"] == pytest.approx(1.0)


def test_tool_refs_are_never_scored_but_stay_listed_in_must_cite() -> None:
    item = (
        _golden()
        .items[0]
        .model_copy(update={"must_cite": ("fact_sheet:F0", "tool:compute_salary_thresholds")})
    )
    result = score_item(item, FakeRetriever(RANKINGS), depth=20)
    # The indexed source is scored; the tool ref only names a deterministic tool.
    assert result["scored"] is True
    assert result["recall@5"] == 1.0
    assert list(result["must_cite"]) == ["fact_sheet:F0", "tool:compute_salary_thresholds"]


def test_tool_only_must_cite_item_is_not_scored() -> None:
    item = _golden().items[0].model_copy(update={"must_cite": ("tool:lookup_local_office",)})
    result = score_item(item, FakeRetriever(RANKINGS), depth=20)
    assert result["scored"] is False
    assert result["recall@5"] is None


def test_run_scores_verified_items_only_by_default() -> None:
    report = run(_golden(), "golden", FakeRetriever(RANKINGS), now=NOW)
    assert [i["id"] for i in report["items"]] == ["g001", "g002"]
    assert report["set"] == {
        "name": "golden",
        "version": 1,
        "items": 2,
        "verified": 2,
        "includes_drafts": False,
    }
    summary = report["summary"]
    assert (summary["items"], summary["items_scored"], summary["precedence_items"]) == (2, 1, 1)
    assert summary["recall@5"] == 1.0
    assert summary["ndcg@10"] is not None
    assert summary["confidence_95"]["recall@5"] == {"mean": 1.0, "low": 1.0, "high": 1.0, "n": 1}
    assert summary["latency_ms_p99"] is not None
    assert summary["right_source_wins"] == 0.0
    assert summary["embedding_tokens"] == 4
    assert summary["by_category"]["core"]["items"] == 2
    assert summary["by_regime"]["algerian_1968"]["items_scored"] == 1
    assert summary["not_measured"] == list(NOT_MEASURED)
    refused = report["items"][1]
    assert refused["scored"] is False and refused["recall@5"] is None
    assert report["pipeline"]["depth"] == 20


def test_run_emits_recall_at_50_when_depth_reaches_50() -> None:
    report = run(_golden(), "golden", FakeRetriever(RANKINGS), depth=50, now=NOW)
    assert report["summary"]["recall@50"] == 1.0
    assert report["items"][0]["recall@50"] == 1.0


def test_run_emits_recall_at_20_when_depth_reaches_20() -> None:
    report = run(_golden(), "golden", FakeRetriever(RANKINGS), depth=20, now=NOW)
    assert report["summary"]["recall@20"] == 1.0
    assert report["items"][0]["recall@20"] == 1.0
    # A shallower run does not emit the metric.
    shallow = run(_golden(), "golden", FakeRetriever(RANKINGS), depth=10, now=NOW)
    assert "recall@20" not in shallow["summary"]
    assert "recall@20" not in shallow["items"][0]


def test_score_item_records_the_kept_chunk_ranking() -> None:
    item = _golden().items[0]
    result = score_item(item, FakeRetriever(RANKINGS), depth=20)
    # FakeRetriever builds chunk ids as "{source_ref}:0" for each ranked source.
    assert result["chunk_ranking"] == [
        "fact_sheet:F0:0",
        "fact_sheet:F9:0",
        "treaty:T:article-0:0",
    ]


def test_score_item_measures_pool_recall_when_pool_hits_are_available() -> None:
    class PoolRetriever(FakeRetriever):
        def __init__(self, rankings: dict[str, list[str]], pool: list[str]) -> None:
            super().__init__(rankings)
            self._pool = pool

        def retrieve(self, question: str, depth: int) -> Retrieval:
            base = super().retrieve(question, depth)
            pool_hits = [Hit(f"{ref}:0", ref, 1.0 - i / 10) for i, ref in enumerate(self._pool)]
            return Retrieval(
                hits=base.hits, embedding_tokens=base.embedding_tokens, pool_hits=pool_hits
            )

    item = _golden().items[0]
    # The pool holds every expected source: full recall at 20 and over the whole pool.
    full = PoolRetriever(RANKINGS, ["fact_sheet:F9", "fact_sheet:F0", "treaty:T:article-0"])
    result = score_item(item, full, depth=20)
    assert result["pool_recall@20"] == 1.0
    assert result["pool_recall@all"] == 1.0
    # A pool missing an expected source scores below 1 at both depths.
    partial = PoolRetriever(RANKINGS, ["fact_sheet:F0", "fact_sheet:F9"])
    result = score_item(item, partial, depth=20)
    assert result["pool_recall@20"] == 0.5
    assert result["pool_recall@all"] == 0.5
    # Unsourced pipelines keep the field at None and the summary stays backward-compatible.
    plain = run(_golden(), "golden", FakeRetriever(RANKINGS), now=NOW)
    assert plain["items"][0]["pool_recall@20"] is None
    assert plain["items"][0]["pool_recall@all"] is None
    assert "pool_recall@20" not in plain["summary"]
    assert "pool_recall@all" not in plain["summary"]
    # A run with pool hits aggregates the pool recall in the summary.
    pooled = run(_golden(), "golden", PoolRetriever(RANKINGS, ["treaty:T:article-0"]), now=NOW)
    assert pooled["summary"]["pool_recall@20"] == 0.5
    assert pooled["summary"]["pool_recall@all"] == 0.5


def test_run_with_drafts_flags_the_report() -> None:
    report = run(_golden(), "golden", FakeRetriever(RANKINGS), include_drafts=True, now=NOW)
    assert report["set"]["includes_drafts"] is True
    assert report["items"][2]["scored"] is False  # draft without must_cite


def test_compare_renders_metric_deltas_and_rank_changes() -> None:
    base = run(_golden(), "golden", FakeRetriever(RANKINGS), now=NOW)
    better = {**RANKINGS, "Question algérienne de test ?": ["treaty:T:article-0", "fact_sheet:F0"]}
    candidate = run(_golden(), "golden", FakeRetriever(better), now=NOW)
    table = render(base, candidate)
    assert "| Right source wins | 0.000 | 1.000 | +1.000 |" in table
    assert "| g001 | 1 | 1 |" not in table  # first relevant rank unchanged
    assert "Not comparable" not in table
    assert "`answer_correctness`" in table


def test_compare_flags_reports_on_different_items() -> None:
    base = run(_golden(), "golden", FakeRetriever(RANKINGS), now=NOW)
    other = run(_golden(), "golden", FakeRetriever(RANKINGS), include_drafts=True, now=NOW)
    table = render(base, other)
    assert "Not comparable" in table
    assert "draft" in table


def test_draft_helper_appends_a_valid_item_and_keeps_comments(tmp_path: Path) -> None:
    path = tmp_path / "golden.yaml"
    shutil.copy(set_path("golden"), path)
    golden = load_golden_set(path)
    item = GoldenItem(
        id=next_id(golden),
        question='Peut-on travailler "à temps partiel" : oui ou non ?',
        lang="fr",
        stage="working",
        expected_behaviour="answer",
        origin="test",
    )
    append_item(path, item)
    reloaded = load_golden_set(path)
    assert reloaded.items[-1] == item
    assert "# Golden question set" in path.read_text(encoding="utf-8")
    assert next_id(reloaded) == f"g{len(golden.items) + 2:03d}"
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["items"][-1]["must_cite"] == []
