from typing import Any, ClassVar

import pytest

from rag import faithfulness
from rag.citations import AnswerSentence
from rag.faithfulness import (
    DeepSeekJudge,
    GeminiJudge,
    JudgedAnswer,
    MistralJudge,
    SentenceVerdict,
    StructuredVerdicts,
    citable_texts,
    render_prompt,
    to_judged,
)
from tests.test_graph import RULE, SHEET, SHEET_2

SOURCES = {
    "fact_sheet:F1:0": "La carte fictive est valable 7 lunes.",
    "fact_sheet:F2:0": "La demande fictive se fait en ligne.",
}
A = AnswerSentence("The fictional card is valid for 7 moons.", ("fact_sheet:F1:0",))
B = AnswerSentence(
    "The application is made online for 7 moons.", ("fact_sheet:F2:0", "fact_sheet:F1:0")
)


def verdicts(*items: tuple[int, bool]) -> StructuredVerdicts:
    return StructuredVerdicts.model_validate(
        {"verdicts": [{"sentence": n, "supported": s, "reason": f"r{n}"} for n, s in items]}
    )


def test_prompt_labels_cited_sources_in_order_of_first_citation() -> None:
    prompt = render_prompt("Question fictive ?", [A, B], SOURCES)
    assert "S1\nLa carte fictive est valable 7 lunes." in prompt
    assert "S2\nLa demande fictive se fait en ligne." in prompt
    assert "1. [S1] The fictional card is valid for 7 moons." in prompt
    assert "2. [S2, S1] The application is made online for 7 moons." in prompt
    assert "Question fictive ?" in prompt


def test_prompt_lists_only_cited_sources_and_marks_unreadable_citations() -> None:
    orphan = AnswerSentence("Something else.", ("fact_sheet:missing:0",))
    prompt = render_prompt("Q?", [A, orphan], {**SOURCES, "law:unused": "Texte non cité."})
    assert "Texte non cité." not in prompt
    assert "La demande fictive" not in prompt
    assert "2. [none] Something else." in prompt


def test_verdicts_follow_sentence_order_and_missing_ones_are_unjudged() -> None:
    judged = to_judged(verdicts((2, False), (9, True)), [A, B, A])
    assert [v.verdict for v in judged] == ["unjudged", "unsupported", "unjudged"]
    assert judged[1].reason == "r2"


def test_first_verdict_wins_when_a_sentence_is_judged_twice() -> None:
    judged = to_judged(verdicts((1, True), (1, False)), [A])
    assert judged[0].verdict == "supported"


def test_unparseable_output_leaves_every_sentence_unjudged() -> None:
    assert [v.verdict for v in to_judged(None, [A, B])] == ["unjudged", "unjudged"]


def test_score_ignores_unjudged_sentences() -> None:
    answer = JudgedAnswer(
        [
            SentenceVerdict(A, "supported"),
            SentenceVerdict(B, "unsupported"),
            SentenceVerdict(A, "unjudged"),
        ]
    )
    assert answer.score == 0.5
    assert [v.sentence for v in answer.unsupported] == [B]
    assert JudgedAnswer([SentenceVerdict(A, "unjudged")]).score is None
    assert JudgedAnswer([]).score is None


def test_gap_and_clarify_sentences_are_never_sent_to_the_judge() -> None:
    gap = AnswerSentence("The sources do not say.", (), role="gap")
    clarify = AnswerSentence("What is the exact job title?", (), role="clarify")
    prompt = render_prompt("Q?", [A, gap, B, clarify], SOURCES)
    # Only the two claim sentences are numbered; the non-claim ones never reach the judge.
    assert "1. [S1] The fictional card is valid for 7 moons." in prompt
    assert "2. [S2, S1] The application is made online for 7 moons." in prompt
    assert "The sources do not say." not in prompt
    assert "What is the exact job title?" not in prompt


def test_to_judged_marks_gap_and_clarify_unjudged_and_scores_claims_only() -> None:
    gap = AnswerSentence("The sources do not say.", (), role="gap")
    clarify = AnswerSentence("What is the exact job title?", (), role="clarify")
    # Verdict numbers map to claim sentences only (1 -> A, 2 -> B).
    judged = to_judged(verdicts((1, True), (2, False)), [A, gap, B, clarify])
    assert [v.verdict for v in judged] == ["supported", "unjudged", "unsupported", "unjudged"]
    answer = JudgedAnswer(judged)
    assert answer.score == 0.5
    assert [v.sentence for v in answer.unsupported] == [B]


def test_citable_texts_match_what_the_answer_model_sees() -> None:
    texts_fr = citable_texts([SHEET, SHEET_2], [RULE])
    assert texts_fr[SHEET.id] == f"{SHEET.title}\n{SHEET.text}"
    assert texts_fr[RULE.ref] == RULE.text("fr")
    texts_en = citable_texts([SHEET, SHEET_2], [RULE], lang="en")
    assert texts_en[RULE.ref] == RULE.text("en")


def test_mistral_judge_sets_reasoning_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    import langchain_mistralai

    captured: list[dict[str, Any]] = []

    class FakeChat:
        def __init__(self, **kwargs: Any) -> None:
            captured.append(kwargs)

        def with_structured_output(self, *args: Any, **kwargs: Any) -> Any:
            return FakeStructured({"parsed": verdicts(), "raw": Raw()})

    monkeypatch.setattr(langchain_mistralai, "ChatMistralAI", FakeChat)
    default_judge = MistralJudge("key")
    assert default_judge.reasoning_effort == "low"
    assert captured[-1]["reasoning_effort"] == "low"
    custom_judge = MistralJudge("key", reasoning_effort="medium")
    assert custom_judge.reasoning_effort == "medium"
    assert captured[-1]["reasoning_effort"] == "medium"


class FakeStructured:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.prompts: list[str] = []

    def invoke(self, prompt: str) -> Any:
        self.prompts.append(prompt)
        return self.result


class Raw:
    usage_metadata: ClassVar[dict[str, int]] = {"input_tokens": 120, "output_tokens": 30}


def make_judge(monkeypatch: pytest.MonkeyPatch, result: Any) -> tuple[MistralJudge, FakeStructured]:
    fake = FakeStructured(result)
    monkeypatch.setattr(MistralJudge, "__init__", lambda self, *a, **k: None)
    judge = MistralJudge("unused")
    judge.model = faithfulness.JUDGE_MODEL
    judge._structured = fake  # type: ignore[assignment]
    return judge, fake


def test_mistral_judge_maps_the_structured_output(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, fake = make_judge(monkeypatch, {"parsed": verdicts((1, True), (2, False)), "raw": Raw()})
    result = judge.judge("Q?", [A, B], SOURCES)
    assert [v.verdict for v in result.verdicts] == ["supported", "unsupported"]
    assert (result.prompt_tokens, result.completion_tokens) == (120, 30)
    assert result.prompt_version == faithfulness.PROMPT_VERSION
    assert len(fake.prompts) == 1


def test_mistral_judge_handles_a_parsing_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, _ = make_judge(monkeypatch, {"parsed": None, "raw": Raw(), "parsing_error": "x"})
    result = judge.judge("Q?", [A], SOURCES)
    assert [v.verdict for v in result.verdicts] == ["unjudged"]
    assert result.score is None


def test_mistral_judge_makes_no_call_without_sentences(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, fake = make_judge(monkeypatch, {"parsed": verdicts(), "raw": Raw()})
    assert judge.judge("Q?", [], SOURCES).verdicts == []
    assert fake.prompts == []


def test_deepseek_judge_parses_verdicts_and_retries_429() -> None:
    import json

    import httpx2

    calls = 0
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        payloads.append(json.loads(request.content.decode("utf-8")))
        if calls == 1:
            return httpx2.Response(429, headers={"Retry-After": "0"})
        payload = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "verdicts": [
                                    {"sentence": 1, "supported": True, "reason": "stated"},
                                    {"sentence": 2, "supported": False, "reason": "missing"},
                                ]
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 90, "completion_tokens": 25},
        }
        return httpx2.Response(200, json=payload)

    sleeps: list[float] = []
    client = httpx2.Client(
        base_url="https://api.deepseek.test", transport=httpx2.MockTransport(handler)
    )
    judge = DeepSeekJudge("fake-key", client=client, sleep=sleeps.append)
    result = judge.judge("Q?", [A, B], SOURCES)
    assert calls == 2
    assert len(sleeps) == 1
    assert judge.provider == "deepseek"
    assert [v.verdict for v in result.verdicts] == ["supported", "unsupported"]
    assert (result.prompt_tokens, result.completion_tokens) == (90, 25)
    assert judge.judge("Q?", [], SOURCES).verdicts == []
    assert calls == 2
    # The default DeepSeek judge disables thinking explicitly and caps output tokens.
    final_payload = payloads[-1]
    assert final_payload["model"] == "deepseek-flash"
    assert final_payload["temperature"] == 0
    assert final_payload["max_tokens"] == 512
    assert final_payload["response_format"] == {"type": "json_object"}
    assert final_payload["thinking"] == {"type": "disabled"}
    assert "extra_body" not in final_payload


def test_deepseek_judge_marks_unjudged_on_invalid_json() -> None:
    import httpx2

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={"choices": [{"message": {"content": "not valid json"}}], "usage": {}},
        )

    client = httpx2.Client(
        base_url="https://api.deepseek.test", transport=httpx2.MockTransport(handler)
    )
    judge = DeepSeekJudge("fake-key", client=client)
    result = judge.judge("Q?", [A], SOURCES)
    assert [v.verdict for v in result.verdicts] == ["unjudged"]
    assert result.score is None


def test_gemini_judge_parses_verdicts_and_retries_429() -> None:
    import json

    import httpx2

    calls = 0
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        payloads.append(json.loads(request.content.decode("utf-8")))
        if calls == 1:
            return httpx2.Response(429, headers={"Retry-After": "0"})
        payload = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "verdicts": [
                                    {"sentence": 1, "supported": True, "reason": "stated"},
                                    {"sentence": 2, "supported": False, "reason": "missing"},
                                ]
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 110, "completion_tokens": 35},
        }
        return httpx2.Response(200, json=payload)

    sleeps: list[float] = []
    client = httpx2.Client(
        base_url="https://generativelanguage.test/v1beta/openai",
        transport=httpx2.MockTransport(handler),
    )
    judge = GeminiJudge("fake-key", client=client, sleep=sleeps.append)
    result = judge.judge("Q?", [A, B], SOURCES)
    assert calls == 2
    assert len(sleeps) == 1
    assert judge.provider == "gemini"
    assert judge.model == faithfulness.GEMINI_JUDGE_MODEL
    assert judge.reasoning_effort == "low"
    assert [v.verdict for v in result.verdicts] == ["supported", "unsupported"]
    assert (result.prompt_tokens, result.completion_tokens) == (110, 35)
    assert judge.judge("Q?", [], SOURCES).verdicts == []
    assert calls == 2
    final_payload = payloads[-1]
    assert final_payload["model"] == faithfulness.GEMINI_JUDGE_MODEL
    assert final_payload["temperature"] == 0
    assert final_payload["reasoning_effort"] == "low"
    assert final_payload["response_format"]["type"] == "json_schema"
    assert final_payload["response_format"]["json_schema"]["strict"] is True
    assert "max_tokens" not in final_payload


def test_gemini_judge_strips_code_fence_and_handles_invalid_json() -> None:
    import json

    import httpx2

    fenced = (
        "```json\n"
        + json.dumps({"verdicts": [{"sentence": 1, "supported": True, "reason": "ok"}]})
        + "\n```"
    )
    responses = iter([fenced, "not valid json"])

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={"choices": [{"message": {"content": next(responses)}}], "usage": {}},
        )

    client = httpx2.Client(
        base_url="https://generativelanguage.test/v1beta/openai",
        transport=httpx2.MockTransport(handler),
    )
    judge = GeminiJudge("fake-key", client=client)
    ok = judge.judge("Q?", [A], SOURCES)
    assert [v.verdict for v in ok.verdicts] == ["supported"]
    bad = judge.judge("Q?", [A], SOURCES)
    assert [v.verdict for v in bad.verdicts] == ["unjudged"]
    assert bad.score is None
