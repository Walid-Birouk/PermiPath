"""Corpus-truth checks for `sources/` (branch feat/corpus-truth): manifest, regimes, rules and
the hand-verified treaty consolidations. Every expectation below was verified against the live
Légifrance PISTE API (consult/jorf, consult/getArticle) or service-public.fr on 2026-12-10."""

from pathlib import Path

from ingestion.consolidation import load_consolidation
from ingestion.manifest import load_manifest
from ingestion.rules import load_rules_file
from rag.precedence import load_regimes

SOURCES = Path(__file__).resolve().parents[2] / "sources"


def test_manifest_fixes_and_additions() -> None:
    m = load_manifest()
    sheets = {s.id: s for s in m.fact_sheets.sheets}
    # F2215 covers the Algerian 1-year certificate across the whole journey.
    assert set(sheets["F2215"].journey_stages) >= {"arriving", "renewing", "finishing", "job_offer"}
    # New companion sheets (titles verified live on service-public.fr 2026-12-10).
    assert sheets["F24465"].title.startswith(
        "Quel justificatif fournir pour s'inscrire à France Travail"
    )
    assert "salarié détaché ICT" in sheets["F33952"].title
    assert sheets["F16003"].nationality_scope == "eu_eea"

    ceseda = next(c for c in m.laws.codes if c.label == "CESEDA")
    # Annexe 10 pinned to the in-force VIGUEUR version (LEGIARTI000049820920, VIGUEUR from
    # 2024-07-01; LEGIARTI000043472320 is MODIFIE since 2022-05-12, per consult/getArticle).
    assert "LEGIARTI000049820920" in ceseda.exclude_articles
    assert all(a.article_id == "LEGIARTI000049820920" for a in ceseda.annexes)
    ceseda_include = {a.article_id: a.label for a in ceseda.include_articles}
    # In-force ids verified via the live API on 2026-12-10.
    assert (
        ceseda_include["LEGIARTI000055026958"] == "R432-2"
    )  # 90-day implicit refusal, VIGUEUR 2026-10-30
    assert ceseda_include["LEGIARTI000055026947"] == "R421-4"
    assert ceseda_include["LEGIARTI000049043678"] == "L433-1-1"
    assert ceseda_include["LEGIARTI000053547093"] == "L436-1"
    assert ceseda_include["LEGIARTI000053547090"] == "L436-2"
    assert ceseda_include["LEGIARTI000042776296"] == "L436-3"
    assert ceseda_include["LEGIARTI000053547087"] == "L436-4"
    assert ceseda_include["LEGIARTI000042776292"] == "L436-5"

    code_travail = next(c for c in m.laws.codes if c.label == "Code du travail")
    ct_include = {a.article_id: a.label for a in code_travail.include_articles}
    assert ct_include["LEGIARTI000049999760"] == "R5221-20"
    assert ct_include["LEGIARTI000055027103"] == "R5221-2"
    assert ct_include["LEGIARTI000042947250"] == "R5221-21"
    assert ct_include["LEGIARTI000043320773"] == "R5221-32"
    assert ct_include["LEGIARTI000043320764"] == "R5221-33"
    assert ct_include["LEGIARTI000049999754"] == "R5221-34"
    assert ct_include["LEGIARTI000018525712"] == "R5221-35"
    assert ct_include["LEGIARTI000055027224"] == "R5221-36"

    texts = {t.jorf_cid: t for t in m.treaties.texts}
    # JORF ids corrected against live consult/jorf metadata on 2026-12-10 (the old ids resolve
    # to unrelated 1985/1991 texts).
    assert "JORFTEXT000000546208" in texts  # Décret n° 94-203, JO 1994-03-11 (Morocco 1987)
    assert "JORFTEXT000000701093" in texts  # Décret n° 89-87, JO 1989-02-11 (Tunisia 1988)
    assert "JORFTEXT000000527376" not in texts
    assert "JORFTEXT000000701193" not in texts
    # Arrêté du 1er avril 2021 + its 2025-01-03 amendment (both verified live).
    assert (
        texts["JORFTEXT000043317454"].status == "pending"
    )  # 2021 original is scan-only in the API
    assert texts["JORFTEXT000050966185"].status == "included"
    assert texts["JORFTEXT000050966185"].nationality_scope == "all"


def test_regimes_algerian_non_applicable_permits() -> None:
    regimes = load_regimes()
    permits = regimes["algerian_1968"].non_applicable_permits
    for permit in ("csp_salarie", "cr_ld_ue", "talent_chercheur", "talent_famille"):
        assert permit in permits


def test_rules_metadata_fix_and_new_verified_rows() -> None:
    rules = {r.id: r for r in load_rules_file().rules}
    employer = rules["employer-work-auth-online"]
    assert employer.permit == "cst_salarie"
    assert employer.topic == "documents"
    # New rows verified verbatim against live sources on 2026-12-10.
    assert rules["algerian-student-first-issue-fee"].source == "fact_sheet:F2215"
    assert "150 €" in rules["algerian-student-first-issue-fee"].value
    assert "350 €" in rules["algerian-nonstudent-first-issue-fee"].value
    assert rules["salarie-first-issue-fee"].source == "fact_sheet:F15898"
    assert rules["salarie-renewal-fee"].source == "fact_sheet:F15898"
    assert rules["rece-first-issue-fee"].source == "fact_sheet:F17319"
    assert rules["regularisation-visa-fee"].source == "law:LEGIARTI000042772046"
    assert "300 euros" in rules["regularisation-visa-fee"].quote
    assert rules["implicit-refusal-90-days"].source == "law:LEGIARTI000042801368"
    assert "quatre-vingt-dix jours" in rules["implicit-refusal-90-days"].quote
    assert rules["pluriannuelle-resident-language-level"].source == "fact_sheet:F34501"
    assert "A2" in rules["pluriannuelle-resident-language-level"].quote
    assert "B1" in rules["pluriannuelle-resident-language-level"].quote
    assert rules["civic-exam-pluriannuelle-resident"].source == "fact_sheet:F34501"
    # No static SMIC row (AGENTS.md rule 6: the SMIC figure only ever comes from the live tool).
    assert not any("smic" in rid.lower() for rid in rules)


def test_treaty_consolidations_jorf_ids_and_stages() -> None:
    maroc = load_consolidation(SOURCES / "franco-maroccan-agreement.yaml")
    accord = next(i for i in maroc.instruments if i.id == "accord-1987")
    assert "JORFTEXT000000546208" in accord.publication_url
    assert "JORF du 11 mars 1994" in accord.publication
    provisions = {p.id: p for p in maroc.provisions}
    assert provisions["article-5"].journey_stages == ("settling",)
    assert provisions["article-6"].journey_stages == ("settling",)
    assert provisions["article-7"].journey_stages == ("job_offer", "settling")

    tunisie = load_consolidation(SOURCES / "franco-tunisian-agreement.yaml")
    instruments = {i.id: i for i in tunisie.instruments}
    assert "JORFTEXT000000701093" in instruments["accord-1988"].publication_url
    assert "JORFTEXT000000174459" in instruments["avenant-1991"].publication_url
    assert "JORFTEXT000000429909" in instruments["avenant-2000"].publication_url
    assert all("JORFTEXT000000701193" not in (i.publication_url or "") for i in tunisie.instruments)
    # The 2008 Protocol is NOT consolidated: no machine-readable text exists in the API
    # (verified 2026-12-10), so no protocole-2008 instrument may be present.
    assert "protocole-2008" not in instruments

    algerie = load_consolidation(SOURCES / "franco-algerian-agreement.yaml")
    article6 = next(p for p in algerie.provisions if p.id == "article-6")
    assert set(article6.journey_stages) >= {"arriving", "renewing", "settling"}
