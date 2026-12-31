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


EXPIRED_URL = "https://www.service-public.gouv.fr/particuliers/vosdroits/F31969"


def test_expired_permit_links_put_difficulties_sheet_first() -> None:
    links = texts.handoff_links("expired_permit", "en")
    assert [link["url"] for link in links] == [EXPIRED_URL, *DEFAULT_URLS]
    assert all(link["url"] != OQTF_URL for link in links)


TELERECOURS_URL = "https://citoyens.telerecours.fr/"


def test_refusal_appeal_links_put_difficulties_and_telerecours_first() -> None:
    links = texts.handoff_links("refusal_appeal", "fr")
    assert [link["url"] for link in links] == [EXPIRED_URL, TELERECOURS_URL, *DEFAULT_URLS]
    assert all(link["url"] != OQTF_URL for link in links)
    links_en = texts.handoff_links("refusal_appeal", "en")
    assert [link["url"] for link in links_en] == [EXPIRED_URL, TELERECOURS_URL, *DEFAULT_URLS]
    assert "administrative court" in links_en[1]["label"]


def test_detention_gets_the_shared_defaults_only() -> None:
    links = texts.handoff_links("detention", "fr")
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


@pytest.mark.parametrize(
    ("question", "expected_lang", "expected_conf"),
    [
        (
            "Does a Diplôme d'ingénieur accredited by the CTI count as grade de master "
            "for Talent - salarié qualifié eligibility?",
            "en",
            True,
        ),
        ("Can I travel outside Schengen with a récépissé while waiting?", "en", True),
        ("Am I exempt from opposabilité de l'emploi with a master's degree?", "en", True),
        ("Je suis algérien et je veux renouveler ma carte étudiant", "fr", True),
        ("je renouvle, comment?", "fr", True),
        ("récépissé renouvellement", "fr", True),
        ("VLS-TS", "fr", False),
        ("¿Puedo trabajar con un visado de estudiante?", "fr", False),
    ],
)
def test_detect_lang_with_confidence_handles_mixed_english_and_french_legal_terms(
    question: str, expected_lang: texts.Lang, expected_conf: bool
) -> None:
    assert texts.detect_lang_with_confidence(question, "fr") == (expected_lang, expected_conf)


def test_texts_yaml_validates_against_pydantic_schema() -> None:
    cfg = texts.load_texts()
    assert cfg.status == "approved"
    assert "default" in cfg.handoff_links
    # Dict helper remains compatible with validated schema.
    raw = texts.texts()
    assert raw["notices"]["not_legal_advice"]["fr"] == cfg.notices.not_legal_advice.fr


def test_texts_config_rejects_unknown_keys_missing_en_and_mismatched_placeholders() -> None:
    import copy

    from pydantic import ValidationError

    base = texts.load_texts().model_dump(mode="python")

    with_extra_notice = copy.deepcopy(base)
    with_extra_notice["notices"]["typo_notice"] = {"fr": "x", "en": "y"}
    with pytest.raises(ValidationError):
        texts.TextsConfig.model_validate(with_extra_notice)

    with_extra_root = copy.deepcopy(base)
    with_extra_root["unexpected_key"] = True
    with pytest.raises(ValidationError):
        texts.TextsConfig.model_validate(with_extra_root)

    missing_en = copy.deepcopy(base)
    del missing_en["notices"]["personal"]["en"]
    with pytest.raises(ValidationError):
        texts.TextsConfig.model_validate(missing_en)

    mismatched_placeholder = copy.deepcopy(base)
    mismatched_placeholder["notices"]["unindexed_bilateral_agreement"]["en"] = (
        "No placeholder here."
    )
    with pytest.raises(ValidationError, match="mismatched placeholders"):
        texts.TextsConfig.model_validate(mismatched_placeholder)
