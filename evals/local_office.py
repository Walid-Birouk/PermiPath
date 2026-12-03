"""Offline/live tool evaluation for the DINUM API Géo + API Annuaire local office lookup.

    uv run --project backend python -m evals.local_office

Checks 10 representative French communes (Paris Préfecture de Police, sous-préfectures in 93,
major cities, Corsica 2A, and DOM-TOM 974) for exact office resolution, valid HTTPS official
Service-Public URL, and expected office type.
"""

from dataclasses import dataclass

from ingestion.annuaire.client import AnnuaireClient, AnnuaireError, OfficeType


@dataclass(frozen=True)
class CommuneCase:
    commune_code: str
    label: str
    expected_type: OfficeType
    expected_name_fragment: str


CASES: tuple[CommuneCase, ...] = (
    CommuneCase("75056", "Paris", "prefecture_police", "Préfecture de police"),
    CommuneCase("93066", "Saint-Denis (93)", "sous_prefecture", "Saint-Denis"),
    CommuneCase("93008", "Bobigny (93)", "prefecture", "Seine-Saint-Denis"),
    CommuneCase("92050", "Nanterre (92)", "prefecture", "Hauts-de-Seine"),
    CommuneCase("69123", "Lyon (69)", "prefecture", "Rhône"),
    CommuneCase("13055", "Marseille (13)", "prefecture", "Bouches-du-Rhône"),
    CommuneCase("31555", "Toulouse (31)", "prefecture", "Haute-Garonne"),
    CommuneCase("59350", "Lille (59)", "prefecture", "Nord"),
    CommuneCase("2A004", "Ajaccio (2A)", "prefecture", "Corse-du-Sud"),
    CommuneCase("97411", "Saint-Denis (974)", "prefecture", "Réunion"),
)


def main() -> int:
    passed = 0
    with AnnuaireClient(timeout_s=5.0) as client:
        for case in CASES:
            try:
                office = client.resolve_local_office(case.commune_code)
            except AnnuaireError as exc:
                print(f"FAIL  {case.commune_code} ({case.label}): {exc}")
                continue
            if office is None:
                print(f"FAIL  {case.commune_code} ({case.label}): returned None")
                continue
            type_ok = office.office_type == case.expected_type
            name_ok = case.expected_name_fragment.lower() in office.office_name.lower()
            url_ok = office.service_public_url.startswith("https://lannuaire.service-public.")
            if type_ok and name_ok and url_ok:
                passed += 1
                print(
                    f"PASS  {case.commune_code} ({case.label}): "
                    f"{office.office_name} [{office.office_type}]"
                )
            else:
                print(
                    f"FAIL  {case.commune_code} ({case.label}): "
                    f"got {office.office_name!r} [{office.office_type}] "
                    f"({office.service_public_url})"
                )
    print(f"\nLocal office eval: {passed}/{len(CASES)} passed")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
