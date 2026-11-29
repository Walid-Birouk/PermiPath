import json
from datetime import UTC, datetime

import httpx2

from rag.answer import (
    DEEPSEEK_MODEL,
    PROMPT_PATH,
    PROMPT_VERSION,
    DeepSeekAnswerer,
    StructuredAnswer,
    render_prompt,
    to_draft,
)
from rag.precedence import PrecedenceDecision
from rag.retrieval import RetrievedChunk

CHUNK = RetrievedChunk(
    "fact_sheet:F1:0",
    "fact_sheet",
    "F1",
    "Titre",
    "https://example.test/F1",
    "Texte fictif.",
    "all",
    "official",
    0.5,
    1,
    1,
    fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
)


def test_ids_are_cleaned_and_usage_is_read() -> None:
    structured = StructuredAnswer.model_validate(
        {
            "declined": False,
            "sentences": [{"text": "Une phrase.", "source_ids": [" [fact_sheet:F1:0] "]}],
        }
    )
    draft = to_draft(structured, {"input_tokens": 12, "output_tokens": 3})
    assert draft.sentences[0].chunk_ids == ("fact_sheet:F1:0",)
    assert (draft.prompt_tokens, draft.completion_tokens) == (12, 3)


def test_prompt_lists_sources_and_precedence_instruction() -> None:
    assert PROMPT_PATH.exists()
    agreement = render_prompt("Q ?", "en", [CHUNK], PrecedenceDecision("agreement", "rights"))
    assert "S1 Titre" in agreement and "Answer in English" in agreement
    assert "Franco-Algerian agreement" in agreement
    procedure = render_prompt("Q ?", "fr", [CHUNK], PrecedenceDecision("general", "procedure"))
    assert "about procedure" in procedure and "Answer in French" in procedure
    general = render_prompt("Q ?", "fr", [CHUNK], PrecedenceDecision("general", None))
    assert "Algerian" not in general
    assert "keep every condition, scope limit and prerequisite" in general


def test_source_labels_map_back_to_chunk_ids_and_unknown_labels_stay() -> None:
    structured = StructuredAnswer.model_validate(
        {"declined": False, "sentences": [{"text": "A.", "source_ids": ["S1", "[S1]", "S7"]}]}
    )
    assert to_draft(structured, None, [CHUNK]).sentences[0].chunk_ids == (
        "fact_sheet:F1:0",
        "fact_sheet:F1:0",
        "S7",
    )


def test_deepseek_answerer_parses_json_response_and_usage() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "declined": False,
                                    "sentences": [
                                        {"text": "Texte fictif.", "source_ids": ["S1"]},
                                    ],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 90, "completion_tokens": 15},
            },
        )

    client = httpx2.Client(
        base_url="https://api.deepseek.test", transport=httpx2.MockTransport(handler)
    )
    answerer = DeepSeekAnswerer("key", client=client)
    draft = answerer.answer("Q ?", "fr", [CHUNK], PrecedenceDecision("general", None))
    assert seen[0]["model"] == DEEPSEEK_MODEL
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert draft.model == DEEPSEEK_MODEL
    assert draft.prompt_version == PROMPT_VERSION
    assert draft.sentences[0].chunk_ids == ("fact_sheet:F1:0",)
    assert (draft.prompt_tokens, draft.completion_tokens) == (90, 15)


def test_deepseek_answerer_handles_invalid_json_as_empty_draft() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": "   "}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 2},
            },
        )

    client = httpx2.Client(
        base_url="https://api.deepseek.test", transport=httpx2.MockTransport(handler)
    )
    draft = DeepSeekAnswerer("key", client=client).answer(
        "Q ?", "fr", [CHUNK], PrecedenceDecision("general", None)
    )
    assert draft.declined is False
    assert draft.sentences == []
    assert (draft.prompt_tokens, draft.completion_tokens) == (50, 2)
