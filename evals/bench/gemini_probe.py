"""Read-only probe: verify models/gemini-decision-1 is callable via google-genai decisions API (v1beta).

Run:
    uv run --project backend python -m evals.bench.gemini_probe
"""

import os
import time
from pathlib import Path

from evals import REPO_ROOT

# Load repo-root .env names into the environment (values never printed).
for line in (REPO_ROOT / ".env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())

from google import genai  # noqa: E402

MODEL = "models/gemini-decision-1"


def main() -> None:
    client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    questions = {
        "supported": {
            "type": "noul",
            "instructions": (
                "Is the sentence fully supported by the cited source? True only if the source "
                "states everything the sentence says."
            ),
            "criteria": {
                "true_description": "Every claim and figure is stated by the source.",
                "false_description": "Any claim or figure is missing, distorted, or contradicted.",
            },
        },
        "regime": {
            "type": "choice",
            "instructions": "Which regime governs?",
            "criteria": {
                "algerian_1968": "Algerian national, Franco-Algerian agreement 1968.",
                "general": "No bilateral agreement or EU rule applies.",
            },
        },
    }
    inp = (
        "Question: Je suis algérien, étudiant, puis-je passer salarié ?\n"
        "Sentence: L'accord franco-algérien de 1968 régit le séjour des Algériens.\n"
        "Source: Accord franco-algérien du 27 décembre 1968, article 7."
    )
    t0 = time.perf_counter()
    resp = client.decisions.create(
        input=inp, model=MODEL, questions=questions, api_version="v1beta", timeout=30.0
    )
    dt = (time.perf_counter() - t0) * 1000
    print("latency_ms:", round(dt, 1))
    for k, a in (resp.answers or {}).items():
        print(k, "->", a.model_dump() if hasattr(a, "model_dump") else a)
    print("usage:", resp.usage)


if __name__ == "__main__":
    main()
