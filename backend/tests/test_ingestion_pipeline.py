"""Manifest validation and pipeline loaders over mocked HTTP. Recorded responses and sheets are
Légifrance / Service-Public.gouv.fr (DILA, Licence Ouverte 2.0); synthetic article texts are
placeholders, not legal content."""

import copy
import io
import json
import typing
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import httpx2
import pytest
import yaml

from db.models import JOURNEY_STAGES
from ingestion import __main__ as cli
from ingestion.legifrance.client import LegifranceClient
from ingestion.legifrance.settings import PisteEndpoints
from ingestion.manifest import MANIFEST_PATH, JourneyStage, Manifest, load_manifest
from ingestion.pipeline import (
    load_case_law,
    load_fact_sheets,
    load_laws,
    load_treaties,
    read_sheets,
)

FIXTURES = Path(__file__).parent / "fixtures"
ENDPOINTS = PisteEndpoints(oauth_url="https://oauth.test/token", api_url="https://api.test/lf")
ON = date(2026, 11, 27)
L422_IDS = {
    "LEGIARTI000042776689": ("LEGIARTI000042771654", "L422-1"),
    "LEGIARTI000042776687": ("LEGIARTI000042771656", "L422-2"),
    "LEGIARTI000042776685": ("LEGIARTI000042771658", "L422-3"),
}
THIRD_AMENDMENT = "JORFTEXT000000599731"
DECISION = "CETATEXT000053612496"
ANNEX_CITED_ID = "LEGIARTI000043472320"
"""Version 2.0 of Annexe 10, the id cited by the sheets; the fixture is version 5.0."""
ANNEX_IN_FORCE_ID = "LEGIARTI000049820920"


def _json(path: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / path).read_text(encoding="utf-8"))
    return data


def _manifest(**overrides: Any) -> Manifest:
    data: dict[str, Any] = {
        "version": 1,
        "fact_sheets": {
            "feed_url": "https://feed.test/vosdroits.zip",
            "sheets": [
                {"id": "F2231", "title": "T", "journey_stages": ["arriving", "renewing"]},
                {
                    "id": "F2733",
                    "title": "T",
                    "journey_stages": ["working"],
                    "nationality_scope": "algerian",
                },
            ],
        },
        "laws": {
            "codes": [
                {
                    "text_id": "LEGITEXT000006070158",
                    "label": "CESEDA",
                    "title": "Code de l'entrée et du séjour des étrangers et du droit d'asile",
                }
            ]
        },
        "treaties": {
            "texts": [
                {"jorf_cid": THIRD_AMENDMENT, "title": "3e avenant", "status": "included"},
                {"jorf_cid": "JORFTEXT000000694290", "title": "Accord", "status": "pending"},
            ]
        },
    }
    data.update(overrides)
    return Manifest.model_validate(data)


def _feed(*sheet_ids: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for sheet_id in sheet_ids:
            path = FIXTURES / "service_public" / f"{sheet_id}.xml"
            archive.writestr(f"{sheet_id}.xml", path.read_bytes())
    return buffer.getvalue()


def _article(article_id: str) -> dict[str, Any]:
    recorded = _json("legifrance/consult_getArticle.json")
    if article_id == "LEGIARTI000042776689":
        return recorded
    cid, num = L422_IDS[article_id]
    payload = copy.deepcopy(recorded)
    payload["article"].update(
        id=article_id, cid=cid, num=num, texte=f"Texte de test ({num}).", nota=None
    )
    payload["article"]["articleVersions"] = []
    return payload


def _annex(article_id: str) -> dict[str, Any]:
    payload = _json("legifrance/consult_getArticle_annex10.json")
    if article_id == ANNEX_CITED_ID:
        # Period of version 2.0, from the recorded `articleVersions`.
        payload["article"].update(
            id=article_id, etat="MODIFIE", dateDebut=1620000000000, dateFin=1652313600000
        )
    return payload


class FakeLegifrance:
    def __init__(self) -> None:
        self.article_requests: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url == ENDPOINTS.oauth_url:
            return httpx2.Response(200, json={"access_token": "t", "expires_in": 3600})
        path = request.url.path.removeprefix("/lf/")
        body = json.loads(request.content)
        if path == "consult/legi/tableMatieres":
            return httpx2.Response(200, json=_json("legifrance/consult_legi_tableMatieres.json"))
        if path == "consult/getArticle":
            self.article_requests.append(body["id"])
            if body["id"] in L422_IDS:
                return httpx2.Response(200, json=_article(body["id"]))
            if body["id"] in (ANNEX_CITED_ID, ANNEX_IN_FORCE_ID):
                return httpx2.Response(200, json=_annex(body["id"]))
        if path == "consult/juri" and body["textId"] == DECISION:
            return httpx2.Response(200, json=_json(f"legifrance/consult_juri_{DECISION}.json"))
        if path == "consult/juri":
            return httpx2.Response(200, json={"text": None, "dereferenced": False})
        if path == "consult/jorf" and body["textCid"] == THIRD_AMENDMENT:
            return httpx2.Response(
                200, json=_json(f"legifrance/consult_jorf_{THIRD_AMENDMENT}.json")
            )
        return httpx2.Response(404, text="no fixture")


def _client(fake: FakeLegifrance) -> LegifranceClient:
    http = httpx2.Client(transport=httpx2.MockTransport(fake))
    return LegifranceClient(ENDPOINTS, "id", "secret", http=http, sleep=lambda _: None)


def test_repository_manifest_is_valid() -> None:
    manifest = load_manifest()
    ids = [s.id for s in manifest.fact_sheets.sheets]
    assert len(ids) == len(set(ids))
    assert not set(ids) & {s.id for s in manifest.fact_sheets.excluded}
    code_ids = [c.text_id for c in manifest.laws.codes]
    assert code_ids[:3] == [
        "LEGITEXT000006070158",
        "LEGITEXT000006072050",
        "LEGITEXT000006070721",
    ]
    by_id = {s.id: s for s in manifest.fact_sheets.sheets}
    assert by_id["F2213"].domain == "civil_status"
    assert by_id["F2651"].nationality_scope == "eu_eea"
    treaty_scopes = {t.jorf_cid: t.nationality_scope for t in manifest.treaties.texts}
    # JORF ids corrected 2026-12-10 against live consult/jorf metadata.
    assert treaty_scopes["JORFTEXT000000546208"] == "moroccan"
    assert treaty_scopes["JORFTEXT000000701093"] == "tunisian"


def test_journey_stage_literal_matches_database_values() -> None:
    assert set(typing.get_args(JourneyStage)) == set(JOURNEY_STAGES)


def test_read_sheets_reports_missing_sheet() -> None:
    sheets, errors = read_sheets(_manifest(), _feed("F2231"))
    assert [s.id for s in sheets] == ["F2231"]
    assert errors == ["F2733: not in the feed"]


def test_fact_sheet_drafts_carry_manifest_metadata() -> None:
    manifest = _manifest()
    sheets, errors = read_sheets(manifest, _feed("F2231", "F2733"))
    result = load_fact_sheets(manifest, sheets, errors)
    assert result.complete
    assert result.sources == {("fact_sheet", "F2231"), ("fact_sheet", "F2733")}
    algerian = {d.source_id for d in result.drafts if d.meta.nationality_scope == "algerian"}
    assert algerian == {"F2733"}


def test_laws_are_cited_articles_with_inherited_stages() -> None:
    manifest = _manifest()
    sheets, _ = read_sheets(manifest, _feed("F2231"))
    fake = FakeLegifrance()
    result = load_laws(manifest, sheets, _client(fake), ON)
    by_source = {d.source_id: d for d in result.drafts}
    for cid, _num in L422_IDS.values():
        assert by_source[cid].meta.journey_stages == ("arriving", "renewing")
        assert by_source[cid].meta.nationality_scope == "all"
    assert by_source["LEGIARTI000042771654"].title == "CESEDA, article L422-1"
    # Sections outside the trimmed TOC are reported, not fetched.
    assert any("not in force" in n for n in result.notes)
    # Article references not in the fake (404) are errors: the law set is incomplete.
    assert not result.complete


def test_excluded_articles_are_never_fetched() -> None:
    code = (
        _manifest().laws.codes[0].model_copy(update={"exclude_articles": ("LEGIARTI000042776687",)})
    )
    manifest = _manifest(laws={"codes": [code.model_dump()]})
    sheets, _ = read_sheets(manifest, _feed("F2231"))
    fake = FakeLegifrance()
    load_laws(manifest, sheets, _client(fake), ON)
    assert "LEGIARTI000042776687" not in fake.article_requests
    assert "LEGIARTI000042776689" in fake.article_requests


def _with_included(*included: dict[str, Any]) -> Manifest:
    code = _manifest().laws.codes[0].model_dump()
    code.update(include_articles=list(included))
    return _manifest(laws={"codes": [code]})


def test_included_articles_are_indexed_without_a_citing_sheet() -> None:
    manifest = _with_included(
        {"article_id": "LEGIARTI000042776687", "label": "L422-2", "journey_stages": ["arriving"]}
    )
    result = load_laws(manifest, [], _client(FakeLegifrance()), ON)
    assert [(d.source_id, d.meta.journey_stages) for d in result.drafts] == [
        ("LEGIARTI000042771656", ("arriving",))
    ]
    assert result.complete


def test_an_article_both_cited_and_included_is_indexed_once_with_both_stages() -> None:
    manifest = _with_included(
        {"article_id": "LEGIARTI000042776689", "label": "L422-1", "journey_stages": ["working"]}
    )
    sheets, _ = read_sheets(manifest, _feed("F2231"))
    result = load_laws(manifest, sheets, _client(FakeLegifrance()), ON)
    l422_1 = [d for d in result.drafts if d.source_id == "LEGIARTI000042771654"]
    assert len({d.chunk_index for d in l422_1}) == len(l422_1)
    assert {d.meta.journey_stages for d in l422_1} == {("arriving", "renewing", "working")}


def test_case_law_loads_listed_decisions_with_manifest_metadata() -> None:
    decision = {
        "id": DECISION,
        "title": "CE 2 mars 2026",
        "journey_stages": ["finishing", "job_offer"],
        "nationality_scope": "algerian",
    }
    manifest = _manifest(case_law={"decisions": [decision]})
    result = load_case_law(manifest, _client(FakeLegifrance()))
    assert result.complete
    assert {(d.source_type, d.source_id) for d in result.drafts} == {("case_law", DECISION)}
    assert {d.meta.nationality_scope for d in result.drafts} == {"algerian"}
    assert {d.meta.journey_stages for d in result.drafts} == {("finishing", "job_offer")}


def test_unknown_decision_makes_the_case_law_set_incomplete() -> None:
    decision = {"id": "CETATEXT000000000001", "title": "T", "journey_stages": ["arriving"]}
    manifest = _manifest(case_law={"decisions": [decision]})
    result = load_case_law(manifest, _client(FakeLegifrance()))
    assert not result.drafts
    assert result.errors == ["CETATEXT000000000001: Decision CETATEXT000000000001 not found"]


def test_manifest_without_case_law_loads_nothing() -> None:
    result = load_case_law(_manifest(), _client(FakeLegifrance()))
    assert result.complete and not result.drafts


def _with_annex(points: list[dict[str, Any]]) -> Manifest:
    annex = {"article_id": ANNEX_CITED_ID, "label": "Annexe 10", "points": points}
    code = _manifest().laws.codes[0].model_dump()
    code.update(exclude_articles=[ANNEX_CITED_ID], annexes=[annex])
    return _manifest(laws={"codes": [code]})


def test_annex_points_use_the_version_in_force_and_manifest_stages() -> None:
    manifest = _with_annex(
        [
            {"point": 25, "journey_stages": ["arriving", "renewing"]},
            {"point": 1, "journey_stages": ["job_offer"]},
        ]
    )
    sheets, _ = read_sheets(manifest, _feed("F2231"))
    fake = FakeLegifrance()
    result = load_laws(manifest, sheets, _client(fake), ON)
    annex = [d for d in result.drafts if "-point-" in d.source_id]
    assert {d.source_id for d in annex} == {
        "LEGIARTI000043464443-point-25",
        "LEGIARTI000043464443-point-1",
    }
    stages = {d.source_id: d.meta.journey_stages for d in annex}
    assert stages["LEGIARTI000043464443-point-1"] == ("job_offer",)
    assert fake.article_requests[-2:] == [ANNEX_CITED_ID, ANNEX_IN_FORCE_ID]
    assert not any("Annexe 10" in e for e in result.errors)


def test_missing_annex_point_makes_the_law_set_incomplete() -> None:
    manifest = _with_annex([{"point": 64, "journey_stages": ["settling"]}])
    result = load_laws(manifest, [], _client(FakeLegifrance()), ON)
    assert result.errors == ["CESEDA Annexe 10: point 64 not found"]
    assert not result.complete


def _with_law_consolidation(path: str) -> Manifest:
    laws = _manifest().laws.model_dump()
    laws["consolidations"] = [
        {
            "source_id": "arrete-test",
            "path": path,
            "nationality_scope": "all",
            "domain": "labor",
        }
    ]
    return _manifest(laws=laws)


def test_laws_consolidations_load_as_law_chunks() -> None:
    manifest = _with_law_consolidation("arrete-2021-04-01-autorisation-travail.yaml")
    result = load_laws(manifest, [], _client(FakeLegifrance()), ON, MANIFEST_PATH.parent)
    assert result.complete
    arrete = [d for d in result.drafts if d.source_id.startswith("arrete-test:")]
    assert arrete
    assert {d.source_type for d in arrete} == {"law"}
    assert {d.meta.authority for d in arrete} == {"official"}
    assert {d.meta.nationality_scope for d in arrete} == {"all"}
    assert {d.meta.domain for d in arrete} == {"labor"}
    assert ("law", "arrete-test:article-1") in result.sources


def test_repo_manifest_keeps_the_consolidated_arrete_under_laws() -> None:
    # `--source legifrance` (load_laws) carries the consolidated arrêté as `law` chunks; it is
    # no longer a treaty consolidation.
    manifest = load_manifest()
    law_ids = {c.source_id for c in manifest.laws.consolidations}
    assert "arrete-2021-04-01-autorisation-travail" in law_ids
    assert "arrete-2021-04-01-autorisation-travail" not in {
        c.source_id for c in manifest.treaties.consolidations
    }


def test_treaties_load_included_texts_and_note_pending_ones() -> None:
    result = load_treaties(_manifest(), _client(FakeLegifrance()))
    assert result.complete
    assert result.sources == {("treaty", THIRD_AMENDMENT)}
    assert {d.meta.nationality_scope for d in result.drafts} == {"algerian"}
    assert result.notes == ["JORFTEXT000000694290: pending (Accord)"]


def _with_consolidation(path: str) -> Manifest:
    treaties = _manifest().treaties.model_dump()
    treaties["consolidations"] = [{"source_id": "accord-test", "path": path}]
    return _manifest(treaties=treaties)


def test_draft_consolidation_is_noted_not_indexed(tmp_path: Path) -> None:
    data = yaml.safe_load((MANIFEST_PATH.parent / "franco-algerian-agreement.yaml").read_text())
    data.update(status="draft", verified_by=None, verified_at=None)
    (tmp_path / "franco-algerian-agreement.yaml").write_text(
        yaml.safe_dump(data, allow_unicode=True)
    )
    manifest = _with_consolidation("franco-algerian-agreement.yaml")
    result = load_treaties(manifest, _client(FakeLegifrance()), tmp_path)
    assert result.complete
    assert not any(d.source_id.startswith("accord-test") for d in result.drafts)
    assert "franco-algerian-agreement.yaml: draft, not indexed until verified" in result.notes


def test_verified_consolidation_is_indexed(tmp_path: Path) -> None:
    data = yaml.safe_load((MANIFEST_PATH.parent / "franco-algerian-agreement.yaml").read_text())
    data.update(status="verified", verified_by="test", verified_at="2026-01-01")
    (tmp_path / "accord.yaml").write_text(yaml.safe_dump(data, allow_unicode=True))
    result = load_treaties(_with_consolidation("accord.yaml"), _client(FakeLegifrance()), tmp_path)
    assert result.complete
    assert ("treaty", "accord-test:article-7-bis") in result.sources
    assert {d.meta.nationality_scope for d in result.drafts} == {"algerian"}


def test_missing_consolidation_file_is_an_error(tmp_path: Path) -> None:
    result = load_treaties(_with_consolidation("none.yaml"), _client(FakeLegifrance()), tmp_path)
    assert not result.complete


def test_cli_rejects_missing_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["run", "--all", "--dry-run", "--manifest", str(tmp_path / "none.yaml")])
    assert code == cli.EXIT_CONFIG_ERROR
    assert "manifest" in capsys.readouterr().err
