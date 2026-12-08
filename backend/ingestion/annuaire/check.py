"""Live probe for DINUM API Géo + API Annuaire de l'administration.

    cd backend && uv run python -m ingestion.annuaire.check --postal 75011
    cd backend && uv run python -m ingestion.annuaire.check --commune 93066 --dump fixtures/

No credentials required. `--dump DIR` saves raw JSON responses for unit-test fixtures.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx2

from ingestion.annuaire.client import AnnuaireClient, AnnuaireError

EXIT_OK, EXIT_API_ERROR, EXIT_NOT_FOUND = 0, 1, 2


def _dumper(directory: Path) -> Any:
    directory.mkdir(parents=True, exist_ok=True)

    def dump(label: str, payload: Any) -> None:
        target = directory / f"{label.replace('/', '_')}.json"
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return dump


def main(argv: list[str] | None = None, *, http: httpx2.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--postal", help="5-digit French postal code (e.g. 75011)")
    group.add_argument("--city", help="French commune name (e.g. Lyon)")
    group.add_argument("--commune", help="5-char INSEE commune code (e.g. 93066)")
    parser.add_argument("--dump", type=Path, help="directory for raw JSON responses")
    args = parser.parse_args(argv)

    client = AnnuaireClient(
        http=http,
        timeout_s=5.0,
        on_response=_dumper(args.dump) if args.dump else None,
    )
    try:
        with client:
            if args.commune:
                commune_code = args.commune.strip().upper()
            else:
                query = args.postal or args.city
                matches = client.search_communes(query, limit=5)
                if not matches:
                    print(f"No commune found for {query!r}", file=sys.stderr)
                    return EXIT_NOT_FOUND
                print(f"1. Matched communes ({len(matches)}):")
                for c in matches:
                    print(f"   {c.code}  {c.name} (dept {c.department})")
                commune_code = matches[0].code

            competences = client.find_competence(commune_code)
            print(f"2. Competence matches for {commune_code}:")
            for comp in competences:
                print(f"   {comp.service_type}: {', '.join(comp.office_ids)}")

            office = client.resolve_local_office(commune_code)
    except AnnuaireError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return EXIT_API_ERROR

    if office is None:
        print(f"No competent prefecture found for {commune_code}", file=sys.stderr)
        return EXIT_NOT_FOUND

    print(f"3. Resolved local office ({office.office_type}):")
    print(
        f"   commune:     {office.commune_name} ({office.commune_code}, dept {office.department})"
    )
    print(f"   name:        {office.office_name}")
    print(f"   address:     {office.address or '-'}")
    print(f"   phone:       {office.phone or '-'}")
    print(f"   website:     {office.website_url or '-'}")
    print(f"   appointment: {office.appointment_url or '-'}")
    print(f"   service-pub: {office.service_public_url}")
    if office.opening_hours:
        print(f"   hours:       {' | '.join(office.opening_hours)}")
    if office.opening_hours_note:
        print(f"   hours note:  {office.opening_hours_note}")
    if office.fallback_prefecture:
        print(
            f"   fallback:    {office.fallback_prefecture.name} "
            f"({office.fallback_prefecture.service_public_url})"
        )
    print("Source: API Géo & Annuaire de l'administration / DILA, Licence Ouverte 2.0")
    if args.dump:
        print(f"Raw responses saved in {args.dump}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
