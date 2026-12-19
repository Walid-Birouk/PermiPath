"""Calibration of the faithfulness judge (`rag.faithfulness`, D-025) on labelled sentences.

    uv run --project backend python -m evals.judge [--set faithfulness] [--include-drafts]

Calls the judge model (`mistral-large-4-0`; billed, one call per item). Writes
`reports/<date>-judge.json` and prints a summary.

The set (`evals/golden/<set>.yaml`) holds verbatim source excerpts and answer sentences labelled
`supported` true or false by the maintainer. Each item is judged alone. Metrics:

- Accuracy: share of items whose verdict equals the label (an `unjudged` verdict is wrong).
- Unsupported recall: share of unsupported sentences the judge flags. The number that matters
  for a guard: a missed error reaches the user.
- Unsupported precision: share of flagged sentences that are unsupported. A false alarm removes
  a correct sentence.
- Citation checker comparison: unsupported sentences that the figure-level checker
  (`rag.citations.check`) keeps, i.e. errors only the judge can catch.
"""

import argparse
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from evals import REPO_ROOT
from evals.golden_set import GOLDEN_DIR
from rag.citations import AnswerSentence, check
from rag.faithfulness import Judge, SentenceVerdict

REPORT_SCHEMA = "permipath.judge-calibration.v1"


class CalibrationItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^c\d{3}$")
    question: str
    lang: Literal["fr", "en"]
    sentence: str
    cites: tuple[str, ...] = Field(min_length=1)
    supported: bool
    notes: str = ""
    verified_by: str | None = None
    verified_at: date | None = None

    @property
    def verified(self) -> bool:
        return self.verified_by is not None and self.verified_at is not None


class CalibrationSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    sources: dict[str, str]
    items: tuple[CalibrationItem, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [i.id for i in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate item ids")
        for item in self.items:
            if (item.verified_by is None) != (item.verified_at is None):
                raise ValueError(f"{item.id}: set both verified_by and verified_at, or neither")
            missing = [c for c in item.cites if c not in self.sources]
            if missing:
                raise ValueError(f"{item.id}: unknown sources {missing}")
        return self


def load_calibration_set(path: Path) -> CalibrationSet:
    return CalibrationSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def score_item(
    item: CalibrationItem, verdict: SentenceVerdict, sources: dict[str, str]
) -> dict[str, Any]:
    sentence = AnswerSentence(item.sentence, item.cites)
    checker_keeps = bool(check([sentence], sources).kept)
    return {
        "id": item.id,
        "expected": "supported" if item.supported else "unsupported",
        "verdict": verdict.verdict,
        "correct": verdict.verdict == ("supported" if item.supported else "unsupported"),
        "reason": verdict.reason,
        "citation_checker_keeps": checker_keeps,
    }


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 3) if denominator else None


def cohens_kappa(items: list[dict[str, Any]]) -> float | None:
    """Inter-rater agreement (Cohen's kappa) between human labels and judge verdicts on judged
    items. Returns None when no items were judged or chance agreement equals 1.0."""
    judged = [i for i in items if i["verdict"] in ("supported", "unsupported")]
    n = len(judged)
    if n == 0:
        return None
    po = sum(1 for i in judged if i["expected"] == i["verdict"]) / n
    p_exp_pos = sum(1 for i in judged if i["expected"] == "supported") / n
    p_obs_pos = sum(1 for i in judged if i["verdict"] == "supported") / n
    pe = p_exp_pos * p_obs_pos + (1.0 - p_exp_pos) * (1.0 - p_obs_pos)
    if pe >= 1.0:
        return None
    return round(float((po - pe) / (1.0 - pe)), 3)


def summarise(items: list[dict[str, Any]]) -> dict[str, Any]:
    unsupported = [i for i in items if i["expected"] == "unsupported"]
    flagged = [i for i in items if i["verdict"] == "unsupported"]
    return {
        "items": len(items),
        "accuracy": _ratio(sum(i["correct"] for i in items), len(items)),
        "cohens_kappa": cohens_kappa(items),
        "unsupported_recall": _ratio(
            sum(i["verdict"] == "unsupported" for i in unsupported), len(unsupported)
        ),
        "unsupported_precision": _ratio(
            sum(i["expected"] == "unsupported" for i in flagged), len(flagged)
        ),
        "unjudged": sum(i["verdict"] == "unjudged" for i in items),
        "unsupported_kept_by_citation_checker": [
            i["id"] for i in unsupported if i["citation_checker_keeps"]
        ],
    }


def run(calibration: CalibrationSet, items: list[CalibrationItem], judge: Judge) -> dict[str, Any]:
    """Scored items and summary; one judge call per item."""
    scored = []
    tokens = {"judge_prompt_tokens": 0, "judge_completion_tokens": 0}
    for item in items:
        sources = {c: calibration.sources[c] for c in item.cites}
        judged = judge.judge(item.question, [AnswerSentence(item.sentence, item.cites)], sources)
        tokens["judge_prompt_tokens"] += judged.prompt_tokens
        tokens["judge_completion_tokens"] += judged.completion_tokens
        scored.append(score_item(item, judged.verdicts[0], calibration.sources))
    return {"summary": {**summarise(scored), "tokens": tokens}, "items": scored}


def compare_verdicts(
    pairs: list[dict[str, Any]],
    primary_label: str = "primary",
    secondary_label: str = "secondary",
) -> dict[str, Any]:
    """Inter-judge agreement, Cohen's kappa, and disagreement records across sentence pairs.

    Each pair carries `item_id`, `question`, `sentence`, `primary_verdict`, `primary_reason`,
    `secondary_verdict`, `secondary_reason`, and optional `cited` list.
    """
    comparable = [
        p
        for p in pairs
        if p["primary_verdict"] in ("supported", "unsupported")
        and p["secondary_verdict"] in ("supported", "unsupported")
    ]
    agreements = sum(1 for p in comparable if p["primary_verdict"] == p["secondary_verdict"])
    kappa_rows = [
        {"expected": p["primary_verdict"], "verdict": p["secondary_verdict"]} for p in comparable
    ]
    disagreements = [p for p in pairs if p["primary_verdict"] != p["secondary_verdict"]]
    return {
        "primary": primary_label,
        "secondary": secondary_label,
        "sentences_total": len(pairs),
        "sentences_comparable": len(comparable),
        "agreement_rate": _ratio(agreements, len(comparable)),
        "cohens_kappa": cohens_kappa(kappa_rows),
        "disagreement_count": len(disagreements),
        "disagreements": disagreements,
    }


def render_disagreements_markdown(comparison: dict[str, Any]) -> str:
    """Render a human review sheet for cross-family judge disagreements (`internal coms/`)."""
    primary = comparison["primary"]
    secondary = comparison["secondary"]
    compared = comparison["sentences_comparable"]
    total = comparison["sentences_total"]
    lines = [
        "# Cross-Family Judge Disagreement Review",
        "",
        f"- **Primary judge:** `{primary}`",
        f"- **Secondary judge:** `{secondary}`",
        f"- **Sentences compared:** {compared} / {total}",
        f"- **Agreement rate:** {comparison['agreement_rate']}",
        f"- **Inter-judge Cohen's kappa:** {comparison['cohens_kappa']}",
        f"- **Disagreements to review:** {comparison['disagreement_count']}",
        "",
    ]
    disagreements = comparison["disagreements"]
    if not disagreements:
        lines.append("No disagreements between the two judges.")
        return "\n".join(lines) + "\n"
    for idx, d in enumerate(disagreements, start=1):
        cited = ", ".join(d.get("cited") or ()) or "none"
        p_reason = d["primary_reason"] or "(no reason)"
        s_reason = d["secondary_reason"] or "(no reason)"
        lines.extend(
            [
                f"## {idx}. `{d['item_id']}` (sentence {d.get('sentence_index', idx)})",
                "",
                f"- **Question:** {d['question']}",
                f"- **Sentence:** {d['sentence']}",
                f"- **Cited sources:** `{cited}`",
                f"- **`{primary}`:** `{d['primary_verdict']}` — {p_reason}",
                f"- **`{secondary}`:** `{d['secondary_verdict']}` — {s_reason}",
                (
                    "- **Maintainer review:** `[ ] Agree primary` / `[ ] Agree secondary` / "
                    "`[ ] Neither (note: )`"
                ),
                "",
            ]
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from app.config import get_settings
    from rag import faithfulness

    parser = argparse.ArgumentParser(prog="python -m evals.judge")
    parser.add_argument("--set", default="faithfulness")
    parser.add_argument("--include-drafts", action="store_true")
    parser.add_argument(
        "--provider",
        choices=("mistral", "deepseek", "gemini"),
        default="mistral",
        help="judge provider: mistral (default), deepseek, or gemini (neutral third-family judge)",
    )
    parser.add_argument("--model", help="override the provider's default judge model")
    parser.add_argument(
        "--reasoning",
        choices=("low", "medium", "high"),
        default=faithfulness.JUDGE_REASONING_EFFORT,
        help="reasoning_effort for Mistral / Gemini faithfulness judges (default: low)",
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    calibration = load_calibration_set(GOLDEN_DIR / f"{args.set}.yaml")
    selected = [i for i in calibration.items if args.include_drafts or i.verified]
    if not selected:
        raise SystemExit("no verified item (use --include-drafts to score drafts)")
    settings = get_settings()
    judge: Any
    if args.provider == "deepseek":
        if settings.deepseek_api_key is None:
            raise SystemExit("DEEPSEEK_API_KEY is not set")
        model = args.model or faithfulness.DEEPSEEK_JUDGE_MODEL
        judge = faithfulness.DeepSeekJudge(
            settings.deepseek_api_key.get_secret_value(), model=model
        )
    elif args.provider == "gemini":
        gemini_key = getattr(settings, "gemini_api_key", None)
        if gemini_key is None:
            raise SystemExit("GEMINI_API_KEY is not set")
        model = args.model or faithfulness.GEMINI_JUDGE_MODEL
        judge = faithfulness.GeminiJudge(
            gemini_key.get_secret_value(),
            model=model,
            reasoning_effort=args.reasoning,
        )
    else:
        if settings.mistral_api_key is None:
            raise SystemExit("MISTRAL_API_KEY is not set")
        model = args.model or faithfulness.JUDGE_MODEL
        judge = faithfulness.MistralJudge(
            settings.mistral_api_key.get_secret_value(),
            model=model,
            reasoning_effort=args.reasoning,
        )
    result = run(calibration, selected, judge)
    today = datetime.now(UTC).date()
    report = {
        "schema": REPORT_SCHEMA,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "set": {"name": args.set, "version": calibration.version, "items": len(selected)},
        "judge": {
            "provider": args.provider,
            "model": judge.model,
            "prompt": faithfulness.PROMPT_VERSION,
            "prompt_sha256": faithfulness.prompt_sha256(),
            "temperature": judge.temperature,
            "reasoning_effort": judge.reasoning_effort,
        },
        **result,
    }
    out = args.out or REPO_ROOT / "reports" / f"{today.isoformat()}-judge-{args.provider}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    report_text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    out.write_text(report_text, encoding="utf-8", newline="\n")  # LF on every OS
    print(json.dumps(report["summary"], indent=2))
    print(f"Report: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
