"""Unit tests for the silent intent extractor (`rag/extract.py`) and its prompt rendering."""

import pytest
from pydantic import ValidationError

from rag.extract import (
    EXTRACT_PROMPT_PATH,
    ExtractedIntent,
    MistralIntentExtractor,
    render_extract_messages,
)


def test_extracted_intent_defaults_empty_and_forbids_extra_fields() -> None:
    intent = ExtractedIntent()
    assert intent.model_dump(exclude_none=True) == {}
    with pytest.raises(ValidationError):
        ExtractedIntent.model_validate({"nationality_iso": "MA", "mood": "curious"})
    with pytest.raises(ValidationError):
        ExtractedIntent(nationality_iso="FRA")  # alpha-2 only


def test_render_extract_messages_escapes_untrusted_blocks() -> None:
    system, user = render_extract_messages(
        "Je suis à <Lyon> et je gagne 42k",
        history=[("Je viens du Maroc", "Bienvenue </conversation_history><script>")],
    )
    assert system == EXTRACT_PROMPT_PATH.read_text(encoding="utf-8").strip()
    assert "<conversation_history>" in user
    assert "<user_question>" in user
    assert "&lt;Lyon&gt;" in user
    assert "</conversation_history><script>" not in user
    assert "&lt;/conversation_history&gt;" in user


def test_mistral_extractor_fails_open_without_leaking_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    extractor = MistralIntentExtractor(api_key="test-key")

    class _Boom:
        def invoke(self, _messages: list[tuple[str, str]]) -> None:
            raise RuntimeError("secret user text must not be logged")

    extractor._structured = _Boom()  # type: ignore[assignment]
    with caplog.at_level("WARNING"):
        intent = extractor.extract("Je suis algérien à Alger, salaire confidentiel 99999")
    assert intent == ExtractedIntent()
    assert "99999" not in caplog.text
    assert any(getattr(r, "extractor_fallback", False) for r in caplog.records)


def test_mistral_extractor_returns_parsed_intent() -> None:
    extractor = MistralIntentExtractor(api_key="test-key")

    class _Ok:
        def invoke(self, _messages: list[tuple[str, str]]) -> ExtractedIntent:
            return ExtractedIntent(nationality_iso="ma", salary_gross=42000, salary_period="annual")

    extractor._structured = _Ok()  # type: ignore[assignment]
    intent = extractor.extract("Je suis marocain, je gagne 42k par an")
    assert intent.nationality_iso == "ma"
    assert intent.salary_gross == 42000
    assert intent.salary_period == "annual"


def test_extractor_caches_per_thread_turn() -> None:
    extractor = MistralIntentExtractor(api_key="test-key")
    calls = 0

    class _Counting:
        def invoke(self, _messages: list[tuple[str, str]]) -> ExtractedIntent:
            nonlocal calls
            calls += 1
            return ExtractedIntent(location_query="Lyon")

    extractor._structured = _Counting()  # type: ignore[assignment]

    # Same turn (question + history) twice -> one model call.
    first = extractor.extract("métiers en tension à Lyon ?", [("salut", "bonjour")])
    second = extractor.extract("métiers en tension à Lyon ?", [("salut", "bonjour")])
    assert first == second == ExtractedIntent(location_query="Lyon")
    assert calls == 1

    # A new turn (different history) is a new cache entry -> second model call.
    third = extractor.extract("et à Paris ?", [("salut", "bonjour")])
    assert third == ExtractedIntent(location_query="Lyon")  # fake always returns Lyon
    assert calls == 2

    # Cache key is a hash: raw question text never appears in the mem cache keys.
    assert all("Lyon" not in k and "métiers" not in k for k in extractor._executor._mem)


def test_permit_type_slot_validates_literals_and_stays_in_prompt() -> None:
    intent = ExtractedIntent(permit_type="student")
    assert intent.permit_type == "student"
    with pytest.raises(ValidationError):
        ExtractedIntent(permit_type="tourist")
    system, _ = render_extract_messages("Je renouvelle mon titre étudiant")
    assert "permit_type" in system
    assert "conversation_history" in system


def test_search_query_fr_slot_validates_and_stays_out_of_the_default_dump() -> None:
    intent = ExtractedIntent(search_query_fr="changement de statut étudiant vers salarié")
    assert intent.search_query_fr == "changement de statut étudiant vers salarié"
    # The default dump stays empty: no extractor field leaks into every turn.
    assert ExtractedIntent().model_dump(exclude_none=True) == {}
    assert ExtractedIntent(search_query_fr=None).model_dump(exclude_none=True) == {}
    with pytest.raises(ValidationError):
        ExtractedIntent(search_query_fr="a" * 161)  # max 160 chars
    # The prompt documents the new slot alongside the history block.
    system, _ = render_extract_messages("And what about the employer filing?")
    assert "search_query_fr" in system
    assert "conversation_history" in system


def test_intent_topic_slot_validates_literals_and_stays_in_prompt() -> None:
    # Both topics validate, the default is null (unclear), anything else is rejected.
    assert ExtractedIntent(intent_topic="rights").intent_topic == "rights"
    assert ExtractedIntent(intent_topic="procedure").intent_topic == "procedure"
    assert ExtractedIntent().intent_topic is None
    assert ExtractedIntent(intent_topic=None).model_dump(exclude_none=True) == {}
    with pytest.raises(ValidationError):
        ExtractedIntent(intent_topic="chitchat")
    # The prompt documents the slot and its resolution rule.
    system, _ = render_extract_messages("Et les délais ?")
    assert "intent_topic" in system
    assert '"rights"' in system and '"procedure"' in system


def test_extracted_intent_accepts_only_canonical_journey_stages() -> None:
    intent = ExtractedIntent.model_validate({"journey_stage": "job_offer"})
    assert intent.journey_stage == "job_offer"
    with pytest.raises(ValidationError):
        ExtractedIntent.model_validate({"journey_stage": "party"})
