"""READ-ONLY Task 1 diagnostic: run the Turn 1 Algerian student->salarie query (golden v3_002)
through the live in-process graph, 1 run per invocation, and dump the full intermediate trace.

Guardrails honoured here:
- No /ask endpoint: the graph is built in-process, so no `query_logs` row is written.
- Postgres is forced read-only: a `before_cursor_execute` guard raises on any non-SELECT
  statement, and the tool-cache `put` methods are no-oped (external API calls still run).
- Nothing under backend/rag, backend/tools, backend/app or sources/ is modified.

Run (one pipeline run per call, < 60 s each):
    uv run --project backend python -m evals.bench.task1_turn1 --run-id r1
"""

import argparse
import json
import re
import time
from contextlib import contextmanager
from datetime import date
from typing import Any

from evals import REPO_ROOT

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task1_runs.jsonl"

QUESTION = (
    "Je suis algérien, je viens d'obtenir mon Master 2 en France et doctolib me propose un CDI "
    "à 42 000 € brut par an. Est-ce que je peux demander un titre Talent - salarié qualifié ou "
    "une carte RECE ? Sinon, quelle est la procédure et est-ce que l'opposabilité de l'emploi "
    "s'applique ?"
)

# Chunks the diagnostic must report on.
WATCH_IDS = (
    "accord-franco-algerien-1968:article-7",
    "F2215",
    "F2733",
    "R. 5221-20",
    "arrete-2021-04-01-autorisation-travail:article-3",
)


class RecordingTracer:
    """Tracer protocol impl that records every node observation (D-021 shape)."""

    capture = True

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    @contextmanager
    def observe(self, name: str, as_type: str, **fields: Any):
        rec: dict[str, Any] = {"name": name, "type": as_type, "input": fields}
        self.records.append(rec)
        obs = _Obs(rec)
        yield obs


class _Obs:
    def __init__(self, rec: dict[str, Any]) -> None:
        self._rec = rec

    def update(self, **fields: Any) -> None:
        for k, v in fields.items():
            if isinstance(v, str) and len(v) > 4000:
                v = v[:4000] + "…[truncated]"
            self._rec[k] = v


def make_readonly_engine(url: str):
    from sqlalchemy import event

    from db.session import make_engine

    engine = make_engine(url)
    blocked: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _guard(conn, cursor, statement, parameters, context, executemany):
        head = re.sub(r"\s+", " ", statement.strip().lower())
        allowed = (
            "select",
            "with",
            "show",
            "set",
            "reset",
            "begin",
            "commit",
            "rollback",
            "release",
            "savepoint",
            "explain",
            "values",
            "table",
        )
        if not head.startswith(allowed):
            blocked.append(statement[:200])
            raise RuntimeError(f"READ-ONLY GUARD blocked write: {statement[:120]}")

    engine._bench_blocked = blocked  # type: ignore[attr-defined]
    return engine


def build_readonly_agent():
    """Replicates app.ask.make_agent wiring but with a recording tracer and no-op cache writes."""
    from app.config import get_settings
    from app.locations import get_location_searcher
    from ingestion.annuaire.client import AnnuaireClient
    from rag.embeddings import MistralEmbedder
    from rag.extract import MistralIntentExtractor
    from rag.graph import Deps, build_graph
    from rag.local_office import LocalOfficeTool, PostgresOfficeCache
    from rag.retrieval import HybridRetriever
    from rag.rules import RulesTool
    from tools.employer import EmployerLookupTool
    from tools.runtime import PostgresToolCache
    from tools.salary import SalaryThresholdTool, load_salary_thresholds
    from tools.tension import JobTensionTool, PostgresTensionStore

    # No-op the cache writes (tool_cache / office cache upserts) — external API calls still run.
    PostgresToolCache.put = lambda self, *a, **k: None  # type: ignore[assignment]
    PostgresOfficeCache.put = lambda self, *a, **k: None  # type: ignore[assignment]

    settings = get_settings()
    key = settings.mistral_api_key.get_secret_value()
    db_url = settings.database_url
    engine = make_readonly_engine(
        db_url.get_secret_value() if hasattr(db_url, "get_secret_value") else db_url
    )
    tracer = RecordingTracer()
    from rag.tracing import TracedEmbedder

    embedder = TracedEmbedder(MistralEmbedder(key), tracer)
    retriever = HybridRetriever(engine, embedder)
    rules = RulesTool(engine, include_unverified=False)
    office_tool = LocalOfficeTool(AnnuaireClient(), cache=PostgresOfficeCache(engine))
    tool_cache = PostgresToolCache(engine)
    from app.ask import default_answerer

    graph = build_graph(
        Deps(
            retriever,
            default_answerer(),
            rules,
            tracer,
            local_office=office_tool,
            enabled_topics=frozenset(settings.enabled_topics),
            salary_tool=SalaryThresholdTool(
                cache=tool_cache, thresholds=load_salary_thresholds(engine)
            ),
            employer_tool=EmployerLookupTool(cache=tool_cache),
            tension_tool=JobTensionTool(store=PostgresTensionStore(engine), cache=tool_cache),
            extractor=MistralIntentExtractor(key, model=settings.extractor_model),
            location_searcher=get_location_searcher(),
        )
    )
    return graph, tracer, engine


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--judge", action="store_true", help="also run the MistralJudge offline on kept sentences"
    )
    args = parser.parse_args()

    from app.config import get_settings

    graph, tracer, engine = build_readonly_agent()
    request = {
        "question": QUESTION,
        "lang": "fr",
        "nationality": "algerian",
        "on": date.today(),
        "history": [],
    }
    t0 = time.perf_counter()
    state = graph.invoke(request)
    latency_ms = (time.perf_counter() - t0) * 1000

    search = state.get("search")
    chunks = []
    if search is not None:
        for c in search.chunks[:10]:
            chunks.append(
                {
                    "id": c.id,
                    "source_id": c.source_id,
                    "title": c.title,
                    "score": round(c.score, 5),
                }
            )
    draft = state.get("draft")
    raw_sentences = (
        [{"text": s.text, "chunk_ids": list(s.chunk_ids), "role": s.role} for s in draft.sentences]
        if draft
        else []
    )
    checked = state.get("checked")
    dropped = (
        [
            {
                "text": d.sentence.text,
                "reason": d.reason,
                "detail": d.detail,
                "chunk_ids": list(d.sentence.chunk_ids),
            }
            for d in checked.dropped
        ]
        if checked
        else []
    )
    kept = (
        [{"text": s.text, "chunk_ids": list(s.chunk_ids), "role": s.role} for s in checked.kept]
        if checked
        else []
    )
    jev = state.get("jev")

    judge_out = None
    if args.judge and checked and checked.kept:
        from rag.faithfulness import MistralJudge, citable_texts

        settings = get_settings()
        tool_facts = [f for o in state.get("tool_outputs", []) for f in o.facts]
        sources = citable_texts(search.chunks, state.get("rules", []), state["lang"], tool_facts)
        judge = MistralJudge(settings.mistral_api_key.get_secret_value())
        tj0 = time.perf_counter()
        judged = judge.judge(QUESTION, checked.kept, sources)
        judge_out = {
            "latency_ms": round((time.perf_counter() - tj0) * 1000, 1),
            "model": judged.model,
            "verdicts": [
                {"text": v.sentence.text, "verdict": v.verdict, "reason": v.reason}
                for v in judged.verdicts
            ],
        }

    result = {
        "run_id": args.run_id,
        "latency_ms": round(latency_ms, 1),
        "response_kind": state["response"]["kind"],
        "abstain_reason": state.get("abstain_reason") or state["response"].get("abstain_reason"),
        "governing": state["response"].get("governing"),
        "regime_id": state["response"].get("regime_id") or state.get("regime_id"),
        "dual_regime_ids": state.get("dual_regime_ids"),
        "explicit_regime_set": state.get("explicit_regime_set"),
        "jev_regime": jev.regime if jev else None,
        "jev_regime_probabilities": jev.regime_probabilities if jev else None,
        "jev_topic": jev.topic if jev else None,
        "extract_skipped": state.get("extract_skipped"),
        "rule_ids": [r.id for r in state.get("rules", [])],
        "tools_invoked": state.get("tools_invoked", []),
        "top10_chunks": chunks,
        "watch_ids_present": {
            w: any(w in c["id"] or w in c["source_id"] for c in chunks) for w in WATCH_IDS
        },
        "raw_draft_sentences": raw_sentences,
        "dropped_sentences": dropped,
        "kept_sentences": kept,
        "judge": judge_out,
        "db_writes_blocked": getattr(engine, "_bench_blocked", []),
        "trace_nodes": [
            {k: v for k, v in r.items() if k != "input"} | {"input": r.get("input")}
            for r in tracer.records
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(
        json.dumps(
            {k: v for k, v in result.items() if k != "trace_nodes"},
            ensure_ascii=False,
            indent=1,
        )[:4000]
    )


if __name__ == "__main__":
    main()
