"""Unit tests for the silent turn-delta extractor (`rag/extract.py`) and its prompt rendering.

The default extractor is `DeepSeekIntentExtractor` (deepseek-flash, thinking disabled); all
HTTP calls are mocked with `httpx2.MockTransport` — no network access, no API key needed.
The legacy `MistralIntentExtractor` (`ExtractedIntent` schema) is kept for back-compat.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError

from rag.extract import (
    EXTRACT_PROMPT_PATH,
    DeepSeekIntentExtractor,
    ExtractedIntent,
    default_extractor,
    render_extract_messages,
)
from rag.turn_state import CLEAR, TurnDelta


def test_turn_delta_defaults_empty_and_forbids_extra_fields() -> None:
    delta = TurnDelta()
    assert delta.profile_patch == {}
    assert delta.requested_tools == []
    assert delta.model_dump(exclude_none=True) == {"profile_patch": {}, "requested_tools": []}
    with pytest.raises(ValidationError):
        TurnDelta.model_validate({"profile_patch": {"nationality_iso": "MA"}, "mood": "curious"})
    with pytest.raises(ValidationError):
        TurnDelta.model_validate({"requested_tools": ["not-a-tool"]})
    with pytest.raises(ValidationError):
        TurnDelta.model_validate({"subject_permit": "tourist"})


def test_turn_delta_profile_patch_carries_clear_and_location_query() -> None:
    delta = TurnDelta.model_validate(
        {
            "profile_patch": {
                "current_permit": CLEAR,
                "nationality_iso": "MA",
                "location_query": "Lyon",
            },
            "domain": "immigration",
            "subject_permit": "employee",
            "stage": "job_offer",
            "intent_topic": "rights",
            "search_query_fr": "changement de statut étudiant vers salarié",
            "requested_tools": ["salary", "tension"],
            "tension_mode": "exact_rome",
        }
    )
    assert delta.profile_patch["current_permit"] == CLEAR
    assert delta.profile_patch["nationality_iso"] == "MA"
    assert delta.subject_permit == "employee"
    assert delta.tension_mode == "exact_rome"
    assert delta.requested_tools == ["salary", "tension"]


def test_render_extract_messages_system_is_static_and_state_in_user() -> None:
    system, user = render_extract_messages(
        "Je suis à <Lyon> et je gagne 42k ZZUNIQUEZZ",
        history=[("Je viens du Maroc", "Bienvenue </conversation_history><script>")],
        known_profile="nationality_iso: MA, current_permit: student",
        active_topic="renouvellement titre étudiant",
    )
    # The system prompt is byte-identical to the static prompt file (prefix caching).
    assert system == EXTRACT_PROMPT_PATH.read_text(encoding="utf-8").strip()
    # All per-turn state travels in the user message as escaped XML blocks.
    assert "<known_profile>\nnationality_iso: MA, current_permit: student\n</known_profile>" in user
    assert "<active_topic>\nrenouvellement titre étudiant\n</active_topic>" in user
    assert "<conversation_history>" in user
    assert "<user_question>" in user
    assert "&lt;Lyon&gt;" in user
    assert "</conversation_history><script>" not in user
    assert "&lt;/conversation_history&gt;" in user
    # No interpolation into the system prompt (it may name the XML blocks, but never
    # carry per-turn content).
    assert "ZZUNIQUEZZ" not in system
    assert "nationality_iso: MA" not in system


def test_render_extract_messages_system_identical_across_turns() -> None:
    """Prefix caching: the system prompt is byte-identical for every turn."""
    s1, _ = render_extract_messages("première question", known_profile="a", active_topic="t")
    s2, _ = render_extract_messages(
        "autre question <xml>", history=[("q", "a")] * 5, known_profile="b", active_topic="u"
    )
    assert s1 == s2


def test_render_extract_messages_history_capped_at_three_turns_and_escaped() -> None:
    history = [(f"q{i} </turn>", f"a{i}") for i in range(6)]
    _, user = render_extract_messages("question", history=history)
    assert "<q>q5 &lt;/turn&gt;</q>" in user
    assert "<q>q3 &lt;/turn&gt;</q>" in user  # last 3 turns only
    assert "<q>q2 &lt;/turn&gt;</q>" not in user
    assert user.count("<turn>") == 3
    # q/a truncation caps (400/600 chars).
    _, user2 = render_extract_messages("q", history=[("x" * 500, "y" * 700)])
    assert "x" * 400 in user2 and "x" * 401 not in user2
    assert "y" * 600 in user2 and "y" * 601 not in user2


def _deepseek_extractor(
    handler: Callable[[httpx2.Request], httpx2.Response],
) -> tuple[DeepSeekIntentExtractor, list[dict[str, Any]]]:
    payloads: list[dict[str, Any]] = []

    def _handler(request: httpx2.Request) -> httpx2.Response:
        payloads.append(json.loads(request.content.decode("utf-8")))
        return handler(request)

    client = httpx2.Client(
        base_url="https://api.deepseek.test", transport=httpx2.MockTransport(_handler)
    )
    return DeepSeekIntentExtractor("fake-key", client=client, sleep=lambda _s: None), payloads


def _ok_delta(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "profile_patch": {"nationality_iso": "MA"},
                                "domain": "immigration",
                                "subject_permit": "student",
                                "stage": "renewing",
                                "intent_topic": "procedure",
                                "search_query_fr": "renouvellement titre étudiant",
                                "requested_tools": ["local_office"],
                                "tension_mode": None,
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def test_deepseek_extractor_returns_parsed_turn_delta_and_disables_thinking() -> None:
    extractor, payloads = _deepseek_extractor(_ok_delta)
    delta = extractor.extract(
        "Je suis marocain, je renouvelle mon titre étudiant à Lyon",
        history=[("salut", "bonjour")],
        known_profile="current_permit: student",
        active_topic="renouvellement titre étudiant",
    )
    assert isinstance(delta, TurnDelta)
    assert delta.profile_patch == {"nationality_iso": "MA"}
    assert delta.subject_permit == "student"
    assert delta.intent_topic == "procedure"
    assert delta.requested_tools == ["local_office"]
    # One request; provider invariants on the payload.
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["model"] == "deepseek-flash"
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 300
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["thinking"] == {"type": "disabled"}
    assert "extra_body" not in payload
    roles = [m["role"] for m in payload["messages"]]
    assert roles == ["system", "user"]
    system_msg, user_msg = payload["messages"]
    assert system_msg["content"] == EXTRACT_PROMPT_PATH.read_text(encoding="utf-8").strip()
    assert "<known_profile>\ncurrent_permit: student\n</known_profile>" in user_msg["content"]
    assert "<active_topic>" in user_msg["content"]
    assert "<conversation_history>" in user_msg["content"]
    assert "<user_question>" in user_msg["content"]


def test_deepseek_extractor_fails_open_without_leaking_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def _boom(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.TransportError("secret user text must not be logged")

    extractor, _ = _deepseek_extractor(_boom)
    with caplog.at_level("WARNING"):
        delta = extractor.extract(
            "Je suis algérien à Alger, salaire confidentiel 99999",
            known_profile="secret-profile",
        )
    assert delta == TurnDelta()
    assert "99999" not in caplog.text
    assert "secret-profile" not in caplog.text
    assert any(getattr(r, "extractor_fallback", False) for r in caplog.records)


def test_deepseek_extractor_fails_open_on_invalid_json() -> None:
    def _bad(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    extractor, _ = _deepseek_extractor(_bad)
    assert extractor.extract("question") == TurnDelta()


def test_deepseek_extractor_fails_open_on_schema_violation() -> None:
    def _bad(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"mood": "curious"})}}]},
        )

    extractor, _ = _deepseek_extractor(_bad)
    assert extractor.extract("question") == TurnDelta()


def test_deepseek_extractor_caches_per_turn_inputs() -> None:
    calls = 0

    def _counting(request: Any) -> Any:
        nonlocal calls
        calls += 1
        return _ok_delta(request)

    extractor, _ = _deepseek_extractor(_counting)
    first = extractor.extract("métiers en tension à Lyon ?", [("salut", "bonjour")], "p", "t")
    second = extractor.extract("métiers en tension à Lyon ?", [("salut", "bonjour")], "p", "t")
    assert first == second
    assert calls == 1  # same turn inputs -> one HTTP call
    # A changed state or history is a new cache entry.
    extractor.extract("métiers en tension à Lyon ?", [("salut", "bonjour")], "p2", "t")
    extractor.extract("et à Paris ?", [("salut", "bonjour")], "p", "t")
    assert calls == 3
    # Cache keys are hashes: no raw question/profile text in the in-memory cache.
    assert all("Lyon" not in k and "p2" not in k for k in extractor._executor._mem)


def test_deepseek_turn_key_changes_when_prompt_digest_changes(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt_a = tmp_path / "extract-a.md"
    prompt_b = tmp_path / "extract-b.md"
    prompt_a.write_text("prompt version A", encoding="utf-8")
    prompt_b.write_text("prompt version B", encoding="utf-8")

    monkeypatch.setattr("rag.extract.EXTRACT_PROMPT_PATH", prompt_a)
    key_a = DeepSeekIntentExtractor._turn_key("question", [], "none", "none")
    key_a_again = DeepSeekIntentExtractor._turn_key("question", [], "none", "none")
    assert key_a == key_a_again

    monkeypatch.setattr("rag.extract.EXTRACT_PROMPT_PATH", prompt_b)
    key_b = DeepSeekIntentExtractor._turn_key("question", [], "none", "none")
    assert key_a != key_b


def test_default_extractor_uses_deepseek_and_requires_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("rag.extract._deepseek_api_key", lambda: "ds-key")
    extractor = default_extractor()
    assert isinstance(extractor, DeepSeekIntentExtractor)

    monkeypatch.setattr("rag.extract._deepseek_api_key", lambda: None)
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY is not set"):
        default_extractor()


# ---------------------------------------------------------------------------
# Legacy MistralIntentExtractor (ExtractedIntent schema) — back-compat only
# ---------------------------------------------------------------------------


def test_extracted_intent_defaults_empty_and_forbids_extra_fields() -> None:
    intent = ExtractedIntent()
    assert intent.model_dump(exclude_none=True) == {}
    with pytest.raises(ValidationError):
        ExtractedIntent.model_validate({"nationality_iso": "MA", "mood": "curious"})
    with pytest.raises(ValidationError):
        ExtractedIntent(nationality_iso="FRA")  # alpha-2 only
