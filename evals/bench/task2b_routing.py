"""READ-ONLY Task 2b (part 1): regime routing head-to-head on golden_v3.

jev-1.14.0 classifies `subject_regime` (the exact Choice from rag.jev_router._QUESTIONS)
for every golden_v3 item; ground truth is GoldenItem.effective_regime.
gemini-decision-1 is BLOCKED (no GEMINI_API_KEY / GOOGLE_API_KEY in this environment).

Run:
    uv run --project backend python -m evals.bench.task2b_routing
"""

import asyncio
import json
import time

from typesafe_sdk import AsyncTypeSafeClient

from evals import REPO_ROOT
from evals.golden_set import load_golden_set
from rag.jev_router import _QUESTIONS

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task2b_routing.json"
SET_PATH = REPO_ROOT / "evals" / "golden" / "golden_v3.yaml"
JEV_MODEL = "jev-1.14.0"
CONCURRENCY = 5
REGIMES = ["general", "algerian_1968", "tunisian_1988", "moroccan_1987", "eu_eea_swiss"]


async def main() -> None:
    import os

    from app.config import get_settings

    golden = load_golden_set(SET_PATH)
    items = [i for i in golden.items if i.verified]
    settings = get_settings()
    key = os.environ.get("TYPESAFE_API_KEY") or settings.typesafe_api_key
    key = key.get_secret_value() if hasattr(key, "get_secret_value") else key

    questions = {"subject_regime": _QUESTIONS["subject_regime"]}
    rows: list[dict] = []
    async with AsyncTypeSafeClient(api_key=key) as client:
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(item):
            async with sem:
                for attempt in range(3):
                    t0 = time.perf_counter()
                    try:
                        resp = await client.system_one(
                            state={"question": item.question},
                            questions=questions,
                            model=JEV_MODEL,
                            timeout=15.0,
                        )
                        dt = (time.perf_counter() - t0) * 1000
                        c = resp.choices["subject_regime"]
                        return {
                            "id": item.id,
                            "pred": c.choice,
                            "probs": dict(c.probabilities),
                            "confidence": c.confidence,
                            "label": item.effective_regime,
                            "latency_ms": dt,
                        }
                    except Exception as e:
                        if attempt == 2:
                            return {
                                "id": item.id,
                                "error": str(e),
                                "pred": "general",
                                "probs": {},
                                "confidence": 0.0,
                                "label": item.effective_regime,
                                "latency_ms": 0.0,
                            }
                        await asyncio.sleep(1.0)

        rows = await asyncio.gather(*[one(i) for i in items])

    n = len(rows)
    correct = [r for r in rows if r["pred"] == r["label"]]
    acc = len(correct) / n
    confusion: dict[str, dict[str, int]] = {}
    for r in rows:
        confusion.setdefault(r["label"], {}).setdefault(r["pred"], 0)
        confusion[r["label"]][r["pred"]] += 1
    lat = sorted(r["latency_ms"] for r in rows)

    def pct(q: float) -> float:
        k = max(0, min(len(lat) - 1, round(q * (len(lat) - 1))))
        return lat[k]

    # calibration: ECE of argmax confidence vs correctness (10 bins)
    ece = 0.0
    bins: dict[int, list] = {}
    for r in rows:
        b = min(9, int(r["confidence"] * 10))
        bins.setdefault(b, []).append(r)
    for _b, group in bins.items():
        mean_conf = sum(r["confidence"] for r in group) / len(group)
        frac_correct = sum(1 for r in group if r["pred"] == r["label"]) / len(group)
        ece += (len(group) / n) * abs(mean_conf - frac_correct)
    # brier on correctness with confidence
    brier = (
        sum((r["confidence"] - (1.0 if r["pred"] == r["label"] else 0.0)) ** 2 for r in rows) / n
    )

    per_regime = {
        reg: {
            "n": sum(1 for r in rows if r["label"] == reg),
            "accuracy": round(
                sum(1 for r in rows if r["label"] == reg and r["pred"] == reg)
                / max(1, sum(1 for r in rows if r["label"] == reg)),
                3,
            ),
        }
        for reg in REGIMES
    }
    report = {
        "model": JEV_MODEL,
        "set": "golden_v3",
        "n": n,
        "accuracy": round(acc, 3),
        "confusion_matrix": confusion,
        "per_regime": per_regime,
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
                "probs": r["probs"],
            }
            for r in rows
            if r["pred"] != r["label"]
        ],
        "errors": [{"id": r["id"], "error": r["error"]} for r in rows if "error" in r],
        "gemini_decision_1": "BLOCKED: GEMINI_API_KEY / GOOGLE_API_KEY not set in env or .env",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    summary = {k: v for k, v in report.items() if k not in ("misclassified", "errors")}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("MISCLASSIFIED:", json.dumps(report["misclassified"], ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
