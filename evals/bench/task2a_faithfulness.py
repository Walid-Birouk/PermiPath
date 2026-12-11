"""READ-ONLY Task 2a: faithfulness calibration — current judge (mistral-large-4-0) vs
jev-1.14.0 single-call decision primitive on evals/golden/faithfulness.yaml (c001-c010).

gemini-decision-1 is NOT run: no GEMINI_API_KEY / GOOGLE_API_KEY exists in this environment
(reported as the exact missing requirement; no numbers are faked).

Run (background; judge calls are slow):
    uv run --project backend python -m evals.bench.task2a_faithfulness
"""

import asyncio
import json
import time

from typesafe_sdk import AsyncTypeSafeClient, Choice, Noul

from evals import REPO_ROOT
from evals.judge import load_calibration_set
from rag.citations import AnswerSentence
from rag.faithfulness import MistralJudge, citable_texts  # noqa: F401  (citable_texts unused, kept for parity)

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task2a.json"
SET_PATH = REPO_ROOT / "evals" / "golden" / "faithfulness.yaml"
JEV_MODEL = "jev-1.14.0"
CONCURRENCY = 4

# Mirrors the semantics of rag/prompts/faithfulness.v1.md in a single-call primitive.
QUESTIONS = {
    "supported": Noul(
        instructions=(
            "You check an answer sentence about French residence permits against the official "
            "source text it cites. Decide whether the source states everything the sentence says. "
            "Judge the sentence only against its cited source, never against general knowledge."
        ),
        criteria={
            "true": (
                "Supported ONLY if: every claim is stated by the cited source (a faithful "
                "translation or paraphrase counts); every figure (amount, hours, duration, "
                "deadline, percentage, article number) refers to the same thing as in the source; "
                "conditions are kept (a rule the source limits to some cases is not presented as "
                "general, and a general rule is not narrowed); the meaning is not reversed or "
                "strengthened (may not become must, higher not lower)."
            ),
            "false": (
                "Unsupported if any claim or figure is missing, attached to another quantity or "
                "condition, if a condition is dropped, if the meaning is reversed/strengthened, "
                "if the sentence adds a claim no cited source states, or if it cites no source."
            ),
        },
    ),
    "verdict": Choice(
        instructions="Single-word verdict: is the sentence supported by its cited source?",
        criteria={
            "supported": "The cited source states the whole sentence.",
            "unsupported": "Any part is missing, distorted, condition-swapped, or contradicted.",
        },
    ),
}


def metrics(rows: list[dict]) -> dict:
    """rows: {id, p_supported, label_supported, latency_ms, swap} -> metric dict."""
    n = len(rows)
    lat = sorted(r["latency_ms"] for r in rows)

    def pct(q: float) -> float:
        if not lat:
            return 0.0
        k = max(0, min(len(lat) - 1, round(q * (len(lat) - 1))))
        return lat[k]

    out = {"n": n, "p50_ms": round(pct(0.5), 1), "p95_ms": round(pct(0.95), 1)}
    for thr in (0.5,):
        preds = [r["p_supported"] >= thr for r in rows]
        labels = [r["label_supported"] for r in rows]
        # predicted unsupported & truly unsupported? careful below
        tp = sum(1 for p, lab in zip(preds, labels, strict=False) if p and not lab)
        # define positive class = "unsupported" (the guard's catch target)
        pos_pred = [not p for p in preds]
        pos_true = [not lab for lab in labels]
        tp = sum(1 for p, t in zip(pos_pred, pos_true, strict=False) if p and t)
        fp = sum(1 for p, t in zip(pos_pred, pos_true, strict=False) if p and not t)
        fn = sum(1 for p, t in zip(pos_pred, pos_true, strict=False) if not p and t)
        tn = sum(1 for p, t in zip(pos_pred, pos_true, strict=False) if not p and not t)
        acc = (tp + tn) / n if n else 0.0
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        out.update(
            threshold=thr,
            accuracy=round(acc, 3),
            precision_unsupported=round(prec, 3),
            recall_unsupported=round(rec, 3),
            f1_unsupported=round(f1, 3),
            confusion={"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        )
    # swap / figure-distortion catch rate (all unsupported items are distortions in this set)
    swaps = [r for r in rows if r["swap"]]
    if swaps:
        caught = sum(1 for r in swaps if r["p_supported"] < 0.5)
        out["swap_catch_rate"] = round(caught / len(swaps), 3)
        out["swap_n"] = len(swaps)
    # calibration: Brier + ECE (10 bins) on P(supported) vs label
    brier = sum((r["p_supported"] - (1.0 if r["label_supported"] else 0.0)) ** 2 for r in rows) / n
    out["brier"] = round(brier, 4)
    bins: dict[int, list] = {}
    for r in rows:
        b = min(9, int(r["p_supported"] * 10))
        bins.setdefault(b, []).append(r)
    ece = 0.0
    for _b, items in bins.items():
        mean_p = sum(r["p_supported"] for r in items) / len(items)
        frac_pos = sum(1 for r in items if r["label_supported"]) / len(items)
        ece += (len(items) / n) * abs(mean_p - frac_pos)
    out["ece_10bin"] = round(ece, 4)
    # optimal threshold by accuracy (and F1) over grid
    best = None
    for t10 in range(0, 101):
        t = t10 / 100.0
        correct = sum(1 for r in rows if (r["p_supported"] >= t) == r["label_supported"])
        if best is None or correct > best[1]:
            best = (t, correct)
    out["optimal_threshold_acc"] = {"threshold": best[0], "accuracy": round(best[1] / n, 3)}
    out["misclassified"] = [
        {
            "id": r["id"],
            "p_supported": round(r["p_supported"], 3),
            "label": "supported" if r["label_supported"] else "unsupported",
        }
        for r in rows
        if (r["p_supported"] >= 0.5) != r["label_supported"]
    ]
    return out


async def run_jev_item(client: AsyncTypeSafeClient, item, sources: dict[str, str]) -> dict:
    state = {
        "question": item.question,
        "sentence": item.sentence,
        "cited_sources": "\n\n".join(f"[{cid}]\n{sources[cid]}" for cid in item.cites),
    }
    t0 = time.perf_counter()
    resp = await client.system_one(state=state, questions=QUESTIONS, model=JEV_MODEL, timeout=15.0)
    dt = (time.perf_counter() - t0) * 1000
    return {
        "id": item.id,
        "p_supported": resp.nouls["supported"].noul,
        "choice": resp.choices["verdict"].choice,
        "choice_confidence": resp.choices["verdict"].confidence,
        "model": resp.model,
        "latency_ms": dt,
        "label_supported": item.supported,
        "swap": not item.supported,
    }


async def main() -> None:
    import os

    from app.config import get_settings

    cal = load_calibration_set(SET_PATH)
    settings = get_settings()
    key = os.environ.get("TYPESAFE_API_KEY") or settings.typesafe_api_key
    key = key.get_secret_value() if hasattr(key, "get_secret_value") else key

    rows_jev: list[dict] = []
    async with AsyncTypeSafeClient(api_key=key) as client:
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(item):
            async with sem:
                for attempt in range(3):
                    try:
                        return await run_jev_item(client, item, cal.sources)
                    except Exception as e:
                        if attempt == 2:
                            return {
                                "id": item.id,
                                "error": str(e),
                                "p_supported": 0.5,
                                "latency_ms": 0.0,
                                "label_supported": item.supported,
                                "swap": not item.supported,
                            }
                        await asyncio.sleep(1.0)

        rows_jev = await asyncio.gather(*[one(i) for i in cal.items])

    # (a) current production judge: MistralJudge, one call per item (batched, low concurrency)
    judge = MistralJudge(settings.mistral_api_key.get_secret_value())
    rows_judge: list[dict] = []
    sem = asyncio.Semaphore(3)

    def judge_one(item) -> dict:
        sentence = AnswerSentence(item.sentence, item.cites)
        sources = {cid: cal.sources[cid] for cid in item.cites}
        t0 = time.perf_counter()
        judged = judge.judge(item.question, [sentence], sources)
        dt = (time.perf_counter() - t0) * 1000
        v = judged.verdicts[0]
        p = 1.0 if v.verdict == "supported" else (0.0 if v.verdict == "unsupported" else 0.5)
        return {
            "id": item.id,
            "p_supported": p,
            "verdict": v.verdict,
            "reason": v.reason,
            "latency_ms": dt,
            "label_supported": item.supported,
            "swap": not item.supported,
        }

    loop = asyncio.get_running_loop()
    for item in cal.items:
        async with sem:
            rows_judge.append(await loop.run_in_executor(None, judge_one, item))

    report = {
        "set": str(SET_PATH.relative_to(REPO_ROOT)),
        "jev_model": JEV_MODEL,
        "judge_model": "mistral-large-4-0 (MistralJudge, faithfulness.v1)",
        "jev": {"metrics": metrics(rows_jev), "rows": rows_jev},
        "judge": {"metrics": metrics(rows_judge), "rows": rows_judge},
        "gemini_decision_1": (
            "BLOCKED: GEMINI_API_KEY / GOOGLE_API_KEY not set in env or .env; "
            "google-genai 3.9.0 installed, decisions API needs v1beta + API key"
        ),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: report[k]["metrics"] for k in ("jev", "judge")}
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
