"""Official institutional recourse links attached to urgent handoff responses, and
human-readable topic labels for every scope reason."""

import re

import pytest

from guardrails import scope, texts

OQTF_URL = "https://www.service-public.gouv.fr/particuliers/vosdroits/F18362"
DEFAULT_URLS = [
    "https://www.aidejuridictionnelle.justice.fr/",
    "https://www.defenseurdesdroits.fr/",
    "https://cnb.avocat.fr/annuaire-des-avocats-de-france",
]


def test_oqtf_links_put_the_topic_sheet_first_then_the_shared_defaults_fr() -> None:
    links = texts.handoff_links("oqtf", "fr")
    assert [link["url"] for link in links] == [OQTF_URL, *DEFAULT_URLS]
    assert links[0]["label"] == (
        "Service-Public — Obligation de quitter le territoire français (OQTF)"
    )
    assert all(link["label"] and link["url"].startswith("https://") for link in links)


def test_oqtf_links_put_the_topic_sheet_first_then_the_shared_defaults_en() -> None:
    links = texts.handoff_links("oqtf", "en")
    assert [link["url"] for link in links] == [OQTF_URL, *DEFAULT_URLS]
    assert links[0]["label"] == "Service-Public — Order to leave French territory (OQTF)"
    assert all(link["label"] and link["url"].startswith("https://") for link in links)


@pytest.mark.parametrize("topic", ["refusal_appeal", "expired_permit", "detention"])
def test_other_urgent_topics_get_the_shared_defaults_only(topic: str) -> None:
    links = texts.handoff_links(topic, "fr")
    assert [link["url"] for link in links] == DEFAULT_URLS
    assert all(link["url"] != OQTF_URL for link in links)


# Every reason the backend can emit: the scope.py regex categories plus the Jev handoff
# override hardcoded in rag/graph.py's route node ("jev_refusal_appeal").
ALL_SCOPE_REASONS = (
    *scope.HANDOFF.keys(),
    *scope.OUT_OF_SCOPE.keys(),
    *scope.IMMUTABLE_REFUSE.keys(),
    "prompt_injection",
    "jev_refusal_appeal",
)
SNAKE_CASE = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")


@pytest.mark.parametrize("reason", ALL_SCOPE_REASONS)
@pytest.mark.parametrize("lang", ["fr", "en"])
def test_every_scope_reason_renders_a_human_label_not_a_raw_slug(
    reason: str, lang: texts.Lang
) -> None:
    """`texts.response` falls back to the raw slug when `topics:` has no entry, so a missing
    label would leak identifiers like `jev_refusal_appeal` into the user-facing handoff or
    refuse sentence. Every emitted reason must resolve to a human label in both languages."""
    for kind in ("handoff", "refuse"):
        rendered = texts.response(kind, lang, reason)
        assert not SNAKE_CASE.search(rendered), (kind, lang, reason, rendered)
        assert "jev_" not in rendered, (kind, lang, reason, rendered)
