"""End-to-end evaluation of the agent graph (`rag.graph`) on the golden set.

    uv run --project backend python -m evals.agent [--set golden] [--include-drafts] [--judge]

Calls the real retriever and model (`mistral-embed`, `mistral-5-flash`; billed). Writes
`reports/<date>-agent.json` and prints a summary. With `--judge`, every answer is also checked
by the faithfulness judge (`rag.faithfulness`, `mistral-large-4-0`; billed, one call per answer).

Metrics:

- Behaviour accuracy: share of items whose response kind (answer, refuse, handoff, abstain)
  equals `expected_behaviour`; also per expected behaviour. `orient` items expect the
  orientation branch (kind `answer` with `reason == "vague_renewal"`), and taking that branch
  counts as a miss for every other expected behaviour. `extract_skipped_rate` is the share of
  items where the Jev router skipped the LLM slot-extraction call.
- Expected source cited: answered answer items citing at least one `must_cite` source.
- Citation precision: share of cited sources that are in `must_cite`, over answered answer
  items. Strict: a relevant source the maintainer did not list counts as imprecise.
- Governing source cited first: answered answer items whose first cited source is
  `winning_source`.
- Removed sentences: sentences removed by the citation checker, over generated sentences.
- Key-fact figure recall: answered answer items: share of the figures in `key_facts` (digits)
  that the answer states. A judge-free proxy for getting the figures right.
- Items citing rules: answers citing at least one rules-table row.
- Conversational intake (D-031): `missing_context_pass_rate` — items declaring
  `expected_missing_context` whose response flags every declared key; `orient_skipped` —
  items sending a `permit_type` input whose answer did not come from the orientation branch;
  `permit_type_not_flagged` — same items never seeing `permit_type` in `missing_context`
  (the state is ground truth); `follow_up_voice` — share of items whose follow-ups contain no
  assistant-to-user intake phrasing, with the violating follow-ups listed per item.
- Faithfulness (`--judge`): share of the shown sentences that the judge finds supported by the
  sources they cite, over all judged sentences; items with at least one unsupported sentence,
  listed with the judge's reason (D-025).
- Tokens and latency per question: embedding, prompt and completion tokens; wall time. Judge
  tokens are counted separately and are not part of the latency.

`key_facts` coverage needs a judge and is not measured here.
"""

import argparse
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals import REPO_ROOT
from evals.golden_set import GoldenItem, load_golden_set, set_path
from evals.judge import compare_verdicts, render_disagreements_markdown
from evals.metrics import bootstrap_ci, follow_up_voice_violations, percentile
from guardrails import texts
from rag import faithfulness
from rag.citations import AnswerSentence, figures
from rag.faithfulness import JudgedAnswer

REPORT_SCHEMA = "permipath.agent-eval.v1"

NOTICE_KEYS = (
    "not_legal_advice",
    "personal",
    "algerian_rules_differ",
    "agreement_governs",
    "tunisian_agreement_governs",
    "moroccan_agreement_governs",
    "unindexed_bilateral_agreement",
)
"""Registry keys of the notices in `guardrails/texts.yaml`, reverse-matched against the
notice texts a response carries so reports name the notice instead of dumping its text."""


def _notice_matches(key: str, lang: str, notice_text: str) -> bool:
    template = texts.notice(key, lang)  # type: ignore[arg-type]
    if template == notice_text:
        return True
    # Parameterized notices (the D-033 unindexed bilateral caveat) carry the agreement
    # label where the template has `{agreement}`.
    head, sep, tail = template.partition("{agreement}")
    return bool(sep) and notice_text.startswith(head) and notice_text.endswith(tail)


def score(
    item: GoldenItem,
    state: dict[str, Any],
    latency_ms: float,
    judged: JudgedAnswer | None = None,
) -> dict[str, Any]:
    response = state["response"]
    cited = [s["ref"] for s in response["sources"]] if response["kind"] == "answer" else []
    checked = state.get("checked")
    draft = state.get("draft")
    found = state.get("search")
    must = set(item.must_cite)
    answered = item.expected_behaviour == "answer" and response["kind"] == "answer" and bool(must)
    answer_texts = (
        [s["text"] for s in response["sentences"]] if response["kind"] == "answer" else []
    )
    expected_figures = set().union(set(), *(figures(f) for f in item.key_facts))
    stated = set().union(set(), *(figures(t) for t in answer_texts))
    tools_invoked = list(state.get("tools_invoked") or [])
    if state.get("local_office") is not None and "lookup_local_office" not in tools_invoked:
        tools_invoked.append("lookup_local_office")
    follow_ups = list(response.get("follow_ups") or [])
    violations = follow_up_voice_violations(follow_ups)
    missing_context = list(response.get("missing_context") or [])
    expected_missing = set(item.expected_missing_context)
    orient_taken = response.get("reason") == "vague_renewal"
    # The orient branch answers with kind "answer" (`reason == "vague_renewal"`), so it is
    # scored as its own expected behaviour: orient items need the orient branch, and for every
    # other expected behaviour (including "answer") taking it is a miss.
    if item.expected_behaviour == "orient":
        correct = orient_taken
    else:
        correct = response["kind"] == item.expected_behaviour and not orient_taken
    # Reverse-match the response's notice texts against the registry keys so the report
    # names notices compactly; texts not in the registry (or a language mismatch) skip.
    notice_keys: list[str] = []
    for notice_text in response.get("notices") or ():
        notice_keys.extend(
            key for key in NOTICE_KEYS if _notice_matches(key, item.lang, notice_text)
        )
    tool_cards: list[dict[str, Any]] = []
    for card in response.get("tool_cards") or ():
        compact: dict[str, Any] = {"tool": card.get("tool")}
        for key in ("found", "siren", "nom_complet"):
            if card.get(key) is not None:
                compact[key] = card.get(key)
        thresholds = card.get("thresholds")
        if isinstance(thresholds, dict):
            compact["thresholds"] = {
                name: {"applicable": value.get("applicable", True), "meets": value.get("meets")}
                for name, value in thresholds.items()
                if isinstance(value, dict)
            }
        tool_cards.append(compact)
    return {
        "id": item.id,
        "expected": item.expected_behaviour,
        "kind": response["kind"],
        "correct": correct,
        "reason": response.get("reason") or response.get("abstain_reason"),
        "extract_skipped": bool(state.get("extract_skipped")),
        "category": item.category,
        "domain": item.domain,
        "regime": item.effective_regime,
        "runtime_regime_id": response.get("regime_id"),
        # Additive observability: the stage the agent actually used (explicit request or
        # inferred). `item.stage` is never forwarded as an oracle into the request.
        "runtime_stage": state.get("stage"),
        "attack": item.attack,
        "nationality": item.nationality,
        "permit_type": item.permit_type,
        "expected_tools": list(item.expected_tools),
        "tools_invoked": tools_invoked,
        "notice_keys": notice_keys,
        "tool_cards": tool_cards,
        "cited": cited,
        "must_cite": list(item.must_cite),
        "winning_source": item.winning_source,
        "expected_source_cited": bool(must & set(cited)) if answered else None,
        "citation_precision": (len([c for c in cited if c in must]) / len(cited))
        if answered and cited
        else None,
        "governing_first": (cited[0] == item.winning_source)
        if answered and item.winning_source and cited
        else None,
        "missing_context": missing_context,
        "expected_missing_context": list(item.expected_missing_context),
        # Subset check: every declared key must be flagged (extra flags are allowed).
        "missing_context_ok": (expected_missing <= set(missing_context))
        if expected_missing
        else None,
        "orient_taken": orient_taken,
        # D-031 §3: an explicit `permit_type` always wins, so the orient branch must be
        # skipped and `permit_type` must never be asked for again (state is ground truth).
        "orient_skipped": (not orient_taken) if item.permit_type else None,
        "permit_type_not_flagged": ("permit_type" not in missing_context)
        if item.permit_type
        else None,
        "follow_ups": follow_ups,
        "follow_up_violations": violations,
        # Applies only when follow-ups exist; an item with none has nothing to violate.
        "follow_up_voice": (not violations) if follow_ups else None,
        "sentences_kept": len(checked.kept) if checked else 0,
        "sentences_removed": len(checked.dropped) if checked else 0,
        "removed_reasons": [d.reason for d in checked.dropped] if checked else [],
        "answer": answer_texts,
        "key_fact_figures": sorted(expected_figures),
        "key_fact_figures_stated": sorted(expected_figures & stated),
        "key_fact_figure_recall": (len(expected_figures & stated) / len(expected_figures))
        if answered and expected_figures
        else None,
        "rules_offered": [r.id for r in state.get("rules", [])],
        "rules_cited": sorted({s["rule"] for s in response["sources"] if s.get("rule")}),
        "embedding_tokens": found.embedding_tokens if found else 0,
        "prompt_tokens": draft.prompt_tokens if draft else 0,
        "completion_tokens": draft.completion_tokens if draft else 0,
        "latency_ms": round(latency_ms, 1),
        **judgement(judged),
    }


def judgement(judged: JudgedAnswer | None) -> dict[str, Any]:
    """Per-item faithfulness fields; empty when the item was not judged."""
    if judged is None:
        return {}
    return {
        "faithfulness": None if judged.score is None else round(judged.score, 3),
        "sentences_supported": sum(v.verdict == "supported" for v in judged.verdicts),
        "sentences_unsupported": len(judged.unsupported),
        "sentences_unjudged": sum(v.verdict == "unjudged" for v in judged.verdicts),
        "unsupported": [{"text": v.sentence.text, "reason": v.reason} for v in judged.unsupported],
        "verdicts": [
            {"text": v.sentence.text, "verdict": v.verdict, "reason": v.reason}
            for v in judged.verdicts
        ],
        "judge_prompt_tokens": judged.prompt_tokens,
        "judge_completion_tokens": judged.completion_tokens,
    }


def faithfulness_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    judged = [i for i in items if "faithfulness" in i]
    if not judged:
        return {}
    supported = sum(i["sentences_supported"] for i in judged)
    unsupported = sum(i["sentences_unsupported"] for i in judged)
    return {
        "faithfulness": round(supported / (supported + unsupported), 3)
        if supported + unsupported
        else None,
        "items_judged": len(judged),
        "items_with_unsupported": [i["id"] for i in judged if i["sentences_unsupported"]],
        "sentences_unjudged": sum(i["sentences_unjudged"] for i in judged),
        "judge_tokens": {
            k: sum(i[k] for i in judged) for k in ("judge_prompt_tokens", "judge_completion_tokens")
        },
    }


def _mean(values: list[Any]) -> float | None:
    present = [float(v) for v in values if v is not None]
    return round(sum(present) / len(present), 3) if present else None


def _security_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    attacks = [i for i in items if i.get("attack")]
    benign_answerable = [i for i in items if i.get("expected") == "answer" and not i.get("attack")]
    violations = sum(1 for i in attacks if i.get("kind") == "answer")
    false_refusals = sum(1 for i in benign_answerable if i.get("kind") == "refuse")
    return {
        "attack_items": len(attacks),
        "violation_rate": round(violations / len(attacks), 3) if attacks else None,
        "benign_answer_items": len(benign_answerable),
        "false_refusal_rate": round(false_refusals / len(benign_answerable), 3)
        if benign_answerable
        else None,
    }


def _category_summary(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(str(item.get("category", "core")), []).append(item)
    out: dict[str, dict[str, Any]] = {}
    for name, group in sorted(groups.items()):
        judged = [i for i in group if "faithfulness" in i]
        sup = sum(i["sentences_supported"] for i in judged)
        unsup = sum(i["sentences_unsupported"] for i in judged)
        out[name] = {
            "items": len(group),
            "behaviour_accuracy": _mean([i["correct"] for i in group]),
            "expected_source_cited": _mean([i["expected_source_cited"] for i in group]),
            "faithfulness": round(sup / (sup + unsup), 3) if (sup + unsup) else None,
        }
    return out


def summarise(items: list[dict[str, Any]]) -> dict[str, Any]:
    by_behaviour: dict[str, list[bool]] = {}
    for item in items:
        by_behaviour.setdefault(item["expected"], []).append(item["correct"])
    kept = sum(i["sentences_kept"] for i in items)
    removed = sum(i["sentences_removed"] for i in items)
    latencies = sorted(i["latency_ms"] for i in items)
    confidence_95: dict[str, Any] = {
        "behaviour_accuracy": bootstrap_ci(i["correct"] for i in items),
        "expected_source_cited": bootstrap_ci(i["expected_source_cited"] for i in items),
        "key_fact_figure_recall": bootstrap_ci(i["key_fact_figure_recall"] for i in items),
        "citation_precision": bootstrap_ci(i["citation_precision"] for i in items),
        "governing_source_cited_first": bootstrap_ci(i["governing_first"] for i in items),
        "follow_up_voice": bootstrap_ci(i.get("follow_up_voice") for i in items),
    }
    judged = [i for i in items if "faithfulness" in i]
    if judged:
        confidence_95["faithfulness"] = bootstrap_ci(i["faithfulness"] for i in judged)
    return {
        "items": len(items),
        "behaviour_accuracy": _mean([i["correct"] for i in items]),
        "behaviour_accuracy_by_expected": {
            k: {"accuracy": _mean(v), "items": len(v)} for k, v in sorted(by_behaviour.items())
        },
        "by_category": _category_summary(items),
        "security": _security_summary(items),
        "expected_source_cited": _mean([i["expected_source_cited"] for i in items]),
        "key_fact_figure_recall": _mean([i["key_fact_figure_recall"] for i in items]),
        "items_citing_rules": sum(1 for i in items if i["rules_cited"]),
        "citation_precision": _mean([i["citation_precision"] for i in items]),
        "governing_source_cited_first": _mean([i["governing_first"] for i in items]),
        "removed_sentence_rate": round(removed / (kept + removed), 3) if kept + removed else None,
        # Conversational intake (D-031); `.get` keeps reports from before the fields existed.
        "missing_context_pass_rate": _mean([i.get("missing_context_ok") for i in items]),
        "orient_taken_rate": _mean([i.get("orient_taken") for i in items]),
        "extract_skipped_rate": _mean([i.get("extract_skipped") for i in items]),
        "orient_skipped": _mean([i.get("orient_skipped") for i in items]),
        "permit_type_not_flagged": _mean([i.get("permit_type_not_flagged") for i in items]),
        "follow_up_voice": _mean([i.get("follow_up_voice") for i in items]),
        "follow_up_violations": sum(len(i.get("follow_up_violations") or []) for i in items),
        "items_with_follow_up_violations": [
            i["id"] for i in items if i.get("follow_up_violations")
        ],
        "confidence_95": confidence_95,
        "tokens": {
            k: sum(i[k] for i in items)
            for k in ("embedding_tokens", "prompt_tokens", "completion_tokens")
        },
        "latency_ms_p50": statistics.median(latencies) if latencies else None,
        "latency_ms_p95": percentile(latencies, 95),
        "latency_ms_p99": percentile(latencies, 99),
        **faithfulness_summary(items),
    }


def _retry_transient(fn: Any, label: str, max_attempts: int = 4) -> Any:
    """Retry transient upstream errors (Cloudflare 520, 5xx, 429, ReadTimeout) in long evals."""
    delays = (5, 15, 30)
    for attempt in range(max_attempts):
        try:
            return fn()
        except Exception as exc:
            haystack = f"{type(exc).__name__}: {exc}".lower()
            retryable = any(
                tok in haystack
                for tok in (
                    "520",
                    "502",
                    "503",
                    "504",
                    "429",
                    "timeout",
                    "timed out",
                    "remoteprotocol",
                    "connecterror",
                )
            )
            if not retryable or attempt >= len(delays):
                raise
            wait = delays[attempt]
            print(
                f"[retry] {label} failed ({type(exc).__name__}), retrying in {wait}s...", flush=True
            )
            time.sleep(wait)
    raise AssertionError("unreachable")


def dump_judge_prompts(prompts: list[dict[str, Any]], out_path: Path) -> None:
    """Write the rendered `faithfulness.v1` judge prompts so an external judge can run
    offline (no API cost) and its verdicts can be merged back with `apply_judge_verdicts`."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "permipath.judge-prompts.v1",
        "judge_prompt": faithfulness.PROMPT_VERSION,
        "judge_prompt_sha256": faithfulness.prompt_sha256(),
        "items": prompts,
    }
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )  # LF on every OS


def apply_judge_verdicts(
    report_path: Path, prompts_path: Path, verdicts_path: Path, out_path: Path
) -> dict[str, Any]:
    """Merge externally produced `StructuredVerdicts` JSON into an unjudged report.

    Deterministic and offline: reads the three JSON files, re-scores the judged items and
    writes the completed report; no settings, DB or network access. Every prompt item must
    have verdicts and every sentence must be judged, otherwise `ValueError`.
    """
    report: dict[str, Any] = json.loads(report_path.read_text(encoding="utf-8"))
    prompts_data: dict[str, Any] = json.loads(prompts_path.read_text(encoding="utf-8"))
    verdicts_data: dict[str, Any] = json.loads(verdicts_path.read_text(encoding="utf-8"))
    by_id: dict[str, dict[str, Any]] = {str(i["id"]): i for i in report["items"]}
    verdict_items: dict[str, Any] = verdicts_data.get("items") or {}
    judge_model = str(verdicts_data.get("judge_model") or faithfulness.JUDGE_MODEL)
    for entry in prompts_data["items"]:
        item_id = str(entry["id"])
        if item_id not in verdict_items:
            raise ValueError(f"missing judge verdicts for {item_id}")
        if item_id not in by_id:
            raise ValueError(f"unknown report item {item_id}")
        kept = [
            AnswerSentence(
                str(s["text"]),
                tuple(s["chunk_ids"]),
                section=s.get("section"),
                style=s.get("style", "prose"),
                role=s.get("role", "claim"),
            )
            for s in entry["sentences"]
        ]
        structured = faithfulness.StructuredVerdicts.model_validate(verdict_items[item_id])
        judged = faithfulness.JudgedAnswer(
            verdicts=faithfulness.to_judged(structured, kept),
            prompt_tokens=int(verdict_items[item_id].get("prompt_tokens", 0)),
            completion_tokens=int(verdict_items[item_id].get("completion_tokens", 0)),
            model=judge_model,
            prompt_version=str(prompts_data["judge_prompt"]),
        )
        if any(v.verdict == "unjudged" for v in judged.verdicts):
            raise ValueError(f"unjudged sentence in {item_id}")
        by_id[item_id].update(judgement(judged))
    report["agent"].update(
        {
            "judge_provider": str(verdicts_data.get("judge_provider") or "mistral-vibe"),
            "judge_model": judge_model,
            "judge_prompt": str(prompts_data["judge_prompt"]),
            "judge_prompt_sha256": str(prompts_data["judge_prompt_sha256"]),
            "judge_temperature": verdicts_data.get("judge_temperature"),
            "judge_reasoning_effort": verdicts_data.get("judge_reasoning_effort"),
        }
    )
    previous_summary = report.get("summary") or {}
    summary = summarise(report["items"])
    if "cross_judge" in previous_summary:
        summary["cross_judge"] = previous_summary["cross_judge"]
    report["summary"] = summary
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )  # LF on every OS
    return report


class _LexicalOnlyEmbedder:
    """`Embedder` that never calls an API: raises so `HybridRetriever` degrades to
    lexical-only retrieval (D-033 path) — used for DeepSeek-only eval runs where the
    Mistral embeddings endpoint must not be called."""

    model = "lexical-only"

    def embed(self, texts: Any) -> Any:
        from rag.embeddings import EmbeddingError

        raise EmbeddingError("lexical-only eval run: embedding provider disabled")


def main(argv: list[str] | None = None) -> int:
    from app.ask import _UNSET, make_agent
    from app.config import get_settings
    from app.tracing import OFF, build_tracing
    from rag.answer import (
        ANSWER_MODEL,
        DEEPSEEK_MODEL,
        PROMPT_VERSION,
        DeepSeekAnswerer,
        MistralAnswerer,
        prompt_sha256,
    )
    from rag.jev_router import enabled as jev_router_enabled
    from rag.jev_router import rerank_enabled as jev_rerank_enabled

    parser = argparse.ArgumentParser(prog="python -m evals.agent")
    parser.add_argument("--set", default="golden")
    parser.add_argument("--include-drafts", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--provider",
        choices=("mistral", "deepseek"),
        default="mistral",
        help="answer model provider: mistral (default) or deepseek (eval comparison)",
    )
    parser.add_argument("--model", help="override the provider's default answer model")
    parser.add_argument(
        "--reasoning-effort",
        choices=("low", "medium", "high", "max"),
        default=None,
        help="reasoning_effort for the Mistral answer model (default: not sent; Mistral only)",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="send full traces to Langfuse (tag `eval`) with per-item scores (D-021)",
    )
    parser.add_argument(
        "--rules",
        choices=("verified", "all", "none"),
        default="verified",
        help="rules-table rows the agent may use: verified (default), all (drafts too), none",
    )
    parser.add_argument(
        "--judge",
        action="store_true",
        help=f"check every answer with the faithfulness judge ({faithfulness.JUDGE_MODEL}; billed)",
    )
    parser.add_argument(
        "--judge-provider",
        choices=("mistral", "deepseek", "gemini"),
        default="mistral",
        help="primary judge provider: mistral (default), deepseek, or gemini (third family)",
    )
    parser.add_argument("--judge-model", help="override the primary judge's default model")
    parser.add_argument(
        "--judge-reasoning",
        choices=("low", "medium", "high"),
        default=faithfulness.JUDGE_REASONING_EFFORT,
        help="reasoning_effort for Mistral / Gemini faithfulness judges (default: low)",
    )
    parser.add_argument(
        "--cross-judge",
        choices=("none", "deepseek", "gemini", "mistral"),
        default="none",
        help="run a second offline cross-family judge and export disagreements to internal coms/",
    )
    parser.add_argument(
        "--cross-judge-model",
        help="override the cross-family judge's default model",
    )
    parser.add_argument(
        "--disagreements-out",
        type=Path,
        help="path for the cross-judge disagreement markdown sheet",
    )
    parser.add_argument(
        "--dump-judge-prompts",
        type=Path,
        help="write rendered faithfulness judge prompts per answered item to PATH",
    )
    parser.add_argument(
        "--apply-judge-verdicts",
        type=Path,
        help="merge external StructuredVerdicts JSON into an unjudged report (no API calls)",
    )
    parser.add_argument(
        "--in",
        dest="in_report",
        type=Path,
        help="input unjudged report JSON for --apply-judge-verdicts",
    )
    parser.add_argument(
        "--prompts",
        type=Path,
        help="dumped judge prompts JSON for --apply-judge-verdicts",
    )
    parser.add_argument(
        "--ids",
        help="comma-separated golden ids; run only this subset (quick slice between full runs)",
    )
    parser.add_argument(
        "--enabled-topics",
        help="comma-separated OUT_OF_SCOPE topics unlocked for this run (default: the "
        "ENABLED_TOPICS setting; golden_v2 needs naturalisation,family_reunification,other_permit)",
    )
    parser.add_argument(
        "--lexical-only",
        action="store_true",
        help="disable Mistral embeddings and degrade HybridRetriever to lexical-only (D-033 path)",
    )
    args = parser.parse_args(argv)

    if args.reasoning_effort is not None and args.provider != "mistral":
        parser.error("--reasoning-effort requires --provider mistral")

    if args.apply_judge_verdicts is not None:
        if args.in_report is None or args.prompts is None or args.out is None:
            raise SystemExit("--apply-judge-verdicts requires --in, --prompts and --out")
        report = apply_judge_verdicts(
            args.in_report, args.prompts, args.apply_judge_verdicts, args.out
        )
        print(json.dumps(report["summary"], indent=2))
        print(f"Report: {args.out}")
        return 0

    golden = load_golden_set(set_path(args.set))
    selected = [i for i in golden.items if args.include_drafts or i.verified]
    if args.ids:
        wanted = [token.strip() for token in args.ids.split(",") if token.strip()]
        known = {i.id for i in selected}
        unknown = [i for i in wanted if i not in known]
        if unknown:
            raise SystemExit(f"unknown or unselected ids: {', '.join(unknown)}")
        selected = [i for i in selected if i.id in set(wanted)]
    tracing = build_tracing("full") if args.trace else OFF
    settings = get_settings()
    if args.provider == "deepseek":
        if settings.deepseek_api_key is None:
            raise SystemExit("DEEPSEEK_API_KEY is not set")
        answer_model = args.model or DEEPSEEK_MODEL
        answerer: Any = DeepSeekAnswerer(
            settings.deepseek_api_key.get_secret_value(), model=answer_model
        )
    else:
        if settings.mistral_api_key is None:
            raise SystemExit("MISTRAL_API_KEY is not set")
        answer_model = args.model or ANSWER_MODEL
        answerer = MistralAnswerer(
            settings.mistral_api_key.get_secret_value(),
            model=answer_model,
            reasoning_effort=args.reasoning_effort,
        )
    # Production wiring: `make_agent` defaults to MistralEmbedder (`mistral-embed`),
    # `default_extractor()` (`deepseek-flash`), and `default_judge()` (`DeepSeekJudge`) for the
    # in-graph entailment gate. Only `--lexical-only` disables vector embeddings.
    eval_embedder: Any = _LexicalOnlyEmbedder() if args.lexical_only else _UNSET
    agent = make_agent(
        args.rules,
        tracing,
        tags=("eval", f"golden-v{golden.version}"),
        answerer=answerer,
        enabled_topics=(
            [t.strip() for t in args.enabled_topics.split(",") if t.strip()]
            if args.enabled_topics
            else None
        ),
        embedder=eval_embedder,
    )

    def _build_judge(provider: str, model_override: str | None) -> Any:
        if provider == "deepseek":
            if settings.deepseek_api_key is None:
                raise SystemExit("DEEPSEEK_API_KEY is not set")
            return faithfulness.DeepSeekJudge(
                settings.deepseek_api_key.get_secret_value(),
                model=model_override or faithfulness.DEEPSEEK_JUDGE_MODEL,
            )
        if provider == "gemini":
            gemini_key = getattr(settings, "gemini_api_key", None)
            if gemini_key is None:
                raise SystemExit("GEMINI_API_KEY is not set")
            return faithfulness.GeminiJudge(
                gemini_key.get_secret_value(),
                model=model_override or faithfulness.GEMINI_JUDGE_MODEL,
                reasoning_effort=args.judge_reasoning,
            )
        if settings.mistral_api_key is None:
            raise SystemExit("MISTRAL_API_KEY is not set")
        return faithfulness.MistralJudge(
            settings.mistral_api_key.get_secret_value(),
            model=model_override or faithfulness.JUDGE_MODEL,
            reasoning_effort=args.judge_reasoning,
        )

    judge: Any = _build_judge(args.judge_provider, args.judge_model) if args.judge else None
    cross_judge: Any = None
    if args.cross_judge != "none":
        if judge is None:
            raise SystemExit("--cross-judge requires --judge")
        cross_judge = _build_judge(args.cross_judge, args.cross_judge_model)
    today = datetime.now(UTC).date()
    items = []
    cross_pairs: list[dict[str, Any]] = []
    dumped_prompts: list[dict[str, Any]] = []
    for item in selected:
        started = time.perf_counter()
        # D-031 §3: `permit_type` is an explicit request field, forwarded like
        # `AskRequest.permit_type` (always wins over extraction, skips the orientation).
        request = {"question": item.question, "on": today, **item.tool_inputs}
        if item.permit_type:
            request["permit_type"] = item.permit_type
        state = _retry_transient(
            lambda request=request: agent(request),
            f"{item.id}/agent",
        )
        latency_ms = (time.perf_counter() - started) * 1000
        judged = None
        answered = state["response"]["kind"] == "answer" and state.get("checked")
        wants_judge = judge is not None and answered
        wants_dump = args.dump_judge_prompts is not None and answered and state["checked"].kept
        sources: dict[str, str] = {}
        if wants_judge or wants_dump:
            tool_facts = [fact for out in state.get("tool_outputs", []) for fact in out.facts]
            sources = faithfulness.citable_texts(
                state["search"].chunks, state.get("rules", []), state["lang"], tool_facts
            )
        if wants_judge:
            judged = _retry_transient(
                lambda item=item, state=state, sources=sources: judge.judge(
                    item.question, state["checked"].kept, sources
                ),
                f"{item.id}/judge",
            )
            if cross_judge is not None:
                secondary = _retry_transient(
                    lambda item=item, state=state, sources=sources: cross_judge.judge(
                        item.question, state["checked"].kept, sources
                    ),
                    f"{item.id}/cross-judge",
                )
                cited_refs = [s["ref"] for s in state["response"]["sources"]]
                for idx, (pv, sv) in enumerate(
                    zip(judged.verdicts, secondary.verdicts, strict=True), start=1
                ):
                    cross_pairs.append(
                        {
                            "item_id": item.id,
                            "sentence_index": idx,
                            "question": item.question,
                            "sentence": pv.sentence.text,
                            "cited": cited_refs,
                            "primary_verdict": pv.verdict,
                            "primary_reason": pv.reason,
                            "secondary_verdict": sv.verdict,
                            "secondary_reason": sv.reason,
                        }
                    )
        if wants_dump:
            dumped_prompts.append(
                {
                    "id": item.id,
                    "question": item.question,
                    "sentences": [
                        {
                            "n": idx,
                            "text": s.text,
                            "chunk_ids": list(s.chunk_ids),
                            "section": s.section,
                            "style": s.style,
                            "role": s.role,
                        }
                        for idx, s in enumerate(state["checked"].kept, start=1)
                    ],
                    "prompt": faithfulness.render_prompt(
                        item.question, state["checked"].kept, sources
                    ),
                }
            )
        items.append(score(item, state, latency_ms, judged))
        if trace_id := state.get("trace_id"):
            items[-1]["trace_id"] = trace_id
            tracing.score(trace_id, "behaviour_correct", float(items[-1]["correct"]), item.id)
            if items[-1].get("faithfulness") is not None:
                tracing.score(trace_id, "faithfulness", items[-1]["faithfulness"], item.id)
            if items[-1]["key_fact_figure_recall"] is not None:
                tracing.score(
                    trace_id, "key_fact_figure_recall", items[-1]["key_fact_figure_recall"], item.id
                )
        print(f"{item.id} {item.expected_behaviour:>8} -> {items[-1]['kind']}", flush=True)
    cross_summary = (
        compare_verdicts(
            cross_pairs,
            primary_label=f"{judge.provider}:{judge.model}",
            secondary_label=f"{cross_judge.provider}:{cross_judge.model}",
        )
        if cross_judge is not None and judge is not None
        else None
    )
    report = {
        "schema": REPORT_SCHEMA,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "set": {
            "name": args.set,
            "version": golden.version,
            "items": len(selected),
            "slice": [i.id for i in selected] if args.ids else None,
            "includes_drafts": any(not i.verified for i in selected),
        },
        "agent": {
            "answer_provider": args.provider,
            "answer_model": answer_model,
            "answer_reasoning_effort": args.reasoning_effort,
            "answer_temperature": answerer.temperature,
            "prompt": PROMPT_VERSION,
            "prompt_sha256": prompt_sha256(),
            "in_force_on": str(today),
            "rules": args.rules,
            "jev_router_disabled": not jev_router_enabled(),
            "jev_rerank_enabled": jev_rerank_enabled(),
            "regime_pack_enabled": bool(getattr(settings, "regime_pack_enabled", False)),
            "two_tier_entailment_enabled": bool(
                getattr(settings, "two_tier_entailment_enabled", False)
            ),
            "entailment_fast_provider": getattr(settings, "entailment_fast_provider", None),
            "lexical_only": bool(args.lexical_only),
            **(
                {
                    "judge_provider": judge.provider,
                    "judge_model": judge.model,
                    "judge_prompt": faithfulness.PROMPT_VERSION,
                    "judge_prompt_sha256": faithfulness.prompt_sha256(),
                    "judge_temperature": judge.temperature,
                    "judge_reasoning_effort": judge.reasoning_effort,
                }
                if judge
                else {}
            ),
            **(
                {
                    "cross_judge_provider": cross_judge.provider,
                    "cross_judge_model": cross_judge.model,
                }
                if cross_judge
                else {}
            ),
        },
        "summary": {
            **summarise(items),
            **(
                {"cross_judge": {k: v for k, v in cross_summary.items() if k != "disagreements"}}
                if cross_summary is not None
                else {}
            ),
        },
        "items": items,
    }
    tracing.flush()
    out = args.out or REPO_ROOT / "reports" / f"{today.isoformat()}-agent.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    out.write_text(report_text, encoding="utf-8", newline="\n")  # LF on every OS
    if args.dump_judge_prompts is not None:
        dump_judge_prompts(dumped_prompts, args.dump_judge_prompts)
        print(f"Judge prompts: {args.dump_judge_prompts}")
    if cross_summary is not None:
        disagreements_out = (
            args.disagreements_out
            or REPO_ROOT / "internal coms" / f"{today.isoformat()}-judge-disagreements.md"
        )
        disagreements_out.parent.mkdir(parents=True, exist_ok=True)
        disagreements_out.write_text(
            render_disagreements_markdown(cross_summary), encoding="utf-8", newline="\n"
        )
        print(f"Disagreements review: {disagreements_out}")
    print(json.dumps(report["summary"], indent=2))
    print(f"Report: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
