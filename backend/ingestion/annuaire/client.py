"""Read-only client for DINUM API Géo and API Annuaire de l'administration.

Both APIs are public, unauthenticated, and published under Licence Ouverte 2.0:
- API Géo (`geo.api.gouv.fr/communes`): resolves postal codes and city names to INSEE commune codes.
- API Annuaire (`api-lannuaire.service-public.gouv.fr/api/explore/v2.1/catalog/datasets/`):
  - `api-lannuaire-administration-locale-competence-geographique`: maps `code_insee_commune` to
    competent local office UUIDs (`id_service_local`).
  - `api-lannuaire-administration`: returns the full office record (name, address, opening hours,
    phone, website, online appointment link, official Service-Public URL).

Note on Opendatasoft v2.1 encoding: nested fields (`id_service_local`, `adresse`,
`plage_ouverture`, `telephone`, `site_internet`) are returned as JSON-encoded strings inside the
record payload. `_decode_json_list` handles both encoded strings and already-parsed lists.
"""

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx2

GEO_BASE_URL = "https://geo.api.gouv.fr"
ANNUAIRE_BASE_URL = "https://api-lannuaire.service-public.gouv.fr/api/explore/v2.1/catalog/datasets"
COMPETENCE_DATASET = "api-lannuaire-administration-locale-competence-geographique"
ADMIN_DATASET = "api-lannuaire-administration"
DEFAULT_TIMEOUT_S = 2.0
_BODY_EXCERPT = 300

COMMUNE_CODE_RE = re.compile(r"^(?:[0-9]{5}|2[AB][0-9]{3})$")
POSTAL_CODE_RE = re.compile(r"^[0-9]{5}$")
REGION_CODE_RE = re.compile(r"^\d{2}$")
OFFICE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_WS_RE = re.compile(r"\s+")
_APPOINTMENT_HINT_RE = re.compile(r"rendez[- ]?vous|\brdv\b|appointment", re.IGNORECASE)

OfficeType = Literal["prefecture", "sous_prefecture", "prefecture_police"]
ResponseHook = Callable[[str, Any], None]


class AnnuaireError(Exception):
    """Base error for API Géo / API Annuaire lookups."""


class AnnuaireApiError(AnnuaireError):
    def __init__(self, endpoint: str, status_code: int, body: str) -> None:
        super().__init__(f"GET {endpoint} -> HTTP {status_code}: {body[:_BODY_EXCERPT]}")
        self.endpoint = endpoint
        self.status_code = status_code


@dataclass(frozen=True)
class Commune:
    code: str
    name: str
    department: str
    postal_codes: tuple[str, ...]
    region_code: str | None = None


def _normalize_region_key(label: str) -> str:
    """Lowercase, strip accents and keep only alphanumerics: `Île-de-France` -> `iledefrance`."""
    decomposed = unicodedata.normalize("NFKD", label.lower())
    return "".join(ch for ch in decomposed if ch.isalnum())


# INSEE region codes with canonical names and common aliases (accent/case-insensitive lookup
# via `_normalize_region_key`). Covers the 13 metropolitan regions and the 5 overseas regions.
_REGION_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("11", "Île-de-France", ("idf", "paris region", "region parisienne")),
    ("24", "Centre-Val de Loire", ("centre", "centre val de loire")),
    ("27", "Bourgogne-Franche-Comté", ("bfc", "bourgogne franche comte")),
    ("28", "Normandie", ()),
    ("32", "Hauts-de-France", ("hdf", "hauts de france", "nord pas de calais picardie")),
    ("44", "Grand Est", ("grandest", "alsace champagne ardenne lorraine")),
    ("52", "Pays de la Loire", ("pays de loire", "loire atlantique")),
    ("53", "Bretagne", ("breizh",)),
    ("75", "Nouvelle-Aquitaine", ("aquitaine", "nouvelle aquitaine")),
    ("76", "Occitanie", ("midi pyrenees languedoc roussillon",)),
    ("84", "Auvergne-Rhône-Alpes", ("auvergne rhone alpes", "rhone alpes", "ara")),
    ("93", "Provence-Alpes-Côte d'Azur", ("paca", "provence alpes cote dazur", "cote d azur")),
    ("94", "Corse", ("corsica",)),
    ("01", "Guadeloupe", ()),
    ("02", "Martinique", ()),
    ("03", "Guyane", ("guiana", "french guiana")),
    ("04", "La Réunion", ("la reunion", "reunion")),
    ("06", "Mayotte", ()),
)

FRENCH_REGIONS: dict[str, tuple[str, str]] = {
    key: (code, name)
    for code, name, aliases in _REGION_SPECS
    for key in {_normalize_region_key(name), *(_normalize_region_key(a) for a in aliases)}
}
"""Normalized region name/alias -> `(region_code, canonical_name)` for deterministic lookup."""


@dataclass(frozen=True)
class CompetenceMatch:
    commune_code: str
    service_type: str
    office_ids: tuple[str, ...]


@dataclass(frozen=True)
class OfficeFallback:
    name: str
    service_public_url: str


@dataclass(frozen=True)
class LocalOffice:
    commune_code: str
    commune_name: str
    department: str
    office_id: str
    office_name: str
    office_type: OfficeType
    address: str | None
    opening_hours: tuple[str, ...]
    opening_hours_note: str | None
    phone: str | None
    website_url: str | None
    appointment_url: str | None
    contact_form_url: str | None
    service_public_url: str
    source_updated_at: str | None
    fetched_at: str
    fallback_prefecture: OfficeFallback | None = None


def _clean_text(value: Any) -> str | None:
    """Strip control/format characters and normalize whitespace on untrusted external strings."""
    if not isinstance(value, str):
        return None
    stripped = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in value)
    collapsed = _WS_RE.sub(" ", stripped).strip()
    return collapsed or None


def _safe_https_url(value: Any) -> str | None:
    """Allow only clean `https://` URLs from external API payloads."""
    cleaned = _clean_text(value)
    if cleaned and cleaned.startswith("https://") and " " not in cleaned:
        return cleaned
    return None


def _decode_json_list(raw: Any) -> list[Any]:
    """Decode Opendatasoft fields that may be JSON-encoded list strings or native lists."""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(decoded, list):
            return decoded
    return []


def _trim_seconds(raw_time: Any) -> str | None:
    cleaned = _clean_text(raw_time)
    if not cleaned:
        return None
    parts = cleaned.split(":")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        return f"{parts[0]}:{parts[1]}"
    return cleaned


def _parse_address(raw: Any) -> str | None:
    entries = [e for e in _decode_json_list(raw) if isinstance(e, dict)]
    if not entries:
        return None
    physical = next((e for e in entries if e.get("type_adresse") == "Adresse"), entries[0])
    street_parts = [
        part
        for key in ("complement1", "complement2", "numero_voie")
        if (part := _clean_text(physical.get(key)))
    ]
    city_parts = [
        part for key in ("code_postal", "nom_commune") if (part := _clean_text(physical.get(key)))
    ]
    segments = [", ".join(street_parts), " ".join(city_parts)]
    joined = ", ".join(seg for seg in segments if seg)
    return joined or None


def _parse_opening_hours(raw: Any) -> tuple[str, ...]:
    lines: list[str] = []
    for entry in _decode_json_list(raw):
        if not isinstance(entry, dict):
            continue
        day_start = _clean_text(entry.get("nom_jour_debut"))
        day_end = _clean_text(entry.get("nom_jour_fin"))
        if not day_start:
            continue
        day_label = day_start if not day_end or day_end == day_start else f"{day_start}-{day_end}"
        slots: list[str] = []
        for idx in ("1", "2"):
            start = _trim_seconds(entry.get(f"valeur_heure_debut_{idx}"))
            end = _trim_seconds(entry.get(f"valeur_heure_fin_{idx}"))
            if start and end:
                slots.append(f"{start}-{end}")
        if not slots:
            continue
        comment = _clean_text(entry.get("commentaire"))
        suffix = f" ({comment})" if comment else ""
        lines.append(f"{day_label}: {', '.join(slots)}{suffix}")
    return tuple(lines)


def _parse_websites(raw: Any) -> tuple[str | None, str | None]:
    website_url: str | None = None
    appointment_url: str | None = None
    for entry in _decode_json_list(raw):
        if not isinstance(entry, dict):
            continue
        url = _safe_https_url(entry.get("valeur"))
        if not url:
            continue
        label = _clean_text(entry.get("libelle")) or ""
        if appointment_url is None and (
            _APPOINTMENT_HINT_RE.search(label) or _APPOINTMENT_HINT_RE.search(url)
        ):
            appointment_url = url
        elif website_url is None:
            website_url = url
    return website_url, appointment_url


def _parse_phone(raw: Any) -> str | None:
    for entry in _decode_json_list(raw):
        if not isinstance(entry, dict):
            continue
        phone = _clean_text(entry.get("valeur"))
        if phone:
            return phone
    return None


def _classify_office_type(service_type: str, office_name: str) -> OfficeType:
    lowered_type = service_type.lower()
    lowered_name = office_name.lower()
    if (
        lowered_type == "paris_ppp"
        or lowered_type.startswith("pp_")
        or lowered_type == "prefecture_police"
        or "préfecture de police" in lowered_name
        or "prefecture de police" in lowered_name
    ):
        return "prefecture_police"
    if lowered_type == "sous_pref" or "sous-préfecture" in lowered_name:
        return "sous_prefecture"
    return "prefecture"


def _select_competence(
    commune_code: str, matches: list[CompetenceMatch]
) -> tuple[CompetenceMatch | None, CompetenceMatch | None]:
    """Return `(primary, fallback_prefecture)` from competence matches.

    - For Paris (`75056`), prefer Préfecture de Police (`paris_ppp`) when present.
    - Otherwise prefer `sous_pref` as primary, with `prefecture` as fallback if distinct.
    """
    by_type = {m.service_type.lower(): m for m in matches if m.office_ids}
    pref = by_type.get("prefecture")
    sous_pref = by_type.get("sous_pref")
    police = by_type.get("paris_ppp") or next(
        (m for k, m in by_type.items() if k.startswith("pp_") or k == "prefecture_police"),
        None,
    )
    if commune_code == "75056" and police is not None:
        return police, pref
    if sous_pref is not None:
        fallback = pref if pref and pref.office_ids[0] != sous_pref.office_ids[0] else None
        return sous_pref, fallback
    if pref is not None:
        return pref, None
    if police is not None:
        return police, None
    return (matches[0], None) if matches and matches[0].office_ids else (None, None)


class AnnuaireClient:
    """Typed synchronous client for API Géo and API Annuaire."""

    def __init__(
        self,
        *,
        http: httpx2.Client | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        on_response: ResponseHook | None = None,
    ) -> None:
        self._owns_http = http is None
        self._http = http or httpx2.Client(timeout=timeout_s, follow_redirects=True)
        self._on_response = on_response

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "AnnuaireClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get_json(self, url: str, params: dict[str, Any], label: str) -> Any:
        try:
            response = self._http.get(url, params=params)
        except httpx2.HTTPError as exc:
            raise AnnuaireError(f"GET {label} failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise AnnuaireApiError(label, response.status_code, response.text)
        try:
            data = response.json()
        except ValueError as exc:
            raise AnnuaireError(f"GET {label} returned invalid JSON") from exc
        if self._on_response is not None:
            self._on_response(label, data)
        return data

    def search_communes(self, query: str, *, limit: int = 5) -> list[Commune]:
        cleaned = _clean_text(query)
        if not cleaned or len(cleaned) < 2:
            return []
        params: dict[str, Any] = {"fields": "nom,code,codeDepartement,codeRegion,codesPostaux"}
        if POSTAL_CODE_RE.match(cleaned):
            params["codePostal"] = cleaned
        else:
            params["nom"] = cleaned
            params["boost"] = "population"
            params["limit"] = max(1, min(limit, 10))
        payload = self._get_json(f"{GEO_BASE_URL}/communes", params, "geo_communes_search")
        if not isinstance(payload, list):
            return []
        communes: list[Commune] = []
        for row in payload[:limit]:
            if not isinstance(row, dict):
                continue
            code = _clean_text(row.get("code"))
            name = _clean_text(row.get("nom"))
            dept = _clean_text(row.get("codeDepartement"))
            region = _clean_text(row.get("codeRegion"))
            if not code or not name or not dept or not COMMUNE_CODE_RE.match(code):
                continue
            raw_postals = row.get("codesPostaux") or []
            postals = tuple(
                p for item in raw_postals if (p := _clean_text(item)) and POSTAL_CODE_RE.match(p)
            )
            communes.append(
                Commune(
                    code=code,
                    name=name,
                    department=dept,
                    postal_codes=postals,
                    region_code=region if region and REGION_CODE_RE.match(region) else None,
                )
            )
        return communes

    def get_commune(self, commune_code: str) -> Commune | None:
        if not COMMUNE_CODE_RE.match(commune_code):
            return None
        url = f"{GEO_BASE_URL}/communes/{commune_code}"
        params = {"fields": "nom,code,codeDepartement,codeRegion,codesPostaux"}
        try:
            payload = self._get_json(url, params, f"geo_commune_{commune_code}")
        except AnnuaireApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        if not isinstance(payload, dict):
            return None
        code = _clean_text(payload.get("code"))
        name = _clean_text(payload.get("nom"))
        dept = _clean_text(payload.get("codeDepartement"))
        region = _clean_text(payload.get("codeRegion"))
        if not code or not name or not dept:
            return None
        raw_postals = payload.get("codesPostaux") or []
        postals = tuple(
            p for item in raw_postals if (p := _clean_text(item)) and POSTAL_CODE_RE.match(p)
        )
        return Commune(
            code=code,
            name=name,
            department=dept,
            postal_codes=postals,
            region_code=region if region and REGION_CODE_RE.match(region) else None,
        )

    def find_competence(self, commune_code: str) -> list[CompetenceMatch]:
        if not COMMUNE_CODE_RE.match(commune_code):
            return []
        where = (
            f"code_insee_commune='{commune_code}' AND "
            "code_type_service_local IN ('prefecture', 'sous_pref', 'paris_ppp')"
        )
        payload = self._get_json(
            f"{ANNUAIRE_BASE_URL}/{COMPETENCE_DATASET}/records",
            {"where": where, "limit": 20},
            f"annuaire_competence_{commune_code}",
        )
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            return []
        matches: list[CompetenceMatch] = []
        for row in results:
            if not isinstance(row, dict):
                continue
            service_type = _clean_text(row.get("code_type_service_local"))
            if not service_type:
                continue
            office_ids = tuple(
                oid
                for item in _decode_json_list(row.get("id_service_local"))
                if (oid := _clean_text(item)) and OFFICE_ID_RE.match(oid)
            )
            if office_ids:
                matches.append(
                    CompetenceMatch(
                        commune_code=commune_code,
                        service_type=service_type,
                        office_ids=office_ids,
                    )
                )
        return matches

    def get_office_record(self, office_id: str) -> dict[str, Any] | None:
        if not OFFICE_ID_RE.match(office_id):
            return None
        payload = self._get_json(
            f"{ANNUAIRE_BASE_URL}/{ADMIN_DATASET}/records",
            {"where": f"id='{office_id}'", "limit": 1},
            f"annuaire_office_{office_id}",
        )
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or not results or not isinstance(results[0], dict):
            return None
        return results[0]

    def resolve_local_office(
        self, commune_code: str, *, fetched_at: str | None = None
    ) -> LocalOffice | None:
        if not COMMUNE_CODE_RE.match(commune_code):
            return None
        commune = self.get_commune(commune_code)
        if commune is None:
            return None
        matches = self.find_competence(commune_code)
        primary_match, fallback_match = _select_competence(commune_code, matches)
        if primary_match is None:
            return None
        record = self.get_office_record(primary_match.office_ids[0])
        if record is None:
            return None
        office_name = _clean_text(record.get("nom"))
        service_public_url = _safe_https_url(record.get("url_service_public"))
        if not office_name or not service_public_url:
            return None
        website_url, appointment_url = _parse_websites(record.get("site_internet"))
        fallback_office: OfficeFallback | None = None
        if fallback_match is not None:
            fb_record = self.get_office_record(fallback_match.office_ids[0])
            if fb_record is not None:
                fb_name = _clean_text(fb_record.get("nom"))
                fb_url = _safe_https_url(fb_record.get("url_service_public"))
                if fb_name and fb_url:
                    fallback_office = OfficeFallback(name=fb_name, service_public_url=fb_url)
        stamp = fetched_at or datetime.now(UTC).date().isoformat()
        return LocalOffice(
            commune_code=commune.code,
            commune_name=commune.name,
            department=commune.department,
            office_id=primary_match.office_ids[0],
            office_name=office_name,
            office_type=_classify_office_type(primary_match.service_type, office_name),
            address=_parse_address(record.get("adresse")),
            opening_hours=_parse_opening_hours(record.get("plage_ouverture")),
            opening_hours_note=_clean_text(record.get("commentaire_plage_ouverture")),
            phone=_parse_phone(record.get("telephone")),
            website_url=website_url,
            appointment_url=appointment_url,
            contact_form_url=_safe_https_url(record.get("formulaire_contact")),
            service_public_url=service_public_url,
            source_updated_at=_clean_text(record.get("date_modification_datetime")),
            fetched_at=stamp,
            fallback_prefecture=fallback_office,
        )
