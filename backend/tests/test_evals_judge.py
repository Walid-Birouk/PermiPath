from collections.abc import Mapping, Sequence

from evals.agent import faithfulness_summary, judgement
from evals.golden_set import GOLDEN_DIR
from evals.judge import CalibrationSet, load_calibration_set, run
from rag.citations import AnswerSentence
from rag.faithfulness import JudgedAnswer, SentenceVerdict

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
    assert summary["unsupported_recall"] == 0.0
    assert summary["unsupported_precision"] is None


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
