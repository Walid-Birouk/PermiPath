"""READ-ONLY Task 2b (part 2): passage/source screening for Hybrid CAG-RAG Regime Pack routing.

For a stratified 20-item slice of golden_v3 plus the Algerian Turn-1 (v3_002) and the
Algerian follow-up (v2_015): run the live hybrid retrieval (read-only), take the top-20
candidate chunks, and screen each with a single jev-1.14.0 `Score` call (the production
rerank rubric from rag.jev_router._RERANK_QUESTION, threshold 1.2). Reports recall@selected
of must_cite sources, candidate reduction %, and per-call latency. Checks specifically
whether fact_sheet:F2733 and arrete-2021-04-01-autorisation-travail:article-3 survive.

gemini-decision-1 is BLOCKED (no GEMINI_API_KEY / GOOGLE_API_KEY in this environment).

Run:
    uv run --project backend python -m evals.bench.task2b_screening
"""

import asyncio
import json
import time
from collections import defaultdict
from datetime import date

from typesafe_sdk import AsyncTypeSafeClient

from evals import REPO_ROOT
from evals.golden_set import load_golden_set
from rag.jev_router import _RERANK_QUESTION
from rag.search import search

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task2b_screening.json"
SET_PATH = REPO_ROOT / "evals" / "golden" / "golden_v3.yaml"
JEV_MODEL = "jev-1.14.0"
THRESHOLD = 1.2
TOP_K = 20
CONCURRENCY = 6
EXTRA_IDS = ("v3_002", "v2_015")
WATCH_REFS = ("fact_sheet:F2733", "arrete-2021-04-01-autorisation-travail:article-3")


def stratified_slice(items, k: int = 20) -> list:
    by_cat: dict[str, list] = defaultdict(list)
    for it in items:
        by_cat[it.category].append(it)
    cats = sorted(by_cat, key=lambda c: -len(by_cat[c]))
    picked: list = []
    # round-robin across categories for balance, then fill
    import itertools

    for cat in itertools.cycle(cats):
        if len(picked) >= k:
            break
        if by_cat[cat]:
            picked.append(by_cat[cat].pop(0))
    for cat in cats:
        if len(picked) >= k:
            break
        while by_cat[cat] and len(picked) < k:
            picked.append(by_cat[cat].pop(0))
    return picked


async def screen_item(client: AsyncTypeSafeClient, sem: asyncio.Semaphore, item, retriever) -> dict:
    found = search(
        retriever,
        item.question,
        item.nationality == "algerian",
        date.today(),
        depth=TOP_K,
        regime_id=item.effective_regime,
        stage=item.stage,
        domain=item.domain if item.domain in ("immigration", "labor") else None,
    )
    candidates = found.chunks[:TOP_K]
    must_refs = [m for m in (item.must_cite or []) if not m.startswith("tool:")]

    async def score_chunk(chunk) -> dict:
        async with sem:
            for attempt in range(2):
                t0 = time.perf_counter()
                try:
                    resp = await client.system_one(
                        state={
                            "question": item.question,
                            "chunk_text": f"{chunk.title}\n{chunk.text[:2000]}",
                        },
                        questions=_RERANK_QUESTION,
                        model=JEV_MODEL,
                        timeout=15.0,
                    )
                    dt = (time.perf_counter() - t0) * 1000
                    return {
                        "id": chunk.id,
                        "source_ref": chunk.source_ref,
                        "score": resp.scores["relevance"].score,
                        "latency_ms": dt,
                    }
                except Exception:
                    if attempt == 1:
                        return {
                            "id": chunk.id,
                            "source_ref": chunk.source_ref,
                            "score": -1.0,
                            "latency_ms": 0.0,
                            "error": True,
                        }
                    await asyncio.sleep(0.5)
        return {
            "id": chunk.id,
            "source_ref": chunk.source_ref,
            "score": -1.0,
            "latency_ms": 0.0,
            "error": True,
        }

    scored = await asyncio.gather(*[score_chunk(c) for c in candidates])
    kept = [s for s in scored if s["score"] >= THRESHOLD]
    kept_refs = {s["source_ref"] for s in kept}
    hits = [m for m in must_refs if any(m == r or m in r for r in kept_refs)]
    recall = len(hits) / len(must_refs) if must_refs else None
    lats = sorted(s["latency_ms"] for s in scored)

    def pct(q: float) -> float:
        if not lats:
            return 0.0
        k = max(0, min(len(lats) - 1, round(q * (len(lats) - 1))))
        return lats[k]

    return {
        "id": item.id,
        "regime": item.effective_regime,
        "category": item.category,
        "n_candidates": len(candidates),
        "n_kept": len(kept),
        "reduction_pct": round(100 * (1 - len(kept) / len(candidates)), 1) if candidates else None,
        "must_cite": must_refs,
        "recall_at_selected": round(recall, 3) if recall is not None else None,
        "missed": [m for m in must_refs if m not in hits],
        "watch_survived": {w: any(w in r for r in kept_refs) for w in WATCH_REFS},
        "watch_in_candidates": {w: any(w in c.source_ref for c in candidates) for w in WATCH_REFS},
        "p50_ms": round(pct(0.5), 1),
        "p95_ms": round(pct(0.95), 1),
        "kept_ids": [s["id"] for s in kept],
        "scores": {s["id"]: s["score"] for s in scored},
    }


async def main() -> None:
    import os

    from app.config import get_settings
    from evals.bench.task1_turn1 import make_readonly_engine
    from rag.embeddings import MistralEmbedder
    from rag.retrieval import HybridRetriever

    golden = load_golden_set(SET_PATH)
    verified = [i for i in golden.items if i.verified]
    slice_items = stratified_slice(verified, 20)
    by_id = {i.id: i for i in verified}
    items = slice_items + [
        by_id[i] for i in EXTRA_IDS if i in by_id and by_id[i] not in slice_items
    ]

    settings = get_settings()
    key = os.environ.get("TYPESAFE_API_KEY") or settings.typesafe_api_key
    key = key.get_secret_value() if hasattr(key, "get_secret_value") else key
    mistral_key = settings.mistral_api_key.get_secret_value()
    engine = make_readonly_engine(
        settings.database_url.get_secret_value()
        if hasattr(settings.database_url, "get_secret_value")
        else settings.database_url
    )
    retriever = HybridRetriever(engine, MistralEmbedder(mistral_key))

    sem = asyncio.Semaphore(CONCURRENCY)
    async with AsyncTypeSafeClient(api_key=key) as client:
        results = await asyncio.gather(*[screen_item(client, sem, it, retriever) for it in items])

    recalls = [r["recall_at_selected"] for r in results if r["recall_at_selected"] is not None]
    report = {
        "model": JEV_MODEL,
        "threshold": THRESHOLD,
        "n_items": len(results),
        "item_ids": [r["id"] for r in results],
        "mean_recall_at_selected": round(sum(recalls) / len(recalls), 3) if recalls else None,
        "mean_reduction_pct": round(
            sum(r["reduction_pct"] for r in results if r["reduction_pct"] is not None)
            / max(1, sum(1 for r in results if r["reduction_pct"] is not None)),
            1,
        ),
        "mean_p50_ms": round(sum(r["p50_ms"] for r in results) / len(results), 1),
        "mean_p95_ms": round(sum(r["p95_ms"] for r in results) / len(results), 1),
        "items": results,
        "watch_summary": {
            r["id"]: {"survived": r["watch_survived"], "in_candidates": r["watch_in_candidates"]}
            for r in results
            if r["id"] in EXTRA_IDS
        },
        "gemini_decision_1": "BLOCKED: GEMINI_API_KEY / GOOGLE_API_KEY not set in env or .env",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k != "items"}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for r in results:
        if r["id"] in EXTRA_IDS:
            print(
                "WATCH",
                r["id"],
                r["watch_survived"],
                r["watch_in_candidates"],
                "kept:",
                r["n_kept"],
                "/",
                r["n_candidates"],
                "recall:",
                r["recall_at_selected"],
                "missed:",
                r["missed"],
            )


if __name__ == "__main__":
    asyncio.run(main())
