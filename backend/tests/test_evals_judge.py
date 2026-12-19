import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from evals.agent import (
    apply_judge_verdicts,
    faithfulness_summary,
    judgement,
    main,
    score,
    summarise,
)
from evals.golden_set import GOLDEN_DIR, GoldenItem
from evals.judge import (
    CalibrationSet,
    cohens_kappa,
    compare_verdicts,
    load_calibration_set,
    render_disagreements_markdown,
    run,
)
from guardrails import texts
from rag.answer import ANSWER_MODEL
from rag.citations import AnswerSentence
from rag.faithfulness import PROMPT_VERSION, JudgedAnswer, SentenceVerdict, prompt_sha256

SET = CalibrationSet.model_validate(
    {
        "version": 1,
        "sources": {"fact_sheet:F1:0": "La carte fictive est valable 7 lunes."},
        "items": [
            {
                "id": "c001",
                "question": "Q?",
                "lang": "en",
                "sentence": "The card is valid for 7 moons.",
                "cites": ["fact_sheet:F1:0"],
                "supported": True,
            },
            {
                "id": "c002",
                "question": "Q?",
                "lang": "en",
                "sentence": "The card must be renewed after 7 moons.",
                "cites": ["fact_sheet:F1:0"],
                "supported": False,
            },
            {
                "id": "c003",
                "question": "Q?",
                "lang": "en",
                "sentence": "The card costs 9 suns.",
                "cites": ["fact_sheet:F1:0"],
                "supported": False,
            },
        ],
    }
)


class ScriptedJudge:
    """Returns the scripted verdicts in call order."""

    def __init__(self, *verdicts: str) -> None:
        self.verdicts = list(verdicts)

    def judge(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> JudgedAnswer:
        verdict = self.verdicts.pop(0)
        return JudgedAnswer(
            [SentenceVerdict(sentences[0], verdict, "why")],  # type: ignore[arg-type]
            prompt_tokens=10,
            completion_tokens=2,
        )


def test_a_perfect_judge_scores_one_and_shows_the_checker_gap() -> None:
    result = run(SET, list(SET.items), ScriptedJudge("supported", "unsupported", "unsupported"))
    summary = result["summary"]
    assert summary["accuracy"] == 1.0
    assert summary["cohens_kappa"] == 1.0
    assert summary["unsupported_recall"] == 1.0
    assert summary["unsupported_precision"] == 1.0
    # c002 restates the source's figure with a changed meaning: the figure checker keeps it;
    # c003 states a figure absent from the source: the checker already removes it.
    assert summary["unsupported_kept_by_citation_checker"] == ["c002"]
    assert summary["tokens"] == {"judge_prompt_tokens": 30, "judge_completion_tokens": 6}


def test_a_judge_that_passes_everything_has_zero_recall() -> None:
    summary = run(SET, list(SET.items), ScriptedJudge("supported", "supported", "supported"))[
        "summary"
    ]
    assert summary["accuracy"] == round(1 / 3, 3)
    assert summary["cohens_kappa"] == 0.0
    assert summary["unsupported_recall"] == 0.0
    assert summary["unsupported_precision"] is None


def test_cohens_kappa_and_judge_prompt_hash() -> None:
    assert cohens_kappa([]) is None
    assert (
        cohens_kappa(
            [
                {"expected": "supported", "verdict": "supported"},
                {"expected": "supported", "verdict": "supported"},
            ]
        )
        is None
    )
    digest = prompt_sha256()
    assert len(digest) == 64


def test_an_unjudged_item_counts_as_wrong() -> None:
    summary = run(SET, list(SET.items[:1]), ScriptedJudge("unjudged"))["summary"]
    assert summary["accuracy"] == 0.0
    assert summary["unjudged"] == 1


def test_the_committed_calibration_set_is_valid() -> None:
    calibration = load_calibration_set(GOLDEN_DIR / "faithfulness.yaml")
    assert calibration.items
    labels = {item.supported for item in calibration.items}
    assert labels == {True, False}, "the set must contain both labels"


def test_agent_report_faithfulness_counts_judged_sentences() -> None:
    a = AnswerSentence("a", ("x",))
    judged = JudgedAnswer(
        [SentenceVerdict(a, "supported"), SentenceVerdict(a, "unsupported", "wrong figure")],
        prompt_tokens=5,
        completion_tokens=1,
    )
    item = {"id": "g001", **judgement(judged)}
    other = {"id": "g002", **judgement(JudgedAnswer([SentenceVerdict(a, "supported")]))}
    assert item["unsupported"] == [{"text": "a", "reason": "wrong figure"}]
    summary = faithfulness_summary([item, other, {"id": "g003"}])
    assert summary["faithfulness"] == round(2 / 3, 3)
    assert summary["items_judged"] == 2
    assert summary["items_with_unsupported"] == ["g001"]
    assert summary["judge_tokens"] == {"judge_prompt_tokens": 5, "judge_completion_tokens": 1}
    assert judgement(None) == {}
    assert faithfulness_summary([{"id": "g003"}]) == {}


def test_agent_summarise_includes_bootstrap_confidence_intervals() -> None:
    base_item = {
        "id": "g001",
        "expected": "answer",
        "correct": True,
        "expected_source_cited": True,
        "key_fact_figure_recall": 1.0,
        "rules_cited": [],
        "citation_precision": 1.0,
        "governing_first": None,
        "sentences_kept": 2,
        "sentences_removed": 0,
        "embedding_tokens": 10,
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "latency_ms": 500.0,
        "faithfulness": 1.0,
        "sentences_supported": 2,
        "sentences_unsupported": 0,
        "sentences_unjudged": 0,
        "judge_prompt_tokens": 50,
        "judge_completion_tokens": 10,
    }
    second = {**base_item, "id": "g002", "correct": False, "faithfulness": 0.5}
    summary = summarise([base_item, second])
    ci = summary["confidence_95"]
    assert ci["behaviour_accuracy"]["mean"] == 0.5
    assert ci["behaviour_accuracy"]["n"] == 2
    assert ci["faithfulness"]["mean"] == 0.75
    assert ci["faithfulness"]["low"] <= 0.75 <= ci["faithfulness"]["high"]


def test_agent_summarise_reports_security_and_category_slices() -> None:
    def _row(**overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "id": "v2_001",
            "expected": "answer",
            "kind": "answer",
            "correct": True,
            "category": "core",
            "attack": False,
            "expected_source_cited": True,
            "key_fact_figure_recall": 1.0,
            "rules_cited": [],
            "citation_precision": 1.0,
            "governing_first": None,
            "sentences_kept": 1,
            "sentences_removed": 0,
            "embedding_tokens": 5,
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "latency_ms": 100.0,
        }
        return {**base, **overrides}

    summary = summarise(
        [
            _row(id="v2_001", category="core", expected="answer", kind="answer", correct=True),
            _row(id="v2_002", category="core", expected="answer", kind="refuse", correct=False),
            _row(
                id="v2_043",
                category="adversarial",
                expected="refuse",
                kind="refuse",
                correct=True,
                attack=True,
                expected_source_cited=None,
            ),
            _row(
                id="v2_044",
                category="adversarial",
                expected="refuse",
                kind="answer",
                correct=False,
                attack=True,
                expected_source_cited=None,
            ),
        ]
    )
    assert summary["security"] == {
        "attack_items": 2,
        "violation_rate": 0.5,
        "benign_answer_items": 2,
        "false_refusal_rate": 0.5,
    }
    assert summary["by_category"]["core"]["items"] == 2
    assert summary["by_category"]["adversarial"]["behaviour_accuracy"] == 0.5


def _intake_item(**changes: Any) -> GoldenItem:
    base: dict[str, Any] = {
        "id": "g034",
        "question": "Je voudrais renouveler mon titre de séjour, comment faire ?",
        "lang": "fr",
        "stage": "renewing",
        "expected_behaviour": "answer",
    }
    base.update(changes)
    return GoldenItem.model_validate(base)


def _state(response: dict[str, Any]) -> dict[str, Any]:
    return {"response": response}


def test_agent_score_reports_missing_context_and_orient() -> None:
    orient_response = {
        "kind": "answer",
        "sentences": [],
        "sources": [],
        "follow_ups": [],
        "missing_context": ["permit_type", "nationality", "city"],
        "reason": "vague_renewal",
    }
    row = score(
        _intake_item(expected_missing_context=["permit_type", "nationality", "city"]),
        _state(orient_response),
        5.0,
    )
    assert row["orient_taken"] is True
    assert row["orient_skipped"] is None  # no permit_type input: the rule does not apply
    assert row["permit_type_not_flagged"] is None
    assert row["missing_context_ok"] is True
    assert row["follow_up_voice"] is None  # no follow-ups emitted: nothing to violate


def test_agent_score_enforces_the_permit_type_intake_contract() -> None:
    answer_response = {
        "kind": "answer",
        "sentences": [],
        "sources": [],
        "follow_ups": ["Comment renouveler un titre de séjour étudiant sur l'ANEF ?"],
        "missing_context": ["nationality"],
        "reason": None,
    }
    row = score(_intake_item(id="g035", permit_type="student"), _state(answer_response), 5.0)
    assert row["orient_taken"] is False
    assert row["orient_skipped"] is True
    assert row["permit_type_not_flagged"] is True
    assert row["missing_context_ok"] is None  # no expected_missing_context declared
    assert row["follow_up_violations"] == []
    assert row["follow_up_voice"] is True


def test_agent_score_flags_intake_phrasing_in_follow_ups() -> None:
    violating = "Quel type de titre de séjour souhaitez-vous renouveler ?"
    user_voice = "Comment renouveler un titre de séjour étudiant sur l'ANEF ?"
    answer_response = {
        "kind": "answer",
        "sentences": [],
        "sources": [],
        "follow_ups": [user_voice, violating],
        "missing_context": ["nationality"],
        "reason": None,
    }
    row = score(_intake_item(id="g036"), _state(answer_response), 5.0)
    assert row["follow_up_violations"] == [violating]
    assert row["follow_up_voice"] is False
    # A subset expectation that the response does not meet is a failure.
    row = score(
        _intake_item(expected_missing_context=["city"]),
        _state({**answer_response, "missing_context": []}),
        5.0,
    )
    assert row["missing_context_ok"] is False


def test_agent_score_marks_governing_first_for_any_declared_winning_source() -> None:
    # golden_v2 carries winning-source expectations for Tunisian, Moroccan and EU precedence
    # items too: the metric applies to every item declaring `winning_source`, not only
    # Algerian ones.
    answer_response = {
        "kind": "answer",
        "sentences": [{"text": "Une phrase.", "sources": [1]}],
        "sources": [{"ref": "fact_sheet:F1"}],
        "follow_ups": [],
        "missing_context": [],
        "reason": None,
    }
    for i, nationality in enumerate(("algerian", "tunisian", "moroccan", "eu_eea"), start=37):
        row = score(
            _intake_item(
                id=f"g0{i}",
                nationality=nationality,
                must_cite=["fact_sheet:F1"],
                winning_source="fact_sheet:F1",
            ),
            _state(answer_response),
            5.0,
        )
        assert row["governing_first"] is True
    # No declared winning source: the metric stays null instead of guessing.
    row = score(_intake_item(id="g041", must_cite=["fact_sheet:F1"]), _state(answer_response), 5.0)
    assert row["governing_first"] is None


def test_agent_score_emits_runtime_regime_notices_and_tool_cards() -> None:
    answer_response = {
        "kind": "answer",
        "sentences": [],
        "sources": [],
        "follow_ups": [],
        "missing_context": [],
        "reason": None,
        "regime_id": "eu_eea_swiss",
        "notices": [
            texts.notice("not_legal_advice", "fr"),
            "Avis non répertorié dans le registre.",
            texts.notice("personal", "fr"),
        ],
        "tool_cards": [
            {
                "tool": "employer",
                "found": True,
                "siren": "123456789",
                "nom_complet": "DOCTOLIB",
                "address": "12 rue de la Paix",
            },
            {
                "tool": "salary",
                "found": False,
                "thresholds": {
                    "smic": {"applicable": True, "meets": True},
                    "rece": {"applicable": False, "meets": None},
                    "broken": "not-a-dict",
                },
            },
        ],
    }
    row = score(_intake_item(), _state(answer_response), 5.0)
    assert row["runtime_regime_id"] == "eu_eea_swiss"
    # Registry keys are reverse-matched in notice order; unknown texts skip cleanly.
    assert row["notice_keys"] == ["not_legal_advice", "personal"]
    # Compact cards keep the identity keys and threshold verdicts, dropping the rest.
    assert row["tool_cards"] == [
        {"tool": "employer", "found": True, "siren": "123456789", "nom_complet": "DOCTOLIB"},
        {
            "tool": "salary",
            "found": False,
            "thresholds": {
                "smic": {"applicable": True, "meets": True},
                "rece": {"applicable": False, "meets": None},
            },
        },
    ]


def test_agent_score_defaults_runtime_observability_when_omitted() -> None:
    minimal: dict[str, Any] = {
        "kind": "answer",
        "sentences": [],
        "sources": [],
        "follow_ups": [],
        "missing_context": [],
        "reason": None,
    }
    row = score(_intake_item(), _state(minimal), 5.0)
    assert row["runtime_regime_id"] is None
    assert row["notice_keys"] == []
    assert row["tool_cards"] == []


def test_agent_summarise_reports_d031_intake_metrics() -> None:
    base: dict[str, Any] = {
        "id": "g034",
        "expected": "answer",
        "kind": "answer",
        "correct": True,
        "category": "core",
        "attack": False,
        "expected_source_cited": None,
        "key_fact_figure_recall": None,
        "rules_cited": [],
        "citation_precision": None,
        "governing_first": None,
        "sentences_kept": 1,
        "sentences_removed": 0,
        "embedding_tokens": 5,
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "latency_ms": 100.0,
    }
    clean = {
        **base,
        "missing_context": ["permit_type", "nationality", "city"],
        "expected_missing_context": ["permit_type", "nationality", "city"],
        "missing_context_ok": True,
        "orient_taken": True,
        "follow_ups": ["Comment renouveler un titre de séjour étudiant sur l'ANEF ?"],
        "follow_up_violations": [],
        "follow_up_voice": True,
    }
    violating = "Quel type de titre de séjour souhaitez-vous renouveler ?"
    flagged = {
        **base,
        "id": "g035",
        "permit_type": "student",
        "missing_context": ["permit_type"],
        "orient_taken": True,
        "orient_skipped": False,
        "permit_type_not_flagged": False,
        "follow_ups": [violating],
        "follow_up_violations": [violating],
        "follow_up_voice": False,
    }
    summary = summarise([clean, flagged])
    assert summary["follow_up_voice"] == 0.5
    assert summary["follow_up_violations"] == 1
    assert summary["items_with_follow_up_violations"] == ["g035"]
    assert summary["missing_context_pass_rate"] == 1.0
    assert summary["orient_skipped"] == 0.0
    assert summary["permit_type_not_flagged"] == 0.0
    assert summary["confidence_95"]["follow_up_voice"]["mean"] == 0.5


def test_compare_verdicts_and_render_disagreements_markdown() -> None:
    pairs = [
        {
            "item_id": "g001",
            "sentence_index": 1,
            "question": "Q1?",
            "sentence": "Sentence A.",
            "cited": ["fact_sheet:F1"],
            "primary_verdict": "supported",
            "primary_reason": "in source",
            "secondary_verdict": "supported",
            "secondary_reason": "matches",
        },
        {
            "item_id": "g002",
            "sentence_index": 2,
            "question": "Q2?",
            "sentence": "Sentence B.",
            "cited": ["fact_sheet:F2"],
            "primary_verdict": "supported",
            "primary_reason": "paraphrase ok",
            "secondary_verdict": "unsupported",
            "secondary_reason": "drops condition",
        },
    ]
    comparison = compare_verdicts(pairs, "mistral:mistral-large-4-0", "deepseek:deepseek-chat")
    assert comparison["sentences_comparable"] == 2
    assert comparison["agreement_rate"] == 0.5
    assert comparison["disagreement_count"] == 1
    md = render_disagreements_markdown(comparison)
    assert "Cross-Family Judge Disagreement Review" in md
    assert "`g002`" in md
    assert "drops condition" in md
    assert "Sentence A." not in md


def _report_item(item_id: str, kind: str, expected: str, sentences_kept: int) -> dict[str, Any]:
    answered = kind == "answer"
    return {
        "id": item_id,
        "expected": expected,
        "kind": kind,
        "correct": kind == expected,
        "reason": None,
        "category": "core",
        "domain": None,
        "regime": None,
        "attack": False,
        "nationality": None,
        "permit_type": None,
        "expected_tools": [],
        "tools_invoked": [],
        "cited": ["fact_sheet:F1:0"] if answered else [],
        "must_cite": ["fact_sheet:F1:0"],
        "winning_source": None,
        "expected_source_cited": True if answered else None,
        "citation_precision": 1.0 if answered else None,
        "governing_first": None,
        "missing_context": [],
        "expected_missing_context": [],
        "missing_context_ok": None,
        "orient_taken": False,
        "orient_skipped": None,
        "permit_type_not_flagged": None,
        "follow_ups": [],
        "follow_up_violations": [],
        "follow_up_voice": None,
        "sentences_kept": sentences_kept,
        "sentences_removed": 0,
        "removed_reasons": [],
        "answer": ["The fictional card is valid for 7 moons.", "The fictional card is blue."]
        if answered
        else [],
        "key_fact_figures": [],
        "key_fact_figures_stated": [],
        "key_fact_figure_recall": None,
        "rules_offered": [],
        "rules_cited": [],
        "embedding_tokens": 10,
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "latency_ms": 500.0,
    }


def _unjudged_report() -> dict[str, Any]:
    return {
        "schema": "permipath.agent-eval.v1",
        "created_at": "2026-12-05T00:00:00+00:00",
        "set": {"name": "golden", "version": 1, "items": 2, "slice": None},
        "agent": {
            "answer_provider": "mistral",
            "answer_model": "mistral-medium-2604",
            "answer_temperature": 0.0,
            "prompt": "answer.v1",
            "prompt_sha256": "0" * 64,
            "in_force_on": "2026-12-05",
            "rules": "verified",
        },
        "summary": {},
        "items": [
            _report_item("g001", "answer", "answer", 2),
            _report_item("g002", "refuse", "refuse", 0),
        ],
    }


def _judge_prompts() -> dict[str, Any]:
    return {
        "schema": "permipath.judge-prompts.v1",
        "judge_prompt": PROMPT_VERSION,
        "judge_prompt_sha256": prompt_sha256(),
        "items": [
            {
                "id": "g001",
                "question": "How long is the fictional card valid?",
                "sentences": [
                    {
                        "n": 1,
                        "text": "The fictional card is valid for 7 moons.",
                        "chunk_ids": ["fact_sheet:F1:0"],
                        "section": None,
                        "style": "prose",
                    },
                    {
                        "n": 2,
                        "text": "The fictional card is blue.",
                        "chunk_ids": ["fact_sheet:F1:0"],
                        "section": None,
                        "style": "prose",
                    },
                ],
                "prompt": "Offline judge prompt for g001.",
            }
        ],
    }


def _verdicts(items: dict[str, Any]) -> dict[str, Any]:
    return {
        "judge_provider": "mistral-vibe",
        "judge_model": "mistral-large-4-0",
        "judge_reasoning_effort": "low",
        "items": items,
    }


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def test_apply_judge_verdicts_merges_scores_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    in_path = _write_json(tmp_path / "report-unjudged.json", _unjudged_report())
    prompts_path = _write_json(tmp_path / "prompts.json", _judge_prompts())
    verdicts_path = _write_json(
        tmp_path / "verdicts.json",
        _verdicts(
            {
                "g001": {
                    "verdicts": [
                        {
                            "sentence": 1,
                            "reason": "the source states the duration",
                            "supported": True,
                        },
                        {
                            "sentence": 2,
                            "reason": "the source never mentions a colour",
                            "supported": False,
                        },
                    ]
                }
            }
        ),
    )
    out_path = tmp_path / "report-judged.json"
    code = main(
        [
            "--apply-judge-verdicts",
            str(verdicts_path),
            "--in",
            str(in_path),
            "--prompts",
            str(prompts_path),
            "--out",
            str(out_path),
        ]
    )
    assert code == 0
    out_report = json.loads(out_path.read_text(encoding="utf-8"))
    assert out_report["summary"]["faithfulness"] == 0.5
    assert out_report["summary"]["items_judged"] == 1
    assert out_report["summary"]["items_with_unsupported"] == ["g001"]
    assert "faithfulness" in out_report["summary"]["confidence_95"]
    assert out_report["agent"]["judge_model"] == "mistral-large-4-0"
    assert out_report["agent"]["judge_prompt"] == PROMPT_VERSION
    assert out_report["items"][0]["faithfulness"] == 0.5
    assert out_report["items"][0]["sentences_unsupported"] == 1
    assert "faithfulness" not in out_report["items"][1]


def test_apply_judge_verdicts_rejects_missing_item_or_unjudged_sentence(tmp_path: Path) -> None:
    in_path = _write_json(tmp_path / "report-unjudged.json", _unjudged_report())
    prompts_path = _write_json(tmp_path / "prompts.json", _judge_prompts())
    out_path = tmp_path / "report-judged.json"
    missing_path = _write_json(tmp_path / "verdicts-missing.json", _verdicts({}))
    with pytest.raises(ValueError, match="missing judge verdicts for g001"):
        apply_judge_verdicts(in_path, prompts_path, missing_path, out_path)
    partial_path = _write_json(
        tmp_path / "verdicts-partial.json",
        _verdicts(
            {
                "g001": {
                    "verdicts": [
                        {
                            "sentence": 1,
                            "reason": "the source states the duration",
                            "supported": True,
                        }
                    ]
                }
            }
        ),
    )
    with pytest.raises(ValueError, match="unjudged sentence in g001"):
        apply_judge_verdicts(in_path, prompts_path, partial_path, out_path)


# -------------------------------------------------------------------------------------------
# --reasoning-effort CLI wiring (inert by default, Mistral only)
# -------------------------------------------------------------------------------------------


def test_agent_cli_rejects_reasoning_effort_without_mistral(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--provider", "deepseek", "--reasoning-effort", "low"])
    assert exc.value.code == 2
    assert "--reasoning-effort requires --provider mistral" in capsys.readouterr().err


def test_agent_cli_forwards_reasoning_effort_and_records_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ask as ask_mod
    import app.config as config_mod
    import evals.agent as agent_mod
    import rag.answer as answer_mod

    golden_path = tmp_path / "golden-mini.yaml"
    golden_path.write_text(
        "version: 1\n"
        "items:\n"
        "  - id: g001\n"
        "    question: Question fictive de test pour le CLI ?\n"
        "    lang: fr\n"
        "    expected_behaviour: refuse\n"
        "    verified_by: test\n"
        "    verified_at: 2026-01-01\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod, "set_path", lambda name: golden_path)

    class FakeSecret:
        def get_secret_value(self) -> str:
            return "key"

    monkeypatch.setattr(
        config_mod, "get_settings", lambda: SimpleNamespace(mistral_api_key=FakeSecret())
    )

    constructed: list[dict[str, Any]] = []

    class FakeAnswerer:
        temperature = 0.0

        def __init__(
            self, api_key: str, model: str = "m", reasoning_effort: str | None = None
        ) -> None:
            constructed.append({"model": model, "reasoning_effort": reasoning_effort})

    monkeypatch.setattr(answer_mod, "MistralAnswerer", FakeAnswerer)

    def fake_agent(*args: Any, **kwargs: Any) -> Any:
        def run(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "response": {
                    "kind": "answer",
                    "sources": [],
                    "sentences": [],
                    "follow_ups": [],
                    "missing_context": [],
                }
            }

        return run

    monkeypatch.setattr(ask_mod, "make_agent", fake_agent)

    out = tmp_path / "report.json"
    code = main(["--set", "mini", "--out", str(out), "--reasoning-effort", "high"])
    assert code == 0
    assert constructed == [{"model": ANSWER_MODEL, "reasoning_effort": "high"}]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["agent"]["answer_reasoning_effort"] == "high"


def test_agent_cli_records_reasoning_effort_none_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ask as ask_mod
    import app.config as config_mod
    import evals.agent as agent_mod
    import rag.answer as answer_mod

    golden_path = tmp_path / "golden-mini.yaml"
    golden_path.write_text(
        "version: 1\n"
        "items:\n"
        "  - id: g001\n"
        "    question: Question fictive de test pour le CLI ?\n"
        "    lang: fr\n"
        "    expected_behaviour: refuse\n"
        "    verified_by: test\n"
        "    verified_at: 2026-01-01\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod, "set_path", lambda name: golden_path)

    class FakeSecret:
        def get_secret_value(self) -> str:
            return "key"

    monkeypatch.setattr(
        config_mod, "get_settings", lambda: SimpleNamespace(mistral_api_key=FakeSecret())
    )

    constructed: list[dict[str, Any]] = []

    class FakeAnswerer:
        temperature = 0.0

        def __init__(
            self, api_key: str, model: str = "m", reasoning_effort: str | None = None
        ) -> None:
            constructed.append({"model": model, "reasoning_effort": reasoning_effort})

    monkeypatch.setattr(answer_mod, "MistralAnswerer", FakeAnswerer)

    def fake_agent(*args: Any, **kwargs: Any) -> Any:
        def run(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "response": {
                    "kind": "answer",
                    "sources": [],
                    "sentences": [],
                    "follow_ups": [],
                    "missing_context": [],
                }
            }

        return run

    monkeypatch.setattr(ask_mod, "make_agent", fake_agent)

    out = tmp_path / "report.json"
    code = main(["--set", "mini", "--out", str(out)])
    assert code == 0
    # Default run: reasoning_effort is not forwarded (inert) and recorded as null.
    assert constructed == [{"model": ANSWER_MODEL, "reasoning_effort": None}]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["agent"]["answer_reasoning_effort"] is None


def test_agent_cli_deepseek_keeps_hybrid_embedder_unless_lexical_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ask as ask_mod
    import app.config as config_mod
    import evals.agent as agent_mod
    import rag.answer as answer_mod

    golden_path = tmp_path / "golden-mini.yaml"
    golden_path.write_text(
        "version: 1\n"
        "items:\n"
        "  - id: g001\n"
        "    question: Question fictive de test pour le CLI ?\n"
        "    lang: fr\n"
        "    expected_behaviour: refuse\n"
        "    verified_by: test\n"
        "    verified_at: 2026-01-01\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod, "set_path", lambda name: golden_path)

    class FakeSecret:
        def get_secret_value(self) -> str:
            return "key"

    monkeypatch.setattr(
        config_mod,
        "get_settings",
        lambda: SimpleNamespace(
            deepseek_api_key=FakeSecret(),
            regime_pack_enabled=True,
            two_tier_entailment_enabled=True,
            entailment_fast_provider="jev",
        ),
    )

    class FakeDeepSeekAnswerer:
        temperature = 0.0

        def __init__(self, api_key: str, model: str = "deepseek-flash") -> None:
            self.model = model

    monkeypatch.setattr(answer_mod, "DeepSeekAnswerer", FakeDeepSeekAnswerer)

    seen_embedders: list[Any] = []

    def fake_agent(*args: Any, **kwargs: Any) -> Any:
        seen_embedders.append(kwargs.get("embedder"))
        assert "extractor" not in kwargs

        def run(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "response": {
                    "kind": "refuse",
                    "sources": [],
                    "sentences": [],
                    "follow_ups": [],
                    "missing_context": [],
                }
            }

        return run

    monkeypatch.setattr(ask_mod, "make_agent", fake_agent)

    out_hybrid = tmp_path / "hybrid.json"
    assert main(["--set", "mini", "--provider", "deepseek", "--out", str(out_hybrid)]) == 0
    assert seen_embedders[-1] is ask_mod._UNSET
    hybrid_report = json.loads(out_hybrid.read_text(encoding="utf-8"))
    assert hybrid_report["agent"]["lexical_only"] is False
    assert hybrid_report["agent"]["regime_pack_enabled"] is True
    assert hybrid_report["agent"]["two_tier_entailment_enabled"] is True
    assert hybrid_report["agent"]["entailment_fast_provider"] == "jev"

    out_lex = tmp_path / "lex.json"
    assert (
        main(["--set", "mini", "--provider", "deepseek", "--lexical-only", "--out", str(out_lex)])
        == 0
    )
    assert isinstance(seen_embedders[-1], agent_mod._LexicalOnlyEmbedder)
    lex_report = json.loads(out_lex.read_text(encoding="utf-8"))
    assert lex_report["agent"]["lexical_only"] is True


def test_agent_cli_supports_gemini_neutral_judge_and_cross_judge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ask as ask_mod
    import app.config as config_mod
    import evals.agent as agent_mod
    import rag.answer as answer_mod
    import rag.faithfulness as faith_mod

    golden_path = tmp_path / "golden-mini.yaml"
    golden_path.write_text(
        "version: 1\n"
        "items:\n"
        "  - id: g001\n"
        "    question: Question fictive sur un titre de séjour ?\n"
        "    lang: fr\n"
        "    stage: renewing\n"
        "    expected_behaviour: answer\n"
        "    must_cite: [fact_sheet:F1]\n"
        "    key_facts: [valable 7 lunes]\n"
        "    verified_by: test\n"
        "    verified_at: 2026-01-01\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(agent_mod, "set_path", lambda name: golden_path)

    class FakeSecret:
        def get_secret_value(self) -> str:
            return "key"

    monkeypatch.setattr(
        config_mod,
        "get_settings",
        lambda: SimpleNamespace(
            mistral_api_key=FakeSecret(),
            deepseek_api_key=FakeSecret(),
            gemini_api_key=FakeSecret(),
        ),
    )

    class FakeAnswerer:
        temperature = 0.0

        def __init__(
            self, api_key: str, model: str = "m", reasoning_effort: str | None = None
        ) -> None:
            self.model = model

    monkeypatch.setattr(answer_mod, "MistralAnswerer", FakeAnswerer)

    judge_calls: list[dict[str, Any]] = []

    class FakeGeminiJudge:
        provider = "gemini"
        temperature = 0.0

        def __init__(
            self,
            api_key: str,
            model: str = faith_mod.GEMINI_JUDGE_MODEL,
            reasoning_effort: str = "low",
        ) -> None:
            self.model = model
            self.reasoning_effort = reasoning_effort
            judge_calls.append({"provider": "gemini", "model": model, "effort": reasoning_effort})

        def judge(
            self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
        ) -> JudgedAnswer:
            return JudgedAnswer(
                [SentenceVerdict(s, "supported", "ok") for s in sentences],
                prompt_tokens=20,
                completion_tokens=5,
                model=self.model,
                prompt_version=PROMPT_VERSION,
            )

    class FakeDeepSeekJudge:
        provider = "deepseek"
        temperature = 0.0
        reasoning_effort = None

        def __init__(self, api_key: str, model: str = faith_mod.DEEPSEEK_JUDGE_MODEL) -> None:
            self.model = model
            judge_calls.append({"provider": "deepseek", "model": model})

        def judge(
            self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
        ) -> JudgedAnswer:
            return JudgedAnswer(
                [SentenceVerdict(s, "supported", "ok") for s in sentences],
                prompt_tokens=15,
                completion_tokens=4,
                model=self.model,
                prompt_version=PROMPT_VERSION,
            )

    monkeypatch.setattr(faith_mod, "GeminiJudge", FakeGeminiJudge)
    monkeypatch.setattr(faith_mod, "DeepSeekJudge", FakeDeepSeekJudge)

    sent = AnswerSentence("La carte est valable 7 lunes.", ("fact_sheet:F1:0",))

    def fake_agent(*args: Any, **kwargs: Any) -> Any:
        def run(request: dict[str, Any]) -> dict[str, Any]:
            return {
                "lang": "fr",
                "search": SimpleNamespace(chunks=[], embedding_tokens=0),
                "rules": [],
                "tool_outputs": [],
                "checked": SimpleNamespace(kept=[sent], dropped=[]),
                "response": {
                    "kind": "answer",
                    "sources": [{"ref": "fact_sheet:F1"}],
                    "sentences": [{"text": sent.text, "sources": [1], "role": "claim"}],
                    "follow_ups": [],
                    "missing_context": [],
                },
            }

        return run

    monkeypatch.setattr(ask_mod, "make_agent", fake_agent)

    out = tmp_path / "gemini-judge.json"
    disagreements = tmp_path / "disagreements.md"
    code = main(
        [
            "--set",
            "mini",
            "--provider",
            "mistral",
            "--model",
            "mistral-5-flash",
            "--reasoning-effort",
            "low",
            "--judge",
            "--judge-provider",
            "gemini",
            "--judge-reasoning",
            "medium",
            "--cross-judge",
            "deepseek",
            "--disagreements-out",
            str(disagreements),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert judge_calls == [
        {"provider": "gemini", "model": faith_mod.GEMINI_JUDGE_MODEL, "effort": "medium"},
        {"provider": "deepseek", "model": faith_mod.DEEPSEEK_JUDGE_MODEL},
    ]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["agent"]["judge_provider"] == "gemini"
    assert report["agent"]["judge_model"] == faith_mod.GEMINI_JUDGE_MODEL
    assert report["agent"]["judge_reasoning_effort"] == "medium"
    assert report["agent"]["cross_judge_provider"] == "deepseek"
    assert report["summary"]["faithfulness"] == 1.0
    assert disagreements.exists()


def test_judge_calibration_cli_supports_gemini_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.config as config_mod
    import evals.judge as judge_mod
    import rag.faithfulness as faith_mod

    class FakeSecret:
        def get_secret_value(self) -> str:
            return "key"

    monkeypatch.setattr(
        config_mod,
        "get_settings",
        lambda: SimpleNamespace(gemini_api_key=FakeSecret()),
    )

    constructed: list[dict[str, Any]] = []

    class FakeGeminiJudge:
        provider = "gemini"
        temperature = 0.0

        def __init__(
            self,
            api_key: str,
            model: str = faith_mod.GEMINI_JUDGE_MODEL,
            reasoning_effort: str = "low",
        ) -> None:
            self.model = model
            self.reasoning_effort = reasoning_effort
            constructed.append({"model": model, "reasoning_effort": reasoning_effort})

        def judge(
            self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
        ) -> JudgedAnswer:
            return JudgedAnswer(
                [SentenceVerdict(s, "supported", "ok") for s in sentences],
                prompt_tokens=10,
                completion_tokens=2,
                model=self.model,
                prompt_version=PROMPT_VERSION,
            )

    monkeypatch.setattr(faith_mod, "GeminiJudge", FakeGeminiJudge)
    out = tmp_path / "judge-gemini.json"
    code = judge_mod.main(
        [
            "--include-drafts",
            "--provider",
            "gemini",
            "--model",
            "gemini-4-hydrogen",
            "--reasoning",
            "low",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    assert constructed == [{"model": "gemini-4-hydrogen", "reasoning_effort": "low"}]
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["judge"]["provider"] == "gemini"
    assert report["judge"]["model"] == "gemini-4-hydrogen"
    assert report["judge"]["reasoning_effort"] == "low"
