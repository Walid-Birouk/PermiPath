"""Zero-auth regional shortage-occupation (`métiers en tension`) lookup tool (D-029).

Reads the local Postgres `tension_jobs` table populated from the official Arrêté du 21 mai 2025
(NOR: TSSD2508346A, ELI: https://www.legifrance.gouv.fr/eli/arrete/2025/5/21/TSSD2508346A/jo/texte).
Zero runtime network calls; sub-5ms deterministic lookup.
"""

import csv
import difflib
import re
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from db.models import TensionJob
from rag.precedence import RegimeSpec, get_regime
from tools.runtime import CachedExecutor, ToolCacheStore, ToolFact, ToolOutput, clean_text, safe_url

TENSION_ARRETE_NOR = "TSSD2508346A"
TENSION_ARRETE_DATE = date(2025, 5, 21)
TENSION_SOURCE_NAME = "Arrêté du 21 mai 2025 (métiers en tension, NOR TSSD2508346A)"
TENSION_SOURCE_URL = "https://www.legifrance.gouv.fr/eli/arrete/2025/5/21/TSSD2508346A/jo/texte"


def _safe_source_url(raw: Any) -> str:
    """Sanitize a CSV-provided per-row source URL before it can reach user-visible `sources[].url`.

    `safe_url` rejects non-https schemes (`javascript:`, `data:`), off-allowlist hosts and
    lookalike domains (M1). A rejected value is dropped and the official arrêté URL — the
    authoritative source of the whole table — is exposed instead.
    """
    return safe_url(raw) or TENSION_SOURCE_URL


_ROME_RE = re.compile(r"^[A-N]\d{4}$", re.IGNORECASE)
_REGION_RE = re.compile(r"^\d{2}$")

TensionMode = Literal["exact_rome", "search_job", "list_region"]

# Common English job mentions -> French label fragments used to expand a `search_job` query
# before the case/accent-insensitive substring match.
_JOB_QUERY_ALIASES: dict[str, tuple[str, ...]] = {
    "developer": ("developpement", "developpeur", "ingenieur logiciel", "logiciel"),
    "developpeur": ("developpement", "ingenieur logiciel", "logiciel"),
    "software engineer": ("developpement", "ingenieur logiciel", "logiciel"),
    "nurse": ("infirmier", "infirmiere", "aide soignant"),
    "cook": ("cuisinier", "chef cuisinier"),
    "chef": ("cuisinier", "chef cuisinier"),
    "waiter": ("serveur", "serveuse"),
    "driver": ("conducteur", "chauffeur"),
    "truck driver": ("conducteur routier", "chauffeur poids lourd"),
}


def _normalize_label(text: str) -> str:
    """Lowercase, strip accents, keep alphanumerics (`Études et dév.` -> `etudesetdev`)."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if ch.isalnum())


def _normalize_phrase(text: str) -> str:
    """Lowercase, strip accents, collapse whitespace but keep word boundaries
    (`Liste des métiers en tension` -> `liste des metiers en tension`)."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join("".join(ch if ch.isalnum() else " " for ch in stripped).split())


# Generic phrases that name the tension list itself (or a generic job/permit notion) instead
# of an occupation: they must never fuzzy-match an unrelated ROME/FAP job.
_GENERIC_TENSION_PHRASES: tuple[str, ...] = (
    "metier en tension",
    "metiers en tension",
    "metier",
    "metiers",
    "liste des metiers en tension",
    "liste metiers en tension",
    "liste des metiers",
    "liste des emplois",
    "quels metiers en tension",
    "emploi",
    "emplois",
    "en tension",
    "tension",
    "travail",
    "poste",
    "salarie",
    "autorisation de travail",
    "changement de statut",
    "job in tension",
    "jobs in tension",
    "shortage occupation",
    "shortage occupations",
    "list of shortage occupations",
    "work permit",
    "job",
    "work",
    "position",
    "employee",
    "employment",
)

# Filler words ignored when deciding whether a query is only a generic phrase.
_GENERIC_TENSION_FILLERS: frozenset[str] = frozenset(
    {
        "le",
        "la",
        "les",
        "un",
        "une",
        "du",
        "de",
        "des",
        "en",
        "et",
        "au",
        "aux",
        "a",
        "quel",
        "quels",
        "quelle",
        "quelles",
        "est",
        "ce",
        "que",
        "quoi",
        "y",
        "liste",
        "the",
        "an",
        "of",
        "in",
        "is",
        "are",
        "what",
        "which",
        "list",
        "all",
        "any",
    }
)


def _is_generic_tension_query(query: str) -> bool:
    """True when the query is a generic phrase about the tension list / work permits rather
    than an occupation: the accent/case-normalized query equals a stop phrase, or contains
    one and everything left over is filler (« liste des métiers en tension », « quels
    métiers en tension ? »). A real occupation query (« poste de cuisinier ») keeps a
    non-filler token and is not generic."""
    remaining = _normalize_phrase(query)
    if not remaining:
        return True
    # Longest phrases first, so « autorisation de travail » is removed before « travail ».
    for phrase in sorted(_GENERIC_TENSION_PHRASES, key=len, reverse=True):
        remaining = re.sub(rf"\b{re.escape(phrase)}\b", " ", remaining)
    tokens = [t for t in remaining.split() if t not in _GENERIC_TENSION_FILLERS]
    return not tokens


_FUZZY_CUTOFF = 0.75
"""Strict difflib floor for the closest-label fallback: a bare similarity score pairs a
generic phrase with an unrelated métier (« métier en tension » vs « Métré de la
construction », ratio 0.61 at the old 0.55 cutoff), so a shared query token is required too."""


def _fuzzy_label_matches(query: str, candidate_labels: Iterable[str], limit: int = 5) -> list[str]:
    """Closest normalized labels to `query`: difflib ratio >= `_FUZZY_CUTOFF` AND at least one
    normalized query token (len >= 4) shared with the label, so only real occupation words
    fuzzy-match."""
    query_norm = _normalize_label(query)
    tokens = [
        t
        for t in (_normalize_label(w) for w in re.split(r"\W+", query, flags=re.UNICODE))
        if len(t) >= 4
    ]
    close = difflib.get_close_matches(
        query_norm, list(candidate_labels), n=max(1, limit), cutoff=_FUZZY_CUTOFF
    )
    return [c for c in close if any(t in c for t in tokens)]


def _expand_job_query(query: str) -> list[str]:
    """Normalized search terms for a free-text job query, including EN->FR alias expansion."""
    normalized = _normalize_label(query)
    terms = {normalized}
    for alias, french_terms in _JOB_QUERY_ALIASES.items():
        if _normalize_label(alias) in normalized:
            terms.update(_normalize_label(t) for t in french_terms)
    return [t for t in terms if len(t) >= 3]


class JobTensionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rome_code: str | None = Field(default=None, pattern=r"^[A-Na-n]\d{4}$")
    job_query: str | None = Field(default=None, min_length=2, max_length=80)
    region_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    mode: TensionMode = "exact_rome"
    regime_id: str = "general"
    """Drives the regime gate: under a complete-exclusivity labor regime (e.g.
    `algerian_1968`) the common-law tension list does not apply."""

    @model_validator(mode="after")
    def _require_mode_input(self) -> "JobTensionInput":
        required = {
            "exact_rome": self.rome_code,
            "search_job": self.job_query,
            "list_region": self.region_code,
        }[self.mode]
        if not required:
            raise ValueError(f"mode={self.mode!r} requires its matching input field")
        return self


@dataclass(frozen=True)
class TensionRecord:
    region_code: str
    region_name: str
    rome_code: str
    fap_code: str
    job_label: str
    arrete_nor: str
    arrete_date: date
    source_url: str


class TensionStore(Protocol):
    def find(self, rome_code: str, region_code: str | None = None) -> list[TensionRecord]: ...

    def find_by_region(self, region_code: str) -> list[TensionRecord]: ...

    def search_by_label(
        self, query: str, region_code: str | None = None, limit: int = 25
    ) -> list[TensionRecord]: ...

    def closest_by_label(
        self, query: str, region_code: str | None = None, limit: int = 5
    ) -> list[TensionRecord]: ...


class PostgresTensionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _to_records(self, rows: Iterable[TensionJob]) -> list[TensionRecord]:
        return [
            TensionRecord(
                region_code=r.region_code,
                region_name=r.region_name,
                rome_code=r.rome_code,
                fap_code=r.fap_code,
                job_label=r.job_label,
                arrete_nor=r.arrete_nor,
                arrete_date=r.arrete_date,
                source_url=r.source_url,
            )
            for r in rows
        ]

    def find(self, rome_code: str, region_code: str | None = None) -> list[TensionRecord]:
        stmt = select(TensionJob).where(func.upper(TensionJob.rome_code) == rome_code.upper())
        if region_code is not None:
            stmt = stmt.where(TensionJob.region_code == region_code)
        stmt = stmt.order_by(TensionJob.region_code)
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
        return self._to_records(rows)

    def find_by_region(self, region_code: str) -> list[TensionRecord]:
        stmt = (
            select(TensionJob)
            .where(TensionJob.region_code == region_code)
            .order_by(TensionJob.job_label)
        )
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
        return self._to_records(rows)

    def search_by_label(
        self, query: str, region_code: str | None = None, limit: int = 25
    ) -> list[TensionRecord]:
        """Case/accent-insensitive substring match on `job_label` with EN->FR alias expansion."""
        terms = _expand_job_query(query)
        if not terms:
            return []
        stmt = select(TensionJob)
        if region_code is not None:
            stmt = stmt.where(TensionJob.region_code == region_code)
        stmt = stmt.order_by(TensionJob.region_code, TensionJob.job_label)
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
        matches = [r for r in rows if any(term in _normalize_label(r.job_label) for term in terms)]
        return self._to_records(matches[: max(1, limit)])

    def closest_by_label(
        self, query: str, region_code: str | None = None, limit: int = 5
    ) -> list[TensionRecord]:
        """Fallback for a `search_job` with no exact hit: closest tension jobs in scope.

        Token overlap first (e.g. "développement" inside a label), then difflib similarity on
        normalized labels — deterministic, zero LLM, so the advisor can always orient the user
        toward the nearest listed métiers instead of a bare "not listed".
        """
        stmt = select(TensionJob)
        if region_code is not None:
            stmt = stmt.where(TensionJob.region_code == region_code)
        stmt = stmt.order_by(TensionJob.region_code, TensionJob.job_label)
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
        if not rows:
            return []
        # Tokenize the RAW query (normalizing first would merge words into one token).
        tokens = [
            t
            for t in (_normalize_label(w) for w in re.split(r"\W+", query, flags=re.UNICODE))
            if len(t) >= 4
        ]
        by_token = [r for r in rows if any(t in _normalize_label(r.job_label) for t in tokens)]
        if by_token:
            return self._to_records(by_token[: max(1, limit)])
        labels = {id(r): _normalize_label(r.job_label) for r in rows}
        close = set(_fuzzy_label_matches(query, labels.values(), limit=limit))
        return self._to_records([r for r in rows if labels[id(r)] in close])


def parse_tension_csv(path: Path) -> list[TensionRecord]:
    """Parse a UTF-8 CSV with columns `region_code,region_name,rome_code,fap_code,job_label`
    (optional `arrete_nor,arrete_date,source_url`)."""
    records: list[TensionRecord] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            region_code = clean_text(row.get("region_code"), 4)
            rome_code = clean_text(row.get("rome_code"), 8).upper()
            if not (_REGION_RE.match(region_code) and _ROME_RE.match(rome_code)):
                continue
            raw_date = clean_text(row.get("arrete_date"), 16)
            arrete_date = date.fromisoformat(raw_date) if raw_date else TENSION_ARRETE_DATE
            records.append(
                TensionRecord(
                    region_code=region_code,
                    region_name=clean_text(row.get("region_name"), 80),
                    rome_code=rome_code,
                    fap_code=clean_text(row.get("fap_code"), 16),
                    job_label=clean_text(row.get("job_label"), 160),
                    arrete_nor=clean_text(row.get("arrete_nor"), 24) or TENSION_ARRETE_NOR,
                    arrete_date=arrete_date,
                    source_url=_safe_source_url(row.get("source_url")),
                )
            )
    return records


def upsert_tension_records(engine: Engine, records: Iterable[TensionRecord]) -> int:
    """Idempotently upsert `TensionRecord` rows into Postgres `tension_jobs`."""
    rows = [
        {
            "region_code": r.region_code,
            "region_name": r.region_name,
            "rome_code": r.rome_code,
            "fap_code": r.fap_code,
            "job_label": r.job_label,
            "arrete_nor": r.arrete_nor,
            "arrete_date": r.arrete_date,
            "source_url": r.source_url,
        }
        for r in records
    ]
    if not rows:
        return 0
    stmt = pg_insert(TensionJob).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=[TensionJob.region_code, TensionJob.rome_code],
        set_={
            "region_name": stmt.excluded.region_name,
            "fap_code": stmt.excluded.fap_code,
            "job_label": stmt.excluded.job_label,
            "arrete_nor": stmt.excluded.arrete_nor,
            "arrete_date": stmt.excluded.arrete_date,
            "source_url": stmt.excluded.source_url,
        },
    )
    with Session(engine) as session, session.begin():
        session.execute(stmt)
    return len(rows)


TENSION_CACHE_TTL = timedelta(hours=24)
"""The tension list only changes when a new arrêté is imported; 24h bounds staleness."""


@dataclass
class JobTensionTool:
    """Cached deterministic lookup of the official regional tension list.

    The cache key includes mode + normalized query + region, so a user browsing tension jobs
    across multiple cities/regions gets one entry per (mode, query, region) and never a
    cross-region collision.
    """

    store: TensionStore
    cache: ToolCacheStore | None = None
    ttl: timedelta = TENSION_CACHE_TTL
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic_fn: Callable[[], float] = time.monotonic
    _executor: CachedExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._executor = CachedExecutor(
            tool_name="lookup_job_tension",
            ttl=self.ttl,
            cache=self.cache,
            now_fn=self.now_fn,
            monotonic_fn=self.monotonic_fn,
        )

    @staticmethod
    def _cache_key(params: JobTensionInput) -> str:
        # v3: the regime gate changed outputs; regime_id is part of the key so a gated
        # (regime-inapplicable) result never collides with a common-law one.
        region = params.region_code or "all"
        regime = params.regime_id
        if params.mode == "exact_rome":
            return f"v3:exact_rome:{str(params.rome_code).upper()}:{region}:{regime}"
        if params.mode == "search_job":
            return f"v3:search_job:{_normalize_label(str(params.job_query))}:{region}:{regime}"
        return f"v3:list_region:{region}:{regime}"

    def execute(self, params: JobTensionInput) -> ToolOutput | None:
        def _fetch(_now: datetime) -> dict[str, Any]:
            out = self._run(params)
            return {
                "tool_name": out.tool_name,
                "card": out.card,
                "facts": [asdict(f) for f in out.facts],
                "source_name": out.source_name,
                "source_url": out.source_url,
                "fetched_at": out.fetched_at,
            }

        data = self._executor.run(self._cache_key(params), _fetch)
        if data is None:
            return None
        return ToolOutput(
            tool_name=str(data["tool_name"]),
            card=dict(data["card"]),
            facts=tuple(ToolFact(**f) for f in data["facts"]),
            source_name=str(data["source_name"]),
            source_url=str(data["source_url"]),
            fetched_at=str(data["fetched_at"]),
        )

    def _run(self, params: JobTensionInput) -> ToolOutput:
        regime = get_regime(params.regime_id)
        if regime.exclusivity == "complete" and "labor" in regime.governed_domains:
            return self._execute_regime_inapplicable(params, regime)
        if params.mode == "search_job":
            return self._execute_search(params)
        if params.mode == "list_region":
            return self._execute_list_region(params)
        return self._execute_exact_rome(params)

    def _execute_regime_inapplicable(
        self, params: JobTensionInput, regime: RegimeSpec
    ) -> ToolOutput:
        """The métiers-en-tension list (arrêté du 21 mai 2025) is a common-law (CESEDA)
        dispense d'opposabilité: under a regime with complete exclusivity on the labor
        domain (e.g. the 1968 Franco-Algerian agreement) it does not apply, so no
        common-law lookup runs. The regime label comes from `sources/regimes.yaml`; no
        treaty clause is stated (AGENTS.md, rule 6)."""
        fetched_at = self.now_fn().date().isoformat()
        card: dict[str, Any] = {
            "tool": "lookup_job_tension",
            "mode": params.mode,
            "regime_id": regime.id,
            "regime_label": regime.label,
            "applicable": False,
            "reason": "regime_complete_exclusivity_labor",
            "source_name": TENSION_SOURCE_NAME,
            "source_url": TENSION_SOURCE_URL,
            "fetched_at": fetched_at,
        }
        fact = ToolFact(
            id=f"tension:regime_inapplicable:{regime.id}",
            label=f"Liste des métiers en tension (droit commun) — régime « {regime.label} »",
            value=(
                "non applicable : la liste des métiers en tension de l'arrêté du 21 mai 2025 "
                "relève du droit commun (CESEDA) et ne s'applique pas sous ce régime à "
                "exclusivité complète sur le domaine du travail"
            ),
            source_name=TENSION_SOURCE_NAME,
            source_url=TENSION_SOURCE_URL,
            fetched_at=fetched_at,
        )
        return ToolOutput(
            tool_name="lookup_job_tension",
            card=card,
            facts=(fact,),
            source_name=TENSION_SOURCE_NAME,
            source_url=TENSION_SOURCE_URL,
            fetched_at=fetched_at,
        )

    def _job_rows(self, records: list[TensionRecord]) -> list[dict[str, str]]:
        return [
            {
                "rome_code": r.rome_code,
                "fap_code": r.fap_code,
                "job_label": r.job_label,
                "region_code": r.region_code,
                "region_name": r.region_name,
            }
            for r in records
        ]

    def _execute_search(self, params: JobTensionInput) -> ToolOutput:
        query = str(params.job_query)
        matches = self.store.search_by_label(query, params.region_code, limit=25)
        # No exact/alias hit: fall back to the closest listed jobs so the advisor can orient
        # the user instead of answering a bare "not listed". Generic phrases about the
        # tension list itself (« métier en tension ») are not occupations: never fuzzy-match
        # them to an unrelated job.
        closest = (
            []
            if matches or _is_generic_tension_query(query)
            else self.store.closest_by_label(query, params.region_code, limit=5)
        )
        fetched_at = self.now_fn().date().isoformat()
        first = matches[0] if matches else (closest[0] if closest else None)
        source_url = _safe_source_url(first.source_url) if first else TENSION_SOURCE_URL
        examples = ", ".join(r.job_label for r in matches[:5])
        closest_examples = ", ".join(r.job_label for r in closest[:5])
        card: dict[str, Any] = {
            "tool": "lookup_job_tension",
            "mode": "search_job",
            "job_query": query,
            "region_code": params.region_code,
            "match_count": len(matches),
            "jobs": self._job_rows(matches),
            "closest_matches": self._job_rows(closest),
            "arrete_nor": first.arrete_nor if first else TENSION_ARRETE_NOR,
            "arrete_date": (first.arrete_date if first else TENSION_ARRETE_DATE).isoformat(),
            "source_name": TENSION_SOURCE_NAME,
            "source_url": source_url,
            "fetched_at": fetched_at,
        }
        scope = f" en région {params.region_code}" if params.region_code else " (toutes régions)"
        if matches:
            value = f"{len(matches)} métier(s) listé(s): {examples}"
        elif closest:
            value = (
                f"« {query} » n'est pas listé{scope}; métiers en tension les plus proches: "
                f"{closest_examples}"
            )
        else:
            value = f"aucun métier en tension listé ne correspond à « {query} »{scope}"
        fact = ToolFact(
            id=f"tension:search:{_normalize_label(query)}:{params.region_code or 'all'}",
            label=f"Métiers en tension correspondant à « {query} »{scope}",
            value=value,
            source_name=TENSION_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )
        return ToolOutput(
            tool_name="lookup_job_tension",
            card=card,
            facts=(fact,),
            source_name=TENSION_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )

    def _execute_list_region(self, params: JobTensionInput) -> ToolOutput:
        region_code = str(params.region_code)
        records = self.store.find_by_region(region_code)
        fetched_at = self.now_fn().date().isoformat()
        first = records[0] if records else None
        region_name = first.region_name if first else region_code
        source_url = _safe_source_url(first.source_url) if first else TENSION_SOURCE_URL
        examples = ", ".join(r.job_label for r in records[:5])
        card: dict[str, Any] = {
            "tool": "lookup_job_tension",
            "mode": "list_region",
            "region_code": region_code,
            "region_name": region_name,
            "total_count": len(records),
            "jobs": self._job_rows(records),
            "arrete_nor": first.arrete_nor if first else TENSION_ARRETE_NOR,
            "arrete_date": (first.arrete_date if first else TENSION_ARRETE_DATE).isoformat(),
            "source_name": TENSION_SOURCE_NAME,
            "source_url": source_url,
            "fetched_at": fetched_at,
        }
        fact = ToolFact(
            id=f"tension:region:{region_code}",
            label=f"Métiers en tension en région {region_name} ({region_code})",
            value=(
                f"{len(records)} métiers en tension listés en région {region_name} "
                f"(exemples: {examples}) — arrêté du 21 mai 2025, NOR TSSD2508346A"
            ),
            source_name=TENSION_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )
        return ToolOutput(
            tool_name="lookup_job_tension",
            card=card,
            facts=(fact,),
            source_name=TENSION_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )

    def _execute_exact_rome(self, params: JobTensionInput) -> ToolOutput:
        rome = str(params.rome_code).upper()
        matches = self.store.find(rome, params.region_code)
        fetched_at = self.now_fn().date().isoformat()
        in_tension = bool(matches)
        first = matches[0] if matches else None
        source_url = _safe_source_url(first.source_url) if first else TENSION_SOURCE_URL
        regions = [{"code": m.region_code, "name": m.region_name} for m in matches]
        card: dict[str, Any] = {
            "tool": "lookup_job_tension",
            "mode": "exact_rome",
            "rome_code": rome,
            "region_code": params.region_code,
            "in_tension": in_tension,
            "job_label": first.job_label if first else None,
            "fap_code": first.fap_code if first else None,
            "matching_regions": regions,
            "arrete_nor": first.arrete_nor if first else TENSION_ARRETE_NOR,
            "arrete_date": (first.arrete_date if first else TENSION_ARRETE_DATE).isoformat(),
            "source_name": TENSION_SOURCE_NAME,
            "source_url": source_url,
            "fetched_at": fetched_at,
        }
        region_desc = (
            f"région {params.region_code}"
            if params.region_code
            else (
                f"{len(regions)} région(s): {', '.join(r['name'] for r in regions[:5])}"
                if regions
                else "aucune région trouvée"
            )
        )
        facts = (
            ToolFact(
                id=f"tension:{rome}:{params.region_code or 'all'}",
                label=f"Métier en tension ROME {rome} ({region_desc})",
                value="oui (dispense d'opposabilité de la situation de l'emploi)"
                if in_tension
                else "non listé dans la table chargée pour cette zone",
                source_name=TENSION_SOURCE_NAME,
                source_url=source_url,
                fetched_at=fetched_at,
            ),
        )
        return ToolOutput(
            tool_name="lookup_job_tension",
            card=card,
            facts=facts,
            source_name=TENSION_SOURCE_NAME,
            source_url=source_url,
            fetched_at=fetched_at,
        )
