"""API and graph tests for `GET /locations` and `POST /ask` local prefecture lookup."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from app.ask import (
    CircuitBreaker,
    get_agent,
    get_breaker,
    get_guard,
    get_query_logger,
    log_entry,
)
from app.limits import Admission
from app.locations import (
    DEPARTMENT_TO_REGION,
    LocationSearcher,
    get_location_searcher,
    get_office_lookup,
    match_region_in_text,
    resolve_location_text,
)
from app.main import create_app
from ingestion.annuaire.client import AnnuaireClient, Commune, LocalOffice
from rag.answer import DraftAnswer
from rag.citations import AnswerSentence
from rag.graph import Deps, build_graph
from rag.precedence import PrecedenceDecision
from rag.retrieval import Filters, RetrievalResult, RetrievedChunk
from rag.rules import RuleRow


class _StubGeoClient(AnnuaireClient):
    def search_communes(self, query: str, *, limit: int = 5) -> list[Commune]:
        if "75011" in query or "paris" in query.lower():
            return [Commune("75056", "Paris", "75", ("75011",), "11")]
        if "lyon" in query.lower():
            # No codeRegion from the API: department fallback must resolve the region.
            return [Commune("69123", "Lyon", "69", ("69001",))]
        return []


class _StubOfficeLookup:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def lookup(self, commune_code: str) -> LocalOffice | None:
        self.calls.append(commune_code)
        if commune_code == "93066":
            return LocalOffice(
                commune_code="93066",
                commune_name="Saint-Denis",
                department="93",
                office_id="2048d1b6-749d-42e3-8149-523e75400caf",
                office_name="Sous-préfecture - Saint-Denis",
                office_type="sous_prefecture",
                address="2 rue Catulienne, 93200 Saint-Denis",
                opening_hours=("Lundi-Vendredi: 08:30-12:30",),
                opening_hours_note="Sur rendez-vous",
                phone="01 89 57 30 00",
                website_url="https://www.seine-saint-denis.gouv.fr",
                appointment_url=None,
                contact_form_url=None,
                service_public_url="https://lannuaire.service-public.gouv.fr/idf/93/sp",
                source_updated_at=None,
                fetched_at="2026-12-03",
            )
        return None


class _StubRetriever:
    def retrieve(
        self,
        question: str,
        filters: Filters,
        depth: int = 10,
        query_vector: Sequence[float] | None = None,
        lexical_query: str | None = None,
    ) -> RetrievalResult:
        chunk = RetrievedChunk(
            id="fact_sheet:F2713:0",
            source_type="fact_sheet",
            source_id="F2713",
            authority="official",
            nationality_scope="all",
            title="Travail étudiant",
            url="https://www.service-public.gouv.fr/particuliers/vosdroits/F2713",
            text="Un étudiant étranger peut travailler 964 heures par an.",
            score=0.9,
            lexical_rank=1,
            vector_rank=1,
            in_force_from=None,
            fetched_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        return RetrievalResult(chunks=[chunk], lexical_hits=1, vector_hits=1, embedding_tokens=10)


class _StubAnswerer:
    def answer(
        self,
        question: str,
        lang: str,
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[object] = (),
        dossier: object = None,
        pack_chunk_ids: object = (),
    ) -> DraftAnswer:
        return DraftAnswer(
            declined=False,
            sentences=[
                AnswerSentence(
                    text="Un étudiant étranger peut travailler 964 heures par an.",
                    chunk_ids=("fact_sheet:F2713:0",),
                )
            ],
            model="stub",
            follow_ups=("Quelles sont les démarches pour renouveler mon titre ?",),
        )


class _AllowGuard:
    def admit(
        self,
        ip: str,
        now: Any = None,
        *,
        brand: str = "b2c",
        user_id: int | None = None,
    ) -> Admission:
        return Admission("ok", 0)


def test_get_locations_returns_communes() -> None:
    app = create_app()
    app.dependency_overrides[get_location_searcher] = lambda: LocationSearcher(_StubGeoClient())
    client = TestClient(app)

    res = client.get("/locations", params={"q": "75011"})
    assert res.status_code == 200
    assert res.json() == [
        {
            "code": "75056",
            "name": "Paris",
            "department": "75",
            "postal_codes": ["75011"],
            "region_code": "11",
        }
    ]


def test_resolve_location_text_region_alias_commune_and_department_fallback() -> None:
    searcher = LocationSearcher(_StubGeoClient())

    # Region alias resolves directly with no commune lookup.
    region = resolve_location_text("Île-de-France", searcher)
    assert region is not None
    assert region.commune_code is None
    assert region.region_code == "11"
    assert region.region_name == "Île-de-France"

    alias = resolve_location_text("PACA", searcher)
    assert alias is not None and alias.region_code == "93"

    # Commune hit carries the API Géo codeRegion.
    paris = resolve_location_text("75011", searcher)
    assert paris is not None
    assert paris.commune_code == "75056"
    assert paris.department == "75"
    assert paris.region_code == "11"

    # Commune without codeRegion falls back to DEPARTMENT_TO_REGION (69 -> 84).
    lyon = resolve_location_text("Lyon", searcher)
    assert lyon is not None
    assert lyon.commune_code == "69123"
    assert lyon.region_code == "84"
    assert lyon.region_name == "Auvergne-Rhône-Alpes"

    assert resolve_location_text("nulle part", searcher) is None
    assert resolve_location_text("   ", searcher) is None

    # Spot-check the department map: Corsica, overseas and Île-de-France departments.
    assert DEPARTMENT_TO_REGION["2A"] == "94"
    assert DEPARTMENT_TO_REGION["974"] == "04"
    assert DEPARTMENT_TO_REGION["93"] == "11"


def test_department_to_region_covers_every_department() -> None:
    """The fallback map must cover all 101 departments with the official INSEE regions."""
    expected: dict[str, str] = {}
    for region, departments in {
        "84": ("01", "03", "07", "15", "26", "38", "42", "43", "63", "69", "73", "74"),
        "32": ("02", "59", "60", "62", "80"),
        "44": ("08", "10", "51", "52", "54", "55", "57", "67", "68", "88"),
        "28": ("14", "27", "50", "61", "76"),
        "24": ("18", "28", "36", "37", "41", "45"),
        "75": ("16", "17", "19", "23", "24", "33", "40", "47", "64", "79", "86", "87"),
        "27": ("21", "25", "39", "58", "70", "71", "89", "90"),
        "53": ("22", "29", "35", "56"),
        "52": ("44", "49", "53", "72", "85"),
        "76": ("09", "11", "12", "30", "31", "32", "34", "46", "48", "65", "66", "81", "82"),
        "93": ("04", "05", "06", "13", "83", "84"),
        "94": ("2A", "2B"),
        "11": ("75", "77", "78", "91", "92", "93", "94", "95"),
        "01": ("971",),
        "02": ("972",),
        "03": ("973",),
        "04": ("974",),
        "06": ("976",),
    }.items():
        expected.update(dict.fromkeys(departments, region))

    assert expected == DEPARTMENT_TO_REGION
    # Previously wrong or missing entries.
    assert DEPARTMENT_TO_REGION["90"] == "27"  # Territoire de Belfort is BFC, not Grand Est.
    assert DEPARTMENT_TO_REGION["15"] == "84"  # Cantal
    assert DEPARTMENT_TO_REGION["63"] == "84"  # Puy-de-Dôme
    assert DEPARTMENT_TO_REGION["24"] == "75"  # Dordogne
    assert DEPARTMENT_TO_REGION["33"] == "75"  # Gironde
    assert DEPARTMENT_TO_REGION["66"] == "76"  # Pyrénées-Orientales
    assert DEPARTMENT_TO_REGION["11"] == "76"  # Aude (11 is a department, not IdF)


def test_match_region_in_text_finds_aliases_in_free_text() -> None:
    assert match_region_in_text("Quels métiers en tension en Bretagne ?") == ("53", "Bretagne")
    assert match_region_in_text("je cherche plutôt en idf") == ("11", "Île-de-France")
    assert match_region_in_text("ÎLE-DE-FRANCE") == ("11", "Île-de-France")
    assert match_region_in_text("quel temps fait-il demain") is None
    assert match_region_in_text("") is None


def test_ask_with_and_without_commune_code() -> None:
    office_lookup = _StubOfficeLookup()
    graph = build_graph(Deps(_StubRetriever(), _StubAnswerer(), local_office=office_lookup))
    logged: list[dict[str, object]] = []

    app = create_app()
    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_guard] = lambda: _AllowGuard()
    app.dependency_overrides[get_breaker] = lambda: CircuitBreaker()
    app.dependency_overrides[get_query_logger] = lambda: logged.append
    client = TestClient(app)

    # Without commune_code -> next_question prompts for city/postal code, local_office is null.
    res_no_loc = client.post(
        "/ask",
        json={"question": "Combien d'heures un étudiant peut-il travailler ?", "lang": "fr"},
    )
    assert res_no_loc.status_code == 200
    body_no_loc = res_no_loc.json()
    assert body_no_loc["local_office"] is None
    assert body_no_loc["next_question"] is not None
    assert "code postal" in body_no_loc["next_question"]

    # With commune_code -> local_office card returned, next_question is null, not logged.
    res_loc = client.post(
        "/ask",
        json={
            "question": "Combien d'heures un étudiant peut-il travailler ?",
            "lang": "fr",
            "commune_code": "93066",
        },
    )
    assert res_loc.status_code == 200
    body_loc = res_loc.json()
    assert body_loc["local_office"]["office_name"] == "Sous-préfecture - Saint-Denis"
    assert body_loc["next_question"] is None
    assert office_lookup.calls == ["93066"]

    # Privacy check: commune_code never appears in query_logs, only boolean local_office_hit.
    assert len(logged) == 2
    assert logged[0]["eval_flags"]["local_office_hit"] is False  # type: ignore[index]
    assert logged[1]["eval_flags"]["local_office_hit"] is True  # type: ignore[index]
    assert "93066" not in str(logged[1])

    # Invalid commune_code -> 422
    res_bad = client.post(
        "/ask",
        json={"question": "Combien d'heures travailler ?", "commune_code": "invalid"},
    )
    assert res_bad.status_code == 422


def test_log_entry_local_office_hit_flag() -> None:
    entry = log_entry(
        {"response": {"kind": "answer", "local_office": {"office_name": "Préfecture"}}},
        stage="working",
        latency_ms=100,
    )
    assert entry["eval_flags"]["local_office_hit"] is True


def test_get_location_office_returns_prefecture_without_llm() -> None:
    office_lookup = _StubOfficeLookup()
    app = create_app()
    app.dependency_overrides[get_office_lookup] = lambda: office_lookup
    client = TestClient(app)

    ok = client.get("/locations/93066/office")
    assert ok.status_code == 200
    assert ok.json()["office_name"] == "Sous-préfecture - Saint-Denis"
    assert office_lookup.calls == ["93066"]

    missing = client.get("/locations/75056/office")
    assert missing.status_code == 404

    invalid = client.get("/locations/not-a-code/office")
    assert invalid.status_code == 422
