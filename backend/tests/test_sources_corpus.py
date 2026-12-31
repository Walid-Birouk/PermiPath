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
    # Final-patch sheets (titles verified live in the service-public feed 2026-12-11).
    assert sheets["F16162"].title == "Visa de long séjour (séjour de plus de 3 mois à 1 an)"
    assert sheets["F16162"].journey_stages == ("arriving",)
    assert sheets["F16162"].nationality_scope == "all"
    assert sheets["F38329"].title.startswith(
        "Qu'est-ce que le contrat d'engagement à respecter les principes de la République"
    )
    assert sheets["F38329"].journey_stages == ("arriving", "renewing", "settling")
    assert sheets["F38329"].nationality_scope == "all"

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
    # Bucket 3 pinned VIGUEUR articles (verified live 2026-12-14).
    assert ceseda_include["LEGIARTI000046872799"] == "L436-10"
    assert ceseda_include["LEGIARTI000043982311"] == "L435-1"
    # L435-4 (experimental shortage-occupations AES) sunset on 2026-12-31.
    assert "LEGIARTI000049044146" not in ceseda_include
    assert ceseda_include["LEGIARTI000042776510"] == "L425-9"
    assert ceseda_include["LEGIARTI000042776490"] == "L426-4"
    assert ceseda_include["LEGIARTI000049059458"] == "L411-5"
    for fid in ("F11201", "F16053", "F17146", "F17164", "F35032", "F18362", "F22117"):
        assert fid in sheets, f"Missing Bucket 3 sheet {fid}"
    # ANEF tele-service articles: in-force VIGUEUR ids verified via the live API on 2026-12-11.
    # R431-2: mandatory ANEF list + offline fallback; R431-3: prefecture filing for the rest.
    assert ceseda_include["LEGIARTI000047333333"] == "R431-2"
    assert ceseda_include["LEGIARTI000043292784"] == "R431-3"
    assert ceseda_include["LEGIARTI000043292776"] == "R431-5"  # 4-to-2-month filing window
    assert ceseda_include["LEGIARTI000043292772"] == "R431-8"  # 6-month post-expiry cliff
    assert ceseda_include["LEGIARTI000043288895"] == "R431-15-1"  # attestation de depot + API
    # R431-15-2: attestation de prolongation (first issue).
    assert ceseda_include["LEGIARTI000051747524"] == "R431-15-2"
    assert ceseda_include["LEGIARTI000043288901"] == "R431-15-3"  # ADF, refugie (L. 424-2)
    # R431-15-4: ADF, protection subsidiaire (L. 424-10).
    assert ceseda_include["LEGIARTI000043288903"] == "R431-15-4"
    # Annexe 9 (ANEF-covered titles): compact in-force version verified live 2026-12-11
    # (LEGIARTI000049864799, VIGUEUR from 2024-07-04; ~1,100 chars, one chunk).
    assert ceseda_include["LEGIARTI000049864799"] == "Annexe 9"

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
    # Arrêté du 1er avril 2021 + its 2025-01-03 amendment (both verified live): both are
    # pending metadata only; the in-force consolidated text lives in the curated consolidation.
    assert (
        texts["JORFTEXT000043317454"].status == "pending"
    )  # 2021 original is scan-only in the API
    assert texts["JORFTEXT000050966185"].status == "pending"


def test_case_law_decisions_verified_live() -> None:
    decisions = {d.id: d for d in load_manifest().case_law.decisions}
    assert "CETATEXT000053612496" in decisions
    # CE, Assemblée, 5 mai 2026, n° 502860 (ANEF injunctions): verified live on PISTE
    # 2026-12-11 via search fond CETAT + consult/juri (ECLI:FR:CEASS:2026:502860.20260505,
    # full text published in the Lebon).
    ce = decisions["CETATEXT000054041107"]
    assert ce.title == "Conseil d'État, Assemblée, 05/05/2026, 502860"
    assert ce.nationality_scope == "all"
    assert ce.journey_stages == ("renewing", "arriving")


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
    # 2008 Protocol consolidated verbatim from the official JO PDF (JORF 26 juillet 2009).
    proto = instruments["protocole-2008"]
    assert "JORFTEXT000020900798" in proto.publication_url
    assert proto.signed_on.isoformat() == "2008-04-28"
    assert proto.in_force_from is not None
    assert proto.in_force_from.isoformat() == "2009-07-01"
    provisions = {p.id: p for p in tunisie.provisions}
    # Article 3 bis inserted by article 2.1.1 a) (CAI for first admission / regular entry at 16-18).
    assert "contrat d'accueil et d'intégration" in provisions["article-3-bis"].text
    assert "entre l'âge de seize ans et l'âge de dix-huit ans" in provisions["article-3-bis"].text
    # Article 7 ter c)/d) 2e alinéas replaced with the 2008 cutoff wording.
    a7 = provisions["article-7-ter"].text
    assert a7.count("à la date d'entrée en vigueur de l'accord signé à Tunis le 28 avril 2008") == 2
    cutoff = "depuis plus de dix ans, le séjour en qualité d'étudiant n'étant pas pris en compte"
    assert cutoff in a7
    # Operative protocol provisions for residence/work in France.
    a22 = provisions["protocole-2008-article-2-2"].text
    assert "six mois, renouvelable une fois" in a22
    assert "une fois et demie la rémunération mensuelle minimale" in a22
    assert "sans que la situation de l'emploi ne lui soit opposable" in a22
    a23 = provisions["protocole-2008-article-2-3"].text
    assert "1 500 par an" in a23 and "24 mois" in a23
    assert "trois ans, renouvelable une fois" in a23 and "1 500 ressortissants tunisiens" in a23
    assert "3 500 ressortissants tunisiens" in a23 and "2 500 ressortissants tunisiens" in a23
    assert "sans que soit prise en compte la situation de l'emploi" in a23
    annexe1 = provisions["protocole-2008-annexe-1"]
    assert annexe1.journey_stages == ("job_offer", "working")
    assert "Couvreur." in annexe1.text and "Cuisinier." in annexe1.text


def test_arrete_2021_consolidation_in_force() -> None:
    m = load_manifest()
    # The arrêté is a domestic instrument: it lives under laws.consolidations (indexed as
    # `law`), not under treaties.consolidations (bilateral agreements, indexed as `treaty`).
    law_consol = {c.source_id: c for c in m.laws.consolidations}
    assert "arrete-2021-04-01-autorisation-travail" in law_consol
    assert law_consol["arrete-2021-04-01-autorisation-travail"].nationality_scope == "all"
    assert law_consol["arrete-2021-04-01-autorisation-travail"].domain == "labor"
    treaty_consol = {c.source_id for c in m.treaties.consolidations}
    assert "arrete-2021-04-01-autorisation-travail" not in treaty_consol
    assert treaty_consol == {
        "accord-franco-algerien-1968",
        "accord-franco-tunisien-1988",
        "accord-franco-marocain-1987",
    }
    texts = {t.jorf_cid: t for t in m.treaties.texts}
    # No standalone amendment text indexed: both JORF texts are pending metadata only, so no
    # duplicate/conflicting chunks; the single consolidated in-force arrêté is indexed.
    assert texts["JORFTEXT000043317454"].status == "pending"
    assert texts["JORFTEXT000050966185"].status == "pending"
    c = load_consolidation(SOURCES / "arrete-2021-04-01-autorisation-travail.yaml")
    assert c.status == "verified"
    provisions = {p.id: p for p in c.provisions}
    assert len(provisions) == 9
    # Article 3 (recruiting a foreign national residing regularly in France), consolidated with
    # the 2025-01-03 amendment: 2° 3-week SPE posting, 5° diplomas + experience + CV.
    a3 = provisions["article-3"].text
    assert "trois semaines consécutives dans les six mois précédant le dépôt de la demande" in a3
    assert "organisme concourant au service public de l'emploi" in a3
    assert "copies des diplômes obtenus en France et à l'étranger" in a3
    assert "bulletins de paie" in a3 and "curriculum vitae" in a3
    assert "avenant au contrat de travail en cours" in a3
    # 2025 amendment merged everywhere: social-contributions attestation added to arts 1-5 and 7.
    for pid in ("article-1", "article-2", "article-3", "article-4", "article-5", "article-7"):
        assert (
            "attestation de versement des cotisations et contributions sociales"
            in provisions[pid].text
        )
    assert "logement décent" in provisions["article-5"].text  # art. 5, 9° added 2025
    assert provisions["article-8"].text.startswith(
        "Les articles 1er à 7 de l'arrêté du 28 octobre 2016"
    )

    algerie = load_consolidation(SOURCES / "franco-algerian-agreement.yaml")
    article6 = next(p for p in algerie.provisions if p.id == "article-6")
    assert set(article6.journey_stages) >= {"arriving", "renewing", "settling"}
