"""Ingestion pipeline: manifest -> loaders -> chunk drafts per source type.

Each loader returns a `LoadResult`. A source type is `complete` only when every source of that
type loaded without error; only complete types can remove stored chunks (see `ingestion.diff`).
"""

import io
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal

import httpx2
import yaml

from db.models import JOURNEY_STAGES
from ingestion.consolidation import consolidation_drafts, load_consolidation
from ingestion.drafts import ChunkDraft, SourceMeta, SourceType
from ingestion.legifrance.annex import annex_drafts
from ingestion.legifrance.client import (
    ArticleVersion,
    LegifranceClient,
    LegifranceError,
    NotFoundError,
)
from ingestion.legifrance.jorf import jorf_drafts
from ingestion.legifrance.juri import decision_drafts
from ingestion.legifrance.loader import article_drafts
from ingestion.legifrance.toc import TocIndex, resolve
from ingestion.manifest import MANIFEST_PATH, Annex, Code, Manifest
from ingestion.service_public.loader import sheet_drafts
from ingestion.service_public.parser import Sheet, parse_sheet_bytes

FEED_TIMEOUT_S = 120.0


@dataclass
class LoadResult:
    source_type: SourceType
    drafts: list[ChunkDraft] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.errors

    @property
    def sources(self) -> set[tuple[str, str]]:
        return {(d.source_type, d.source_id) for d in self.drafts}


# --- service-public ---------------------------------------------------------------------


def download_feed(url: str, http: httpx2.Client | None = None) -> bytes:
    client = http or httpx2.Client(timeout=FEED_TIMEOUT_S, follow_redirects=True)
    try:
        response = client.get(url)
        response.raise_for_status()
        return response.content
    finally:
        if http is None:
            client.close()


def read_sheets(manifest: Manifest, feed_zip: bytes) -> tuple[list[Sheet], list[str]]:
    sheets: list[Sheet] = []
    errors: list[str] = []
    with zipfile.ZipFile(io.BytesIO(feed_zip)) as archive:
        names = set(archive.namelist())
        for entry in manifest.fact_sheets.sheets:
            member = f"{entry.id}.xml"
            if member not in names:
                errors.append(f"{entry.id}: not in the feed")
                continue
            try:
                sheets.append(parse_sheet_bytes(archive.read(member)))
            except (ValueError, SyntaxError) as exc:
                errors.append(f"{entry.id}: {exc}")
    return sheets, errors


def load_fact_sheets(manifest: Manifest, sheets: list[Sheet], errors: list[str]) -> LoadResult:
    result = LoadResult("fact_sheet", errors=list(errors))
    entries = {e.id: e for e in manifest.fact_sheets.sheets}
    for sheet in sheets:
        result.drafts.extend(sheet_drafts(sheet, entries[sheet.id].meta()))
    return result


# --- Légifrance codes -------------------------------------------------------------------


def load_laws(
    manifest: Manifest,
    sheets: Iterable[Sheet],
    client: LegifranceClient,
    on: date,
    sources_dir: Path = MANIFEST_PATH.parent,
) -> LoadResult:
    result = LoadResult("law")
    sheets = list(sheets)
    stages = {e.id: e.journey_stages for e in manifest.fact_sheets.sheets}
    for code in manifest.laws.codes:
        try:
            index = TocIndex(client.table_of_contents(code.text_id, on))
        except LegifranceError as exc:
            result.errors.append(f"{code.label} table of contents: {exc}")
            continue
        citing: dict[str, set[str]] = {}
        for sheet in sheets:
            ids = _cited_articles(index, code, sheet, result)
            for article_id in ids:
                citing.setdefault(article_id, set()).update(stages.get(sheet.id, ()))
        for included in code.include_articles:
            citing.setdefault(included.article_id, set()).update(included.journey_stages)
        _fetch_articles(client, code, citing, on, result)
        for annex in code.annexes:
            _load_annex(client, code, annex, on, result)
    for entry in manifest.laws.consolidations:
        entry_meta = SourceMeta(
            authority="official",
            nationality_scope=entry.nationality_scope or "all",
            domain=entry.domain,
        )
        _load_consolidation(
            sources_dir / entry.path, entry.source_id, entry_meta, result, source_type="law"
        )
    return result


def _load_annex(
    client: LegifranceClient, code: Code, annex: Annex, on: date, result: LoadResult
) -> None:
    try:
        article = client.version_in_force(annex.article_id, on)
    except LegifranceError as exc:
        result.errors.append(f"{code.label} {annex.label}: {exc}")
        return
    points = {
        p.point: SourceMeta(domain=code.domain, journey_stages=p.journey_stages)
        for p in annex.points
    }
    drafts, missing = annex_drafts(article, annex.label, points, on, code_label=code.label)
    result.drafts.extend(drafts)
    result.errors.extend(f"{code.label} {annex.label}: point {p} not found" for p in missing)


def _cited_articles(index: TocIndex, code: Code, sheet: Sheet, result: LoadResult) -> list[str]:
    sections = [
        r.legi_id
        for r in sheet.references
        if r.kind == "section"
        and r.legi_id
        and (r.text_id == code.text_id or (r.text_id is None and r.title.startswith(code.title)))
    ]
    articles = [
        r.legi_id
        for r in sheet.references
        if r.kind == "article" and r.legi_id and r.title.startswith(code.title)
    ]
    resolution = resolve(index, sections, articles, max_section_articles=code.max_section_articles)
    result.notes.extend(
        f"{sheet.id}: section {cid} not in force in {code.label}"
        for cid in resolution.unresolved_sections
    )
    result.notes.extend(
        f"{sheet.id}: section {cid} skipped in {code.label}: over "
        f"{code.max_section_articles} in-force articles"
        for cid in resolution.skipped_oversized_sections
    )
    return [a for a in resolution.article_ids if a not in code.exclude_articles]


def _fetch_articles(
    client: LegifranceClient,
    code: Code,
    citing: dict[str, set[str]],
    on: date,
    result: LoadResult,
) -> None:
    # Several ids (versions, or a cited and an included id) can resolve to the same article:
    # index it once, with the union of their journey stages.
    found: dict[str, tuple[ArticleVersion, set[str]]] = {}
    for article_id, stage_set in citing.items():
        if article_id in code.exclude_articles:
            continue
        try:
            article = client.version_in_force(article_id, on)
        except NotFoundError as exc:
            result.notes.append(f"{code.label} {article_id}: {exc}")
            continue
        except LegifranceError as exc:
            result.errors.append(f"{code.label} {article_id}: {exc}")
            continue
        if article.id in code.exclude_articles:
            continue
        key = article.cid or article.id
        found.setdefault(key, (article, set()))[1].update(stage_set)
    for article, stage_set in found.values():
        meta = SourceMeta(
            domain=code.domain,
            journey_stages=tuple(s for s in JOURNEY_STAGES if s in stage_set),
        )
        result.drafts.extend(article_drafts(article, on, meta, code_label=code.label))


# --- treaties ---------------------------------------------------------------------------


def load_treaties(
    manifest: Manifest, client: LegifranceClient, sources_dir: Path = MANIFEST_PATH.parent
) -> LoadResult:
    result = LoadResult("treaty")
    default_scope = manifest.treaties.nationality_scope
    for entry in manifest.treaties.consolidations:
        entry_meta = SourceMeta(
            nationality_scope=entry.nationality_scope or default_scope,
            domain=entry.domain,
        )
        _load_consolidation(sources_dir / entry.path, entry.source_id, entry_meta, result)
    for text in manifest.treaties.texts:
        if text.status != "included":
            result.notes.append(f"{text.jorf_cid}: {text.status} ({text.title})")
            continue
        text_meta = SourceMeta(
            nationality_scope=text.nationality_scope or default_scope,
            domain=text.domain,
        )
        try:
            drafts = jorf_drafts(client.jorf_text(text.jorf_cid), text_meta)
        except LegifranceError as exc:
            result.errors.append(f"{text.jorf_cid}: {exc}")
            continue
        if not drafts:
            result.errors.append(f"{text.jorf_cid}: no text returned")
        result.drafts.extend(drafts)
    return result


# --- case law ---------------------------------------------------------------------------


def load_case_law(manifest: Manifest, client: LegifranceClient) -> LoadResult:
    result = LoadResult("case_law")
    for decision in manifest.case_law.decisions:
        try:
            drafts = decision_drafts(client.decision(decision.id), decision.meta())
        except LegifranceError as exc:
            result.errors.append(f"{decision.id}: {exc}")
            continue
        if not drafts:
            result.errors.append(f"{decision.id}: no text returned")
        result.drafts.extend(drafts)
    return result


def _load_consolidation(
    path: Path,
    source_id: str,
    meta: SourceMeta,
    result: LoadResult,
    source_type: Literal["treaty", "law"] = "treaty",
) -> None:
    try:
        consolidation = load_consolidation(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        result.errors.append(f"{path.name}: {exc}")
        return
    if consolidation.status != "verified":
        result.notes.append(f"{path.name}: {consolidation.status}, not indexed until verified")
        return
    result.drafts.extend(
        consolidation_drafts(consolidation, source_id, meta, source_type=source_type)
    )
