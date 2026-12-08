"""Official institutional recourse links attached to urgent handoff responses."""

import pytest

from guardrails import texts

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
