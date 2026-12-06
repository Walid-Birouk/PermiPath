"""Golden set schema and consistency rules (`evals.golden_set`). Answer fields use obviously
fake values; real expected answers are written by the maintainer."""

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from evals.golden_set import GoldenItem, GoldenSet, load_golden_set, mix, set_path, split_ref
from evals.validate import unknown_sources

FAKE_FACT = "FAKE FACT for tests"


def _item(**changes: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": "g001",
        "question": "Question de test sur le séjour ?",
        "lang": "fr",
        "stage": "working",
        "expected_behaviour": "answer",
    }
    item.update(changes)
    return item


def _verified(**changes: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "must_cite": ["fact_sheet:F0000"],
        "key_facts": [FAKE_FACT],
        "verified_by": "test",
        "verified_at": "2026-01-01",
    }
    return _item(**{**fields, **changes})


def test_repository_set_is_valid() -> None:
    golden = load_golden_set(set_path("golden"))
    assert golden.version >= 1


def test_draft_item_needs_no_answer_fields() -> None:
    item = GoldenItem.model_validate(_item())
    assert not item.verified


def test_verified_answer_item_needs_sources_and_facts() -> None:
    assert GoldenItem.model_validate(_verified()).verified
    with pytest.raises(ValidationError, match="must_cite and key_facts"):
        GoldenItem.model_validate(_verified(key_facts=[]))


def test_verified_algerian_answer_needs_the_governing_source() -> None:
    with pytest.raises(ValidationError, match="winning_source"):
        GoldenItem.model_validate(_verified(nationality="algerian"))
    item = GoldenItem.model_validate(
        _verified(
            nationality="algerian",
            must_cite=["treaty:accord-test:article-0", "fact_sheet:F0000"],
            winning_source="treaty:accord-test:article-0",
        )
    )
    assert item.winning_source == "treaty:accord-test:article-0"


def test_winning_source_must_be_cited() -> None:
    with pytest.raises(ValidationError, match="one of must_cite"):
        GoldenItem.model_validate(_item(winning_source="law:LEGIARTI000000000000"))


def test_verification_fields_go_together() -> None:
    with pytest.raises(ValidationError, match="both"):
        GoldenItem.model_validate(_item(verified_by="test"))


def test_answerable_question_needs_a_stage_and_out_of_scope_does_not() -> None:
    with pytest.raises(ValidationError, match="journey stage"):
        GoldenItem.model_validate(_item(stage=None))
    assert GoldenItem.model_validate(_item(stage=None, expected_behaviour="refuse"))


@pytest.mark.parametrize("ref", ["F2713", "forum:post-1", "fact_sheet:", "law:with space"])
def test_source_references_are_typed(ref: str) -> None:
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(_item(must_cite=[ref]))


def test_duplicate_ids_and_sources_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate item ids"):
        GoldenSet.model_validate({"version": 1, "items": [_item(), _item()]})
    with pytest.raises(ValidationError, match="duplicate source"):
        GoldenItem.model_validate(_item(must_cite=["fact_sheet:F0000", "fact_sheet:F0000"]))


def test_split_ref_keeps_colons_in_the_source_id() -> None:
    assert split_ref("treaty:accord-franco-algerien-1968:article-7") == (
        "treaty",
        "accord-franco-algerien-1968:article-7",
    )


def test_unknown_sources_skips_tool_refs_but_catches_unknown_index_sources() -> None:
    # `tool:*` refs name deterministic tools, never rows in `chunks`, so `--check-sources`
    # must not report them; unknown `fact_sheet:*` / `law:*` refs are still caught.
    golden = GoldenSet.model_validate(
        {
            "version": 2,
            "items": [
                _verified(
                    id="v2_001",
                    must_cite=["tool:lookup_job_tension", "fact_sheet:F2713"],
                ),
                _verified(
                    id="v2_002",
                    must_cite=["law:LEGIARTI000042776689", "tool:compute_salary_thresholds"],
                ),
            ],
        }
    )
    known = {("fact_sheet", "F2713"), ("law", "LEGIARTI000042776689")}
    assert unknown_sources(golden, known) == []

    missing = GoldenSet.model_validate(
        {
            "version": 2,
            "items": [
                _verified(
                    id="v2_001",
                    must_cite=[
                        "fact_sheet:F9999",
                        "law:LEGIARTI000099999999",
                        "tool:lookup_employer",
                    ],
                ),
            ],
        }
    )
    assert unknown_sources(missing, known) == [
        "fact_sheet:F9999",
        "law:LEGIARTI000099999999",
    ]


def test_mix_counts_items() -> None:
    golden = GoldenSet.model_validate(
        {"version": 1, "items": [_verified(), _item(id="g002", lang="en")]}
    )
    counts = mix(golden)
    assert counts["verified"] == {"verified": 1, "draft": 1}
    assert counts["lang"] == {"fr": 1, "en": 1}
    assert counts["category"] == {"core": 2}
    assert counts["regime"] == {"general": 2}
    assert GoldenItem.model_validate(_verified()).verified_at == date(2026, 1, 1)


def test_v2_golden_set_and_unscoped_schema_rules() -> None:
    v2 = load_golden_set(set_path("golden_v2"))
    assert v2.version == 2
    assert len(v2.items) >= 40
    assert all(item.verified for item in v2.items)
    expanded = GoldenItem.model_validate(
        _item(
            id="v2_099",
            stage=None,
            category="expanded_immigration",
            domain="civil_status",
            nationality="tunisian",
            must_cite=["eu_directive:2021-1883", "tool:compute_salary_thresholds"],
            expected_tools=["compute_salary_thresholds"],
        )
    )
    assert expanded.effective_regime == "tunisian_1988"
    with pytest.raises(ValidationError, match="duplicate tool"):
        GoldenItem.model_validate(
            _item(
                id="v2_098",
                stage=None,
                category="tool_verification",
                expected_tools=["lookup_employer", "lookup_employer"],
            )
        )


def test_permit_type_input_parses_and_is_constrained() -> None:
    item = GoldenItem.model_validate(_item(permit_type="student"))
    assert item.permit_type == "student"
    assert item.intake_case
    assert GoldenItem.model_validate(_item()).permit_type is None
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(_item(permit_type="talent"))


def test_expected_missing_context_parses_and_is_constrained() -> None:
    item = GoldenItem.model_validate(
        _item(expected_missing_context=["permit_type", "nationality", "city"])
    )
    assert item.expected_missing_context == ("permit_type", "nationality", "city")
    assert item.intake_case
    assert GoldenItem.model_validate(_item()).expected_missing_context == ()
    with pytest.raises(ValidationError):
        GoldenItem.model_validate(_item(expected_missing_context=["salary"]))
    with pytest.raises(ValidationError, match="duplicate key"):
        GoldenItem.model_validate(_item(expected_missing_context=["city", "city"]))


def test_verified_intake_case_is_exempt_from_answer_ground_truth() -> None:
    # A verified answer item that exercises the D-031 intake contract (expected_missing_context
    # or permit_type) asserts response shape, not legal content: no must_cite/key_facts needed.
    intake = GoldenItem.model_validate(
        _item(verified_by="test", verified_at="2026-01-01", expected_missing_context=["city"])
    )
    assert intake.verified
    assert GoldenItem.model_validate(
        _item(verified_by="test", verified_at="2026-01-01", permit_type="student")
    ).verified
    # Without the intake contract the ground-truth rule still applies.
    with pytest.raises(ValidationError, match="must_cite and key_facts"):
        GoldenItem.model_validate(_item(verified_by="test", verified_at="2026-01-01"))


def test_golden_set_has_the_d031_intake_cases() -> None:
    golden = load_golden_set(set_path("golden"))
    by_id = {item.id: item for item in golden.items}
    assert [i.id for i in golden.items[-3:]] == ["g034", "g035", "g036"]
    g034, g035, g036 = (by_id[i] for i in ("g034", "g035", "g036"))
    # Vague renewal with no context: all three keys must be flagged; still a draft (owner
    # flips verified_by/verified_at).
    assert set(g034.expected_missing_context) == {"permit_type", "nationality", "city"}
    assert g034.permit_type is None
    # Same question with an explicit permit_type input: skips orient, permit_type never asked.
    assert g035.permit_type == "student"
    assert g035.expected_missing_context == ()
    assert g035.question == g034.question
    # Renewal/work question with an unstated nationality: user-voice follow-ups only
    # (asserted by the follow_up_voice metric on every emitted follow-up).
    assert g036.nationality == "any"
    assert not any(item.verified for item in (g034, g035, g036))
