"""Read-only probe: verify the TypeSafe model id `jev-1.14.0` is callable.

Benchmark scaffolding (not production code). Run:
    uv run --project backend python -m evals.bench.jev_probe
"""

import asyncio
import time

from typesafe_sdk import AsyncTypeSafeClient, Choice, Noul

MODEL = "jev-1.14.0"


async def main() -> None:
    import os

    from app.config import get_settings

    key = os.environ.get("TYPESAFE_API_KEY") or get_settings().typesafe_api_key
    assert key is not None, "TYPESAFE_API_KEY missing"
    questions = {
        "supported": Noul(
            instructions=(
                "Is the sentence fully supported by the cited source text? "
                "Answer true only if the source states everything the sentence says."
            ),
            criteria={
                "true": "Every claim and every figure in the sentence is stated by the source.",
                "false": "Any claim or figure is missing, distorted, or contradicted.",
            },
        ),
        "regime": Choice(
            instructions="Which regime governs?",
            criteria={
                "algerian_1968": "Algerian national, Franco-Algerian agreement 1968.",
                "general": "No bilateral agreement or EU rule applies.",
            },
        ),
    }
    state = {
        "question": "Je suis algérien, étudiant, puis-je passer salarié ?",
        "sentence": "L'accord franco-algérien de 1968 régit le séjour des Algériens.",
        "source": "Accord franco-algérien du 27 décembre 1968, article 7.",
    }
    api_key = key.get_secret_value() if hasattr(key, "get_secret_value") else key
    async with AsyncTypeSafeClient(api_key=api_key) as client:
        t0 = time.perf_counter()
        resp = await client.system_one(state=state, questions=questions, model=MODEL, timeout=10.0)
        dt = (time.perf_counter() - t0) * 1000
    print("model returned:", resp.model)
    print("latency_ms:", round(dt, 1))
    print("noul supported:", resp.nouls["supported"].noul)
    regime = resp.choices["regime"]
    print("choice regime:", regime.choice, regime.probabilities, "conf:", regime.confidence)
    print("usage:", resp.usage)


if __name__ == "__main__":
    asyncio.run(main())
