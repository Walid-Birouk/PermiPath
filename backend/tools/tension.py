"""Zero-auth regional shortage-occupation (`métiers en tension`) lookup tool (D-029).

Reads the local Postgres `tension_jobs` table populated from the official Arrêté du 21 mai 2025
(NOR: TSSD2508346A, ELI: https://www.legifrance.gouv.fr/eli/arrete/2025/5/21/TSSD2508346A/jo/texte).
Zero runtime network calls; sub-5ms deterministic lookup.
"""

import csv
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from db.models import TensionJob
from tools.runtime import ToolFact, ToolOutput, clean_text

TENSION_ARRETE_NOR = "TSSD2508346A"
TENSION_ARRETE_DATE = date(2025, 5, 21)
TENSION_SOURCE_NAME = "Arrêté du 21 mai 2025 (métiers en tension, NOR TSSD2508346A)"
TENSION_SOURCE_URL = "https://www.legifrance.gouv.fr/eli/arrete/2025/5/21/TSSD2508346A/jo/texte"

_ROME_RE = re.compile(r"^[A-N]\d{4}$", re.IGNORECASE)
_REGION_RE = re.compile(r"^\d{2}$")


class JobTensionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rome_code: str = Field(pattern=r"^[A-Na-n]\d{4}$")
    region_code: str | None = Field(default=None, pattern=r"^\d{2}$")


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


class PostgresTensionStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def find(self, rome_code: str, region_code: str | None = None) -> list[TensionRecord]:
        stmt = select(TensionJob).where(func.upper(TensionJob.rome_code) == rome_code.upper())
        if region_code is not None:
            stmt = stmt.where(TensionJob.region_code == region_code)
        stmt = stmt.order_by(TensionJob.region_code)
        with Session(self._engine) as session:
            rows = session.execute(stmt).scalars().all()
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
                    source_url=clean_text(row.get("source_url"), 300) or TENSION_SOURCE_URL,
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


@dataclass
class JobTensionTool:
    """Deterministic lookup of whether a ROME code is on the official regional tension list."""

    store: TensionStore
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)

    def execute(self, params: JobTensionInput) -> ToolOutput:
        rome = params.rome_code.upper()
        matches = self.store.find(rome, params.region_code)
        fetched_at = self.now_fn().date().isoformat()
        in_tension = bool(matches)
        first = matches[0] if matches else None
        source_url = first.source_url if first else TENSION_SOURCE_URL
        regions = [{"code": m.region_code, "name": m.region_name} for m in matches]
        card: dict[str, Any] = {
            "tool": "lookup_job_tension",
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
