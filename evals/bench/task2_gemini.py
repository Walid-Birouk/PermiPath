"""READ-ONLY Task 2 Gemini arms: gemini-decision-1 (google-genai 3.9.0, v1beta decisions API)
on the same three benchmarks as the jev-1.14.0 arms:

  A) faithfulness calibration: evals/golden/faithfulness.yaml c001-c010
     (Noul `supported` + Choice `verdict` in one decisions.create call)
  B) regime routing: all verified golden_v3 items, subject_regime Choice (router criteria)
  C) passage screening: stratified 20-item slice + v3_002/v2_015, top-20 chunks screened with
     the 4-level Score rubric (threshold 1.2), live read-only retrieval.

Run (background):
    uv run --project backend python -m evals.bench.task2_gemini
"""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from evals import REPO_ROOT
from evals.bench.task2a_faithfulness import metrics
from evals.bench.task2b_screening import stratified_slice
from evals.golden_set import load_golden_set
from evals.judge import load_calibration_set
from rag.jev_router import _QUESTIONS, _RERANK_QUESTION
from rag.search import search

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task2_gemini.json"
GEMINI_MODEL = "models/gemini-decision-1"
API_VERSION = "v1beta"
WORKERS = 5
RETRIES = 3

SUPPORTED_QUESTIONS = {
    "supported": {
        "type": "noul",
        "instructions": (
            "You check an answer sentence about French residence permits against the official "
            "source text it cites. Decide whether the source states everything the sentence says. "
            "Judge the sentence only against its cited source, never against general knowledge."
        ),
        "criteria": {
            "true_description": (
                "Supported ONLY if: every claim is stated by the cited source (a faithful "
                "translation or paraphrase counts); every figure (amount, hours, duration, "
                "deadline, percentage, article number) refers to the same thing as in the source; "
                "conditions are kept (a rule the source limits to some cases is not presented as "
                "general, and a general rule is not narrowed); the meaning is not reversed or "
                "strengthened (may not become must, higher not lower)."
            ),
            "false_description": (
                "Unsupported if any claim or figure is missing, attached to another quantity or "
                "condition, if a condition is dropped, if the meaning is reversed/strengthened, "
                "if the sentence adds a claim no cited source states, or if it cites no source."
            ),
        },
    },
    "verdict": {
        "type": "choice",
        "instructions": "Single-word verdict: is the sentence supported by its cited source?",
        "criteria": {
            "supported": "The cited source states the whole sentence.",
            "unsupported": "Any part is missing, distorted, condition-swapped, or contradicted.",
        },
    },
}


def make_client():
    from google import genai

    for line in (REPO_ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip())
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    assert key, "GEMINI_API_KEY / GOOGLE_API_KEY missing"
    return genai.Client(api_key=key)


def call_decisions(client, inp: str, questions: dict) -> dict:
    """One decisions.create call with retries; returns {question_id: answer dict}."""
    last = None
    for attempt in range(RETRIES):
        t0 = time.perf_counter()
        try:
            resp = client.decisions.create(
                input=inp,
                model=GEMINI_MODEL,
                questions=questions,
                api_version=API_VERSION,
                timeout=30.0,
            )
            dt = (time.perf_counter() - t0) * 1000
            return {
                "latency_ms": dt,
                "answers": {k: a.model_dump() for k, a in (resp.answers or {}).items()},
            }
        except Exception as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"gemini decisions call failed after {RETRIES} retries: {last}")


def arm_faithfulness(client) -> dict:
    cal = load_calibration_set(REPO_ROOT / "evals" / "golden" / "faithfulness.yaml")
    rows = []

    def one(item):
        inp = (
            f"Question: {item.question}\n"
            f"Sentence: {item.sentence}\n"
            f"Cited sources:\n" + "\n\n".join(f"[{cid}]\n{cal.sources[cid]}" for cid in item.cites)
        )
        r = call_decisions(client, inp, SUPPORTED_QUESTIONS)
        a = r["answers"]
        return {
            "id": item.id,
            "p_supported": a["supported"]["noul"],
            "choice": a["verdict"]["choice"],
            "choice_confidence": a["verdict"]["confidence"],
            "latency_ms": r["latency_ms"],
            "label_supported": item.supported,
            "swap": not item.supported,
        }

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = list(pool.map(one, cal.items))
    return {"metrics": metrics(rows), "rows": rows}


def arm_routing(client) -> dict:
    golden = load_golden_set(REPO_ROOT / "evals" / "golden" / "golden_v3.yaml")
    items = [i for i in golden.items if i.verified]
    q = _QUESTIONS["subject_regime"]
    questions = {
        "subject_regime": {
            "type": "choice",
            "instructions": str(q.instructions),
            "criteria": {k: str(v) for k, v in q.criteria.items()},
        }
    }

    def one(item):
        r = call_decisions(client, f"Question: {item.question}", questions)
        a = r["answers"]["subject_regime"]
        return {
            "id": item.id,
            "pred": a["choice"],
            "probs": a["probabilities"],
            "confidence": a["confidence"],
            "label": item.effective_regime,
            "latency_ms": r["latency_ms"],
        }

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        rows = list(pool.map(one, items))
    n = len(rows)
    acc = sum(1 for r in rows if r["pred"] == r["label"]) / n
    confusion: dict[str, dict[str, int]] = {}
    for r in rows:
        confusion.setdefault(r["label"], {}).setdefault(r["pred"], 0)
        confusion[r["label"]][r["pred"]] += 1
    lat = sorted(r["latency_ms"] for r in rows)

    def pct(q_: float) -> float:
        k = max(0, min(len(lat) - 1, round(q_ * (len(lat) - 1))))
        return lat[k]

    ece = 0.0
    bins: dict[int, list] = {}
    for r in rows:
        bins.setdefault(min(9, int(r["confidence"] * 10)), []).append(r)
    for group in bins.values():
        ece += (len(group) / n) * abs(
            sum(r["confidence"] for r in group) / len(group)
            - sum(1 for r in group if r["pred"] == r["label"]) / len(group)
        )
    brier = (
        sum((r["confidence"] - (1.0 if r["pred"] == r["label"] else 0.0)) ** 2 for r in rows) / n
    )
    return {
        "n": n,
        "accuracy": round(acc, 3),
        "confusion_matrix": confusion,
        "ece_confidence_10bin": round(ece, 4),
        "brier_confidence": round(brier, 4),
        "p50_ms": round(pct(0.5), 1),
        "p95_ms": round(pct(0.95), 1),
        "misclassified": [
            {
                "id": r["id"],
                "pred": r["pred"],
                "label": r["label"],
                "conf": round(r["confidence"], 3),
            }
            for r in rows
            if r["pred"] != r["label"]
        ],
    }


def arm_screening(client) -> dict:
    from app.config import get_settings
    from evals.bench.task1_turn1 import make_readonly_engine
    from rag.embeddings import MistralEmbedder
    from rag.retrieval import HybridRetriever

    golden = load_golden_set(REPO_ROOT / "evals" / "golden" / "golden_v3.yaml")
    verified = [i for i in golden.items if i.verified]
    slice_items = stratified_slice(verified, 20)
    by_id = {i.id: i for i in verified}
    extra = ("v3_002", "v2_015")
    items = slice_items + [by_id[i] for i in extra if i in by_id and by_id[i] not in slice_items]

    settings = get_settings()
    db_url = settings.database_url
    engine = make_readonly_engine(
        db_url.get_secret_value() if hasattr(db_url, "get_secret_value") else db_url
    )
    embedder = MistralEmbedder(settings.mistral_api_key.get_secret_value())
    retriever = HybridRetriever(engine, embedder)

    rq = _RERANK_QUESTION["relevance"]
    score_q = {
        "relevance": {
            "type": "score",
            "instructions": str(rq.instructions),
            "criteria": [str(c) for c in rq.criteria],
        }
    }
    THRESHOLD, TOP_K = 1.2, 20
    WATCH = ("fact_sheet:F2733", "arrete-2021-04-01-autorisation-travail:article-3")

    def screen_item(item) -> dict:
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

        def score_chunk(chunk) -> dict:
            inp = f"Question: {item.question}\nChunk: {chunk.title}\n{chunk.text[:2000]}"
            r = call_decisions(client, inp, score_q)
            return {
                "id": chunk.id,
                "source_ref": chunk.source_ref,
                "score": r["answers"]["relevance"]["score"],
                "latency_ms": r["latency_ms"],
            }

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            scored = list(pool.map(score_chunk, candidates))
        kept = [s for s in scored if s["score"] >= THRESHOLD]
        kept_refs = {s["source_ref"] for s in kept}
        hits = [m for m in must_refs if any(m == r or m in r for r in kept_refs)]
        lats = sorted(s["latency_ms"] for s in scored)

        def pct(q_: float) -> float:
            if not lats:
                return 0.0
            k = max(0, min(len(lats) - 1, round(q_ * (len(lats) - 1))))
            return lats[k]

        return {
            "id": item.id,
            "regime": item.effective_regime,
            "category": item.category,
            "n_candidates": len(candidates),
            "n_kept": len(kept),
            "reduction_pct": (
                round(100 * (1 - len(kept) / len(candidates)), 1) if candidates else None
            ),
            "must_cite": must_refs,
            "recall_at_selected": round(len(hits) / len(must_refs), 3) if must_refs else None,
            "missed": [m for m in must_refs if m not in hits],
            "watch_survived": {w: any(w in r for r in kept_refs) for w in WATCH},
            "watch_in_candidates": {w: any(w in c.source_ref for c in candidates) for w in WATCH},
            "p50_ms": round(pct(0.5), 1),
            "p95_ms": round(pct(0.95), 1),
            "kept_ids": [s["id"] for s in kept],
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(screen_item, items))
    recalls = [r["recall_at_selected"] for r in results if r["recall_at_selected"] is not None]
    return {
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
        "watch_summary": {
            r["id"]: {"survived": r["watch_survived"], "in_candidates": r["watch_in_candidates"]}
            for r in results
            if r["id"] in ("v3_002", "v2_015")
        },
        "items": results,
    }


def main() -> None:
    client = make_client()
    report = {
        "model": GEMINI_MODEL,
        "sdk": "google-genai 3.9.0, decisions.create, api_version=v1beta",
        "faithfulness": arm_faithfulness(client),
        "routing": arm_routing(client),
        "screening": arm_screening(client),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {
                "faithfulness_metrics": report["faithfulness"]["metrics"],
                "routing": {k: v for k, v in report["routing"].items() if k != "misclassified"},
                "routing_misclassified": report["routing"]["misclassified"],
                "screening": {k: v for k, v in report["screening"].items() if k != "items"},
            },
            ensure_ascii=False,
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
