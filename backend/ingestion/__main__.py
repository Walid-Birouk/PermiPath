"""Ingestion CLI.

    cd backend
    uv run python -m ingestion run --all [--dry-run] [--date YYYY-MM-DD]
    uv run python -m ingestion run --source sp|legifrance|treaty [--dry-run]
    uv run python -m ingestion embed [--dry-run] [--limit N]

`run --dry-run` loads and chunks every selected source and prints a summary; it never touches
the database. Without it, chunks are synced to `DATABASE_URL` (versioning + changelog, D-003).
Domestic consolidations (`laws.consolidations`, e.g. the 2021 work-authorisation arrêté) are
loaded by `--source legifrance` as `law` chunks, not by `--source treaty`.
`embed` fills the missing chunk embeddings with `mistral-embed` (`MISTRAL_API_KEY`, billed per
input token); `embed --dry-run` only counts the chunks and characters it would send.

Exit codes: 0 success, 1 at least one source failed (others are still synced), 2 configuration.
"""

import argparse
import sys
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import httpx2
from pydantic import ValidationError

from ingestion.legifrance.client import LegifranceClient
from ingestion.legifrance.settings import PisteSettings
from ingestion.manifest import MANIFEST_PATH, load_manifest
from ingestion.pipeline import (
    LoadResult,
    download_feed,
    load_case_law,
    load_fact_sheets,
    load_laws,
    load_treaties,
    read_sheets,
)
from ingestion.service_public.parser import Sheet

EXIT_OK, EXIT_SOURCE_ERROR, EXIT_CONFIG_ERROR = 0, 1, 2
SOURCES = ("sp", "legifrance", "treaty", "case_law", "rules")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "embed":
        return _embed(args.dry_run, args.limit)
    if args.command == "contextualize":
        return _contextualize(args.dry_run, args.limit, args.force, args.workers)
    if args.command == "refresh-bm25":
        return _refresh_bm25()
    if args.command == "check-drift":
        return _check_drift(
            out=args.out,
            md_out=args.md_out,
            since_hours=args.since_hours,
            skip_db=args.skip_db,
            skip_smic=args.skip_smic,
            fail_on_drift=args.fail_on_drift,
        )
    if args.command == "import-tension":
        return _import_tension(args.csv_path, args.arrete_date, args.dry_run)
    selected = set(SOURCES) if args.all else {args.source}
    try:
        manifest = load_manifest(args.manifest)
    except (OSError, ValidationError) as exc:
        print(f"Config error: manifest {args.manifest}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    results: list[LoadResult] = []
    sheets: list[Sheet] = []
    sheet_errors: list[str] = []
    if selected & {"sp", "legifrance"}:
        try:
            feed = download_feed(manifest.fact_sheets.feed_url)
        except httpx2.HTTPError as exc:
            print(f"FAILED: service-public feed: {exc}", file=sys.stderr)
            return EXIT_SOURCE_ERROR
        sheets, sheet_errors = read_sheets(manifest, feed)
        if "sp" in selected:
            results.append(load_fact_sheets(manifest, sheets, sheet_errors))

    if selected & {"legifrance", "treaty", "case_law"}:
        client = _legifrance_client()
        if client is None:
            return EXIT_CONFIG_ERROR
        with client:
            if "legifrance" in selected:
                laws = load_laws(manifest, sheets, client, args.date, args.manifest.parent)
                if sheet_errors:
                    laws.errors.append("sheet references incomplete (feed errors)")
                results.append(laws)
            if "treaty" in selected:
                results.append(load_treaties(manifest, client, args.manifest.parent))
            if "case_law" in selected:
                results.append(load_case_law(manifest, client))

    for result in results:
        _print_result(result)
    if not args.dry_run and results:
        if manifest.reviewed_by is None:
            print("Note: manifest not reviewed yet (reviewed_by is null).")
        _sync(results)
    status = EXIT_OK if all(r.complete for r in results) else EXIT_SOURCE_ERROR
    if "rules" in selected:
        # After the sources: rules are checked against the index as it now stands.
        status = max(status, _rules(args.dry_run))
    return status


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ingestion")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="load, chunk and sync sources")
    which = run.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true", help="every source")
    which.add_argument("--source", choices=SOURCES)
    run.add_argument("--dry-run", action="store_true", help="no database access")
    run.add_argument(
        "--date",
        type=date.fromisoformat,
        default=datetime.now(UTC).date(),
        help="in-force date for legal texts (default: today, UTC)",
    )
    run.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    embed = sub.add_parser("embed", help="embed stored chunks that have no embedding")
    embed.add_argument("--dry-run", action="store_true", help="count only, no API call")
    embed.add_argument("--limit", type=int, default=None, help="embed at most N chunks")
    ctx = sub.add_parser(
        "contextualize",
        help="generate search_context prefixes for chunks missing or outdated",
    )
    ctx.add_argument("--dry-run", action="store_true", help="count and estimate tokens only")
    ctx.add_argument("--limit", type=int, default=None, help="contextualize at most N chunks")
    ctx.add_argument("--force", action="store_true", help="regenerate all chunks")
    ctx.add_argument("--workers", type=int, default=4, help="concurrent API requests")
    sub.add_parser("refresh-bm25", help="rebuild chunk_terms, term_idf, and doc_stats")
    drift = sub.add_parser("check-drift", help="check rules.yaml and live SMIC for drift")
    drift.add_argument("--out", type=Path, default=None, help="write JSON report to path")
    drift.add_argument("--md-out", type=Path, default=None, help="write Markdown summary to path")
    drift.add_argument("--since-hours", type=int, default=24, help="changelog lookback in hours")
    drift.add_argument("--skip-db", action="store_true", help="skip database rule-drift checks")
    drift.add_argument("--skip-smic", action="store_true", help="skip live Publicodes SMIC check")
    drift.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="exit with code 3 when drift alerts require human review",
    )
    tension = sub.add_parser(
        "import-tension", help="import regional métiers en tension CSV into Postgres"
    )
    tension.add_argument("csv_path", type=Path, help="path to official CSV file")
    tension.add_argument(
        "--arrete-date",
        type=date.fromisoformat,
        default=date(2025, 5, 21),
        help="date of the arrêté (default: 2025-05-21)",
    )
    tension.add_argument("--dry-run", action="store_true", help="parse and count only, no DB write")
    return parser


def _legifrance_client() -> LegifranceClient | None:
    try:
        settings = PisteSettings()
    except ValidationError:
        print("Config error: check PISTE_CLIENT_ID, PISTE_CLIENT_SECRET in .env", file=sys.stderr)
        return None
    return LegifranceClient(
        settings.endpoints(), settings.client_id, settings.client_secret.get_secret_value()
    )


def _print_result(result: LoadResult) -> None:
    chars = sum(len(d.text) for d in result.drafts)
    status = "complete" if result.complete else "INCOMPLETE"
    print(
        f"[{result.source_type}] {len(result.sources)} sources, {len(result.drafts)} chunks, "
        f"{chars} chars - {status}"
    )
    for note in result.notes:
        print(f"  note: {note}")
    for error in result.errors:
        print(f"  error: {error}", file=sys.stderr)


def _sync(results: list[LoadResult]) -> None:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.config import get_settings
    from db.session import make_engine
    from ingestion.store import sync

    engine = make_engine(get_settings().database_url)
    now = datetime.now(UTC)
    try:
        with Session(engine) as session, session.begin():
            changed = False
            for result in results:
                plan = sync(
                    session,
                    result.drafts,
                    result.sources,
                    now,
                    complete_source_types=[result.source_type] if result.complete else [],
                )
                if plan.changes:
                    changed = True
                counts = Counter(c.change_type for c in plan.changes)
                print(f"[{result.source_type}] synced: {dict(counts) or 'no changes'}")
            if changed:
                session.execute(text("SELECT refresh_bm25_stats()"))
    finally:
        engine.dispose()


def _rules(dry_run: bool) -> int:
    from sqlalchemy.orm import Session

    from app.config import get_settings
    from db.session import make_engine
    from ingestion.rules import check_rules, indexed_sources, load_rules_file, sync_rules

    try:
        rules = load_rules_file()
    except (OSError, ValidationError) as exc:
        print(f"Config error: rules file: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as session, session.begin():
            if dry_run:
                sources = indexed_sources(session, {r.source for r in rules.rules})
                loaded, errors = 0, check_rules(rules, sources)
            else:
                loaded, errors = sync_rules(session, rules, datetime.now(UTC))
    finally:
        engine.dispose()
    verified = sum(1 for r in rules.rules if r.verified_at is not None)
    for error in errors:
        print(f"  error: {error}", file=sys.stderr)
    state = "checked" if dry_run else f"{loaded} loaded"
    print(
        f"[rules] {len(rules.rules)} rows, {verified} verified, {state}"
        f"{' - FAILED' if errors else ''}"
    )
    return EXIT_SOURCE_ERROR if errors else EXIT_OK


def _embed(dry_run: bool, limit: int | None) -> int:
    from sqlalchemy.orm import Session

    from app.config import get_settings
    from db.session import make_engine
    from ingestion.embed import EmbedReport, batches, embed_pending, pending_chunks
    from rag.embeddings import EmbeddingError, MistralEmbedder

    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        if dry_run:
            with Session(engine) as session:
                chunks = pending_chunks(session, limit)
            chars = sum(len(c.input) for c in chunks)
            requests = sum(1 for _ in batches(chunks))
            print(f"[embed] dry run: {len(chunks)} chunks, {chars} chars, {requests} requests")
            return EXIT_OK
        if settings.mistral_api_key is None:
            print("Config error: MISTRAL_API_KEY is not set in .env", file=sys.stderr)
            return EXIT_CONFIG_ERROR

        def progress(report: EmbedReport) -> None:
            print(f"  {report.chunks} chunks embedded, {report.prompt_tokens} tokens", flush=True)

        with MistralEmbedder(settings.mistral_api_key.get_secret_value()) as embedder:
            try:
                report = embed_pending(engine, embedder, limit, on_batch=progress)
            except EmbeddingError as exc:
                print(f"FAILED: {exc}", file=sys.stderr)
                return EXIT_SOURCE_ERROR
        print(
            f"[embed] {embedder.model}: {report.chunks} chunks, {report.requests} requests, "
            f"{report.prompt_tokens} prompt tokens, {report.skipped} skipped (changed meanwhile)"
        )
        return EXIT_OK
    finally:
        engine.dispose()


def _check_drift(
    *,
    out: Path | None,
    md_out: Path | None,
    since_hours: int,
    skip_db: bool,
    skip_smic: bool,
    fail_on_drift: bool,
) -> int:
    import json

    from sqlalchemy.orm import Session

    from app.config import get_settings
    from db.session import make_engine
    from ingestion.drift import render_drift_markdown, run_drift_check
    from tools.salary import PublicodesClient

    publicodes = None if skip_smic else PublicodesClient()
    engine = None if skip_db else make_engine(get_settings().database_url)
    try:
        if engine is not None:
            with Session(engine) as session:
                report = run_drift_check(
                    session=session, publicodes=publicodes, since_hours=since_hours
                )
        else:
            report = run_drift_check(session=None, publicodes=publicodes, since_hours=since_hours)
    finally:
        if engine is not None:
            engine.dispose()

    markdown = render_drift_markdown(report)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(markdown, encoding="utf-8")

    print(
        f"[drift] needs_review={report.needs_review}, "
        f"rule_alerts={len(report.rule_alerts)}, "
        f"smic_alert={report.smic_alert is not None}, "
        f"live_smic={report.live_smic_monthly_eur}"
    )
    if report.errors:
        for err in report.errors:
            print(f"  error: {err}", file=sys.stderr)
    if fail_on_drift and report.needs_review:
        return 3
    return EXIT_SOURCE_ERROR if report.errors else EXIT_OK


def _import_tension(csv_path: Path, arrete_date: date, dry_run: bool) -> int:
    from app.config import get_settings
    from db.session import make_engine
    from tools.tension import parse_tension_csv, upsert_tension_records

    try:
        records = parse_tension_csv(csv_path)
    except OSError as exc:
        print(f"Config error: tension CSV {csv_path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    if dry_run:
        print(f"[tension] dry run: {len(records)} valid rows parsed from {csv_path}")
        return EXIT_OK
    engine = make_engine(get_settings().database_url)
    try:
        count = upsert_tension_records(engine, records)
    finally:
        engine.dispose()
    print(f"[tension] upserted {count} rows (arrêté {arrete_date.isoformat()})")
    return EXIT_OK


def _contextualize(dry_run: bool, limit: int | None, force: bool, workers: int) -> int:
    from app.config import get_settings
    from db.session import make_engine
    from ingestion.contextualize import (
        ContextError,
        ContextReport,
        MistralContextGenerator,
        contextualize_chunks,
    )

    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        if dry_run:
            report = contextualize_chunks(engine, None, dry_run=True, limit=limit, force=force)
            print(
                f"[contextualize] dry run: {report.chunks} chunks, "
                f"~{report.estimated_prompt_tokens} prompt tokens"
            )
            return EXIT_OK
        if settings.mistral_api_key is None:
            print("Config error: MISTRAL_API_KEY is not set in .env", file=sys.stderr)
            return EXIT_CONFIG_ERROR

        def progress(rep: ContextReport) -> None:
            if rep.requests % 50 == 0:
                print(
                    f"  {rep.chunks} chunks contextualized, "
                    f"{rep.prompt_tokens} in / {rep.completion_tokens} out tokens",
                    flush=True,
                )

        with MistralContextGenerator(
            settings.mistral_api_key.get_secret_value(), model=settings.context_model
        ) as gen:
            try:
                report = contextualize_chunks(
                    engine,
                    gen,
                    limit=limit,
                    force=force,
                    workers=workers,
                    on_progress=progress,
                )
            except ContextError as exc:
                print(f"FAILED: {exc}", file=sys.stderr)
                return EXIT_SOURCE_ERROR
        print(
            f"[contextualize] {gen.model}: {report.chunks} chunks, {report.requests} requests, "
            f"{report.prompt_tokens} prompt / {report.completion_tokens} completion tokens, "
            f"{report.skipped} skipped"
        )
        return EXIT_OK
    finally:
        engine.dispose()


def _refresh_bm25() -> int:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.config import get_settings
    from db.session import make_engine

    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as session, session.begin():
            session.execute(text("SELECT refresh_bm25_stats()"))
            row = session.execute(
                text("SELECT d.n_docs, d.avg_len, (SELECT count(*) FROM term_idf) FROM doc_stats d")
            ).one()
        print(f"[bm25] n_docs={row[0]}, avg_len={row[1]:.2f}, term_idf={row[2]}")
        return EXIT_OK
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
