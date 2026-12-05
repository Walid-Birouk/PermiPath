"""Unit tests for `ingestion.annuaire.client` and `ingestion.annuaire.check` (mocked HTTP)."""

import json
from typing import Any

import httpx2
import pytest

from ingestion.annuaire.check import EXIT_OK, main
from ingestion.annuaire.client import (
    FRENCH_REGIONS,
    AnnuaireApiError,
    AnnuaireClient,
    _normalize_region_key,
)

_VAUCLUSE_RECORD: dict[str, Any] = {
    "id": "55e56746-59d1-4cb5-8b4a-136171fb5784",
    "nom": "Préfecture - Vaucluse",
    "date_modification_datetime": "2026-11-26T12:00:15+00:00",
    "commentaire_plage_ouverture": "Uniquement sur rendez-vous",
    "formulaire_contact": "https://www.vaucluse.gouv.fr/Nous-contacter",
    "url_service_public": (
        "https://lannuaire.service-public.gouv.fr/provence-alpes-cote-d-azur/"
        "vaucluse/55e56746-59d1-4cb5-8b4a-136171fb5784"
    ),
    "plage_ouverture": json.dumps(
        [
            {
                "nom_jour_debut": "Lundi",
                "nom_jour_fin": "Lundi",
                "valeur_heure_debut_1": "08:30:00",
                "valeur_heure_fin_1": "11:30:00",
                "valeur_heure_debut_2": "",
                "valeur_heure_fin_2": "",
                "commentaire": "",
            },
            {
                "nom_jour_debut": "Mardi",
                "nom_jour_fin": "Jeudi",
                "valeur_heure_debut_1": "08:30:00",
                "valeur_heure_fin_1": "11:30:00",
                "valeur_heure_debut_2": "13:30:00",
                "valeur_heure_fin_2": "16:30:00",
                "commentaire": "",
            },
        ]
    ),
    "site_internet": json.dumps(
        [
            {"libelle": "", "valeur": "https://www.vaucluse.gouv.fr/"},
            {
                "libelle": "Consultez nos services disponibles pour prise de rendez-vous en ligne",
                "valeur": "https://www.vaucluse.gouv.fr/Prendre-un-rendez-vous-en-ligne",
            },
        ]
    ),
    "telephone": json.dumps([{"valeur": "04 88 17 84 84", "description": ""}]),
    "adresse": json.dumps(
        [
            {
                "type_adresse": "Adresse",
                "complement1": "",
                "complement2": "",
                "numero_voie": "2 avenue de la Folie",
                "code_postal": "84000",
                "nom_commune": "Avignon",
            },
            {
                "type_adresse": "Adresse postale",
                "numero_voie": "2 avenue de la Folie",
                "code_postal": "84905",
                "nom_commune": "Avignon Cedex 9",
            },
        ]
    ),
}


def _mock_client(routes: dict[str, tuple[int, Any]]) -> httpx2.Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        url_str = str(request.url)
        for key, (status, body) in routes.items():
            if key in url_str:
                return httpx2.Response(status, json=body)
        return httpx2.Response(404, json={"error": f"unmocked: {url_str}"})

    return httpx2.Client(transport=httpx2.MockTransport(handler))


def test_search_communes_by_postal_and_name() -> None:
    http = _mock_client(
        {
            "codePostal=84000": (
                200,
                [
                    {
                        "nom": "Avignon",
                        "code": "84007",
                        "codeDepartement": "84",
                        "codeRegion": "93",
                        "codesPostaux": ["84000", "84140"],
                    }
                ],
            ),
            "nom=Lyon": (
                200,
                [
                    {
                        "nom": "Lyon",
                        "code": "69123",
                        "codeDepartement": "69",
                        "codesPostaux": ["69001"],
                    }
                ],
            ),
        }
    )
    with AnnuaireClient(http=http) as client:
        by_postal = client.search_communes("84000")
        assert len(by_postal) == 1
        assert by_postal[0].code == "84007"
        assert by_postal[0].postal_codes == ("84000", "84140")
        assert by_postal[0].region_code == "93"

        by_name = client.search_communes("Lyon")
        assert by_name[0].code == "69123"
        assert by_name[0].region_code is None


def test_resolve_standard_prefecture_parses_real_opendatasoft_shape() -> None:
    http = _mock_client(
        {
            "/communes/84007": (
                200,
                {
                    "nom": "Avignon",
                    "code": "84007",
                    "codeDepartement": "84",
                    "codesPostaux": ["84000"],
                },
            ),
            "competence-geographique": (
                200,
                {
                    "results": [
                        {
                            "code_insee_commune": "84007",
                            "code_type_service_local": "prefecture",
                            "id_service_local": json.dumps([_VAUCLUSE_RECORD["id"]]),
                        }
                    ]
                },
            ),
            "api-lannuaire-administration/records": (200, {"results": [_VAUCLUSE_RECORD]}),
        }
    )
    with AnnuaireClient(http=http) as client:
        office = client.resolve_local_office("84007", fetched_at="2026-12-03")

    assert office is not None
    assert office.office_type == "prefecture"
    assert office.office_name == "Préfecture - Vaucluse"
    assert office.address == "2 avenue de la Folie, 84000 Avignon"
    assert office.phone == "04 88 17 84 84"
    assert office.website_url == "https://www.vaucluse.gouv.fr/"
    assert office.appointment_url == "https://www.vaucluse.gouv.fr/Prendre-un-rendez-vous-en-ligne"
    assert office.opening_hours == (
        "Lundi: 08:30-11:30",
        "Mardi-Jeudi: 08:30-11:30, 13:30-16:30",
    )
    assert office.opening_hours_note == "Uniquement sur rendez-vous"
    assert office.fallback_prefecture is None


def test_resolve_sous_prefecture_attaches_fallback_prefecture() -> None:
    sous_pref_id = "11111111-1111-4111-8111-111111111111"
    pref_id = "22222222-2222-4222-8222-222222222222"
    http = _mock_client(
        {
            "/communes/93066": (
                200,
                {
                    "nom": "Saint-Denis",
                    "code": "93066",
                    "codeDepartement": "93",
                    "codesPostaux": ["93200"],
                },
            ),
            "competence-geographique": (
                200,
                {
                    "results": [
                        {
                            "code_insee_commune": "93066",
                            "code_type_service_local": "prefecture",
                            "id_service_local": json.dumps([pref_id]),
                        },
                        {
                            "code_insee_commune": "93066",
                            "code_type_service_local": "sous_pref",
                            "id_service_local": json.dumps([sous_pref_id]),
                        },
                    ]
                },
            ),
            sous_pref_id: (
                200,
                {
                    "results": [
                        {
                            "id": sous_pref_id,
                            "nom": "Sous-préfecture de Saint-Denis",
                            "url_service_public": "https://lannuaire.service-public.gouv.fr/idf/93/sp",
                        }
                    ]
                },
            ),
            pref_id: (
                200,
                {
                    "results": [
                        {
                            "id": pref_id,
                            "nom": "Préfecture de la Seine-Saint-Denis",
                            "url_service_public": "https://lannuaire.service-public.gouv.fr/idf/93/pref",
                        }
                    ]
                },
            ),
        }
    )
    with AnnuaireClient(http=http) as client:
        office = client.resolve_local_office("93066", fetched_at="2026-12-03")

    assert office is not None
    assert office.office_type == "sous_prefecture"
    assert office.office_name == "Sous-préfecture de Saint-Denis"
    assert office.fallback_prefecture is not None
    assert office.fallback_prefecture.name == "Préfecture de la Seine-Saint-Denis"


def test_resolve_paris_prefers_prefecture_police() -> None:
    pp_id = "33333333-3333-4333-8333-333333333333"
    pref_id = "44444444-4444-4444-8444-444444444444"
    http = _mock_client(
        {
            "/communes/75056": (
                200,
                {
                    "nom": "Paris",
                    "code": "75056",
                    "codeDepartement": "75",
                    "codesPostaux": ["75001"],
                },
            ),
            "competence-geographique": (
                200,
                {
                    "results": [
                        {
                            "code_insee_commune": "75056",
                            "code_type_service_local": "prefecture",
                            "id_service_local": json.dumps([pref_id]),
                        },
                        {
                            "code_insee_commune": "75056",
                            "code_type_service_local": "paris_ppp",
                            "id_service_local": json.dumps([pp_id]),
                        },
                    ]
                },
            ),
            pp_id: (
                200,
                {
                    "results": [
                        {
                            "id": pp_id,
                            "nom": "Préfecture de police de Paris",
                            "url_service_public": "https://lannuaire.service-public.gouv.fr/idf/paris/pp",
                        }
                    ]
                },
            ),
            pref_id: (
                200,
                {
                    "results": [
                        {
                            "id": pref_id,
                            "nom": "Préfecture de Paris",
                            "url_service_public": "https://lannuaire.service-public.gouv.fr/idf/paris/pref",
                        }
                    ]
                },
            ),
        }
    )
    with AnnuaireClient(http=http) as client:
        office = client.resolve_local_office("75056", fetched_at="2026-12-03")

    assert office is not None
    assert office.office_type == "prefecture_police"
    assert office.office_name == "Préfecture de police de Paris"


def test_invalid_commune_code_and_unsafe_urls_are_rejected() -> None:
    called = False

    def fail_if_called(request: httpx2.Request) -> httpx2.Response:
        nonlocal called
        called = True
        return httpx2.Response(500)

    http = httpx2.Client(transport=httpx2.MockTransport(fail_if_called))
    with AnnuaireClient(http=http) as client:
        assert client.resolve_local_office('75056" OR 1=1') is None
        assert not called

    malicious_record = {
        **_VAUCLUSE_RECORD,
        "nom": "Préfecture\x00\u200b - Test",
        "site_internet": json.dumps([{"libelle": "", "valeur": "javascript:alert(1)"}]),
        "formulaire_contact": "http://insecure.example.com",
    }
    http2 = _mock_client(
        {
            "/communes/84007": (
                200,
                {
                    "nom": "Avignon",
                    "code": "84007",
                    "codeDepartement": "84",
                    "codesPostaux": ["84000"],
                },
            ),
            "competence-geographique": (
                200,
                {
                    "results": [
                        {
                            "code_insee_commune": "84007",
                            "code_type_service_local": "prefecture",
                            "id_service_local": json.dumps([_VAUCLUSE_RECORD["id"]]),
                        }
                    ]
                },
            ),
            "api-lannuaire-administration/records": (200, {"results": [malicious_record]}),
        }
    )
    with AnnuaireClient(http=http2) as client:
        office = client.resolve_local_office("84007", fetched_at="2026-12-03")

    assert office is not None
    assert office.office_name == "Préfecture - Test"
    assert office.website_url is None
    assert office.contact_form_url is None


def test_http_500_raises_annuaire_api_error() -> None:
    http = _mock_client({"/communes/84007": (500, {"error": "down"})})
    with AnnuaireClient(http=http) as client, pytest.raises(AnnuaireApiError):
        client.resolve_local_office("84007")


def test_check_cli_runs_end_to_end(capsys: pytest.CaptureFixture[str]) -> None:
    http = _mock_client(
        {
            "codePostal=84000": (
                200,
                [
                    {
                        "nom": "Avignon",
                        "code": "84007",
                        "codeDepartement": "84",
                        "codesPostaux": ["84000"],
                    }
                ],
            ),
            "/communes/84007": (
                200,
                {
                    "nom": "Avignon",
                    "code": "84007",
                    "codeDepartement": "84",
                    "codesPostaux": ["84000"],
                },
            ),
            "competence-geographique": (
                200,
                {
                    "results": [
                        {
                            "code_insee_commune": "84007",
                            "code_type_service_local": "prefecture",
                            "id_service_local": json.dumps([_VAUCLUSE_RECORD["id"]]),
                        }
                    ]
                },
            ),
            "api-lannuaire-administration/records": (200, {"results": [_VAUCLUSE_RECORD]}),
        }
    )
    code = main(["--postal", "84000"], http=http)
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Préfecture - Vaucluse" in out
    assert "Prendre-un-rendez-vous-en-ligne" in out


def test_french_regions_covers_all_18_regions_with_normalized_aliases() -> None:
    assert len({code for code, _ in FRENCH_REGIONS.values()}) == 18
    assert FRENCH_REGIONS[_normalize_region_key("Île-de-France")] == ("11", "Île-de-France")
    assert FRENCH_REGIONS[_normalize_region_key("paca")] == ("93", "Provence-Alpes-Côte d'Azur")
    auvergne = _normalize_region_key("Auvergne-Rhône-Alpes")
    assert FRENCH_REGIONS[auvergne] == ("84", "Auvergne-Rhône-Alpes")
    assert FRENCH_REGIONS[_normalize_region_key("La Réunion")] == ("04", "La Réunion")
