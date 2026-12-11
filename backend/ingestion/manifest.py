"""`sources/manifest.yaml`: the list of indexed sources and their metadata, reviewed by the
maintainer before embedding."""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.config import ROOT_ENV_FILE
from ingestion.drafts import Domain, SourceMeta

MANIFEST_PATH = ROOT_ENV_FILE.parent / "sources" / "manifest.yaml"

JourneyStage = Literal["arriving", "renewing", "working", "finishing", "job_offer", "settling"]
"""Same values as `db.models.JOURNEY_STAGES` (checked by tests)."""

_SLUG = r"^[a-z0-9_]+$"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SheetEntry(_Model):
    id: str = Field(pattern=r"^F\d+$")
    title: str
    journey_stages: tuple[JourneyStage, ...] = ()
    nationality_scope: str = Field(default="all", pattern=_SLUG)
    domain: Domain = "immigration"
    note: str = ""

    def meta(self) -> SourceMeta:
        return SourceMeta(
            nationality_scope=self.nationality_scope,
            domain=self.domain,
            journey_stages=self.journey_stages,
        )


class FactSheets(_Model):
    feed_url: str
    sheets: tuple[SheetEntry, ...]
    excluded: tuple[SheetEntry, ...] = ()


class AnnexPoint(_Model):
    point: int = Field(ge=1)
    journey_stages: tuple[JourneyStage, ...]


class Annex(_Model):
    """A tabular annex indexed row by row (only the listed points)."""

    article_id: str = Field(pattern=r"^LEGIARTI\d+$")
    """Any version of the annex article; the version in force is resolved at ingestion."""
    label: str
    points: tuple[AnnexPoint, ...]
    note: str = ""


class IncludedArticle(_Model):
    """An article indexed although no selected sheet cites it."""

    article_id: str = Field(pattern=r"^LEGIARTI\d+$")
    """Any version of the article; the version in force is resolved at ingestion."""
    label: str
    """Article number, for readers of the manifest (e.g. `R431-17`)."""
    journey_stages: tuple[JourneyStage, ...]
    note: str = ""


class Code(_Model):
    text_id: str = Field(pattern=r"^LEGITEXT\d+$")
    label: str
    title: str
    domain: Domain = "immigration"
    exclude_articles: tuple[str, ...] = ()
    """LEGIARTI ids (any version) never indexed as whole articles, even when cited."""

    max_section_articles: int = Field(default=50, ge=1)
    """Safety cap: a cited section expanding to more in-force articles than this is skipped
    (see `ingestion.legifrance.toc.resolve`)."""
    include_articles: tuple[IncludedArticle, ...] = ()
    """Articles indexed in addition to the cited ones. When an article is also cited, its
    journey stages are the union of both."""
    annexes: tuple[Annex, ...] = ()
    note: str = ""


class ConsolidationEntry(_Model):
    """A consolidated text kept in `sources/` (see `ingestion.consolidation`). Under
    `treaties.consolidations` it is indexed as `treaty`; under `laws.consolidations` as
    `law` (domestic instruments such as an arrêté)."""

    source_id: str = Field(pattern=r"^[a-z0-9-]+$")
    path: str
    """Relative to the manifest's directory."""
    nationality_scope: str | None = Field(default=None, pattern=_SLUG)
    domain: Domain = "immigration"
    note: str = ""


# Backward-compatible alias: bilateral-agreement consolidations.
TreatyConsolidation = ConsolidationEntry


class Laws(_Model):
    """Articles of these codes cited by the selected sheets (sections expanded through the
    table of contents). Each article inherits the journey stages of the sheets citing it."""

    codes: tuple[Code, ...]
    consolidations: tuple[ConsolidationEntry, ...] = ()
    """Domestic instruments (arrêtés, ...) kept as verified consolidations in `sources/`,
    indexed as `law` chunks (loaded by `ingestion.pipeline.load_laws`)."""


class TreatyText(_Model):
    jorf_cid: str = Field(pattern=r"^JORFTEXT\d+$")
    title: str
    status: Literal["included", "pending"]
    nationality_scope: str | None = Field(default=None, pattern=_SLUG)
    domain: Domain = "immigration"
    note: str = ""


class Treaties(_Model):
    nationality_scope: str = Field(default="algerian", pattern=_SLUG)
    texts: tuple[TreatyText, ...]
    consolidations: tuple[TreatyConsolidation, ...] = ()


class Decision(_Model):
    """A court decision published on Légifrance (`consult/juri`), indexed as `case_law`."""

    id: str = Field(pattern=r"^(CETA|JURI)TEXT\d+$")
    title: str
    journey_stages: tuple[JourneyStage, ...] = ()
    nationality_scope: str = Field(default="all", pattern=_SLUG)
    domain: Domain = "immigration"
    note: str = ""

    def meta(self) -> SourceMeta:
        return SourceMeta(
            nationality_scope=self.nationality_scope,
            domain=self.domain,
            journey_stages=self.journey_stages,
        )


class CaseLaw(_Model):
    """Decisions that settle how the indexed texts apply (e.g. which source governs)."""

    decisions: tuple[Decision, ...] = ()


class Manifest(_Model):
    version: Literal[1]
    reviewed_by: str | None = None
    reviewed_at: date | None = None
    fact_sheets: FactSheets
    laws: Laws
    treaties: Treaties
    case_law: CaseLaw = CaseLaw()


def load_manifest(path: Path = MANIFEST_PATH) -> Manifest:
    return Manifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
