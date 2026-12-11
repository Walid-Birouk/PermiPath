"""READ-ONLY live smoke check: REGIME_PACK_ENABLED=true + TWO_TIER_ENTAILMENT_ENABLED=true
on the 4-turn Algerian conversation, in-process via make_agent (no /ask -> no query_logs),
with the read-only DB guard and no-op tool-cache writes.

Run (background):
    uv run --project backend python -m evals.bench.task3_smoke
"""

import json
import os
import time
from datetime import date

os.environ["REGIME_PACK_ENABLED"] = "true"
os.environ["TWO_TIER_ENTAILMENT_ENABLED"] = "true"

from evals import REPO_ROOT
from evals.bench.task1_turn1 import make_readonly_engine

OUT = REPO_ROOT / "evals" / "bench" / "out" / "task3_smoke.json"

TURNS = [
    (
        "Je suis algérien, je viens d'obtenir mon Master 2 en France et doctolib me propose un "
        "CDI à 42 000 € brut par an. Est-ce que je peux demander un titre Talent - salarié "
        "qualifié ou une carte RECE ? Sinon, quelle est la procédure et est-ce que "
        "l'opposabilité de l'emploi s'applique ?",
        {"nationality": "algerian", "lang": "fr"},
    ),
    ("L'opposabilité de la situation de l'emploi s'applique-t-elle dans mon cas ?", {"lang": "fr"}),
    ("Quels documents dois-je fournir pour la demande ?", {"lang": "fr"}),
    ("Combien coûte le certificat de résidence salarié en changement de statut ?", {"lang": "fr"}),
]

WATCH_REFS = (
    "fact_sheet:F2215",
    "law:LEGIARTI000018495606",  # R. 5221-20 (ingested cid)
    "law:arrete-2021-04-01-autorisation-travail:article-3",
    "fact_sheet:F2733",
    "treaty:accord-franco-algerien-1968:article-7",
)


def main() -> None:
    from app.ask import make_agent
    from app.config import get_settings
    from app.tracing import OFF
    from rag.local_office import PostgresOfficeCache
    from tools.runtime import PostgresToolCache

    PostgresToolCache.put = lambda self, *a, **k: None  # type: ignore[assignment]
    PostgresOfficeCache.put = lambda self, *a, **k: None  # type: ignore[assignment]

    settings = get_settings()
    settings.cache_clear() if hasattr(settings, "cache_clear") else None
    from app.config import get_settings as gs

    gs.cache_clear()
    s = gs()
    assert s.regime_pack_enabled and s.two_tier_entailment_enabled, "flags not picked up"
    db_url = s.database_url
    engine = make_readonly_engine(
        db_url.get_secret_value() if hasattr(db_url, "get_secret_value") else db_url
    )
    agent = make_agent("verified", OFF, tags=("bench-smoke",), engine=engine)

    history: list[tuple[str, str]] = []
    dossier = None
    results = []
    for i, (question, extra) in enumerate(TURNS, start=1):
        request = {"question": question, "on": date.today(), "history": history, **extra}
        if dossier is not None:
            request["dossier"] = dossier
        t0 = time.perf_counter()
        state = agent(request)
        lat = round((time.perf_counter() - t0) * 1000, 1)
        chunk_ids = [c.id for c in state["search"].chunks]
        pack_ids = state.get("regime_pack_chunk_ids", [])
        d = state.get("dossier")
        results.append(
            {
                "turn": i,
                "latency_ms": lat,
                "kind": state["response"]["kind"],
                "abstain_reason": state["response"].get("abstain_reason"),
                "governing": state["response"].get("governing"),
                "regime_id": state.get("regime_id"),
                "n_search_chunks": len(chunk_ids),
                "pack_chunk_ids": pack_ids,
                "watch_refs_in_search": {w: any(w in cid for cid in chunk_ids) for w in WATCH_REFS},
                "watch_refs_in_pack": {w: any(w in pid for pid in pack_ids) for w in WATCH_REFS},
                "dup_chunk_ids": len(chunk_ids) != len(set(chunk_ids)),
                "dropped": [
                    {"reason": x.reason, "detail": x.detail[:100]}
                    for x in (state.get("checked").dropped if state.get("checked") else [])
                ],
                "n_kept": len(state["checked"].kept) if state.get("checked") else 0,
                "dossier": d.to_mapping() if d is not None else None,
                "tools_invoked": state.get("tools_invoked", []),
            }
        )
        answer_text = " ".join(s["text"] for s in state["response"]["sentences"])[:500]
        history.append((question, answer_text))
        dossier = d.to_mapping() if d is not None else None

    report = {
        "flags": {"REGIME_PACK_ENABLED": True, "TWO_TIER_ENTAILMENT_ENABLED": True},
        "fast_provider": s.entailment_fast_provider,
        "turns": results,
        "db_writes_blocked": getattr(engine, "_bench_blocked", []),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1)[:6000])


if __name__ == "__main__":
    main()
