"""Optional two-tier faithfulness gate (System 1 entailment front-running the LLM judge).

Measured on `evals/golden/faithfulness.yaml` (2026-12-11, see evals/bench/): a single
System 1 Noul call catches 6/6 French condition-swap / figure-distortion cases at
p50 ~165 ms (`jev-1.14.0`) / ~252 ms (`gemini-decision-1`) vs p50 ~4.5 s for the LLM judge.
This module wires that as an opt-in gate: a fast System 1 Noul per sentence decides clear
cases; only mid-band (uncertain) probabilities escalate to the LLM judge. The DEFAULT
mid-band judge is `DeepSeekJudge` on `deepseek-flash` (thinking disabled, tight
`max_tokens`) via `default_judge()` whenever `DEEPSEEK_API_KEY` is set — `mistral-large-4-0`
is never the default judge anymore (Mistral is for embeddings only); `MistralJudge` remains
as an opt-in/injected judge for tests and evals. Disabled by default — offline evals and
unit tests are unaffected, and with no System 1 key configured it degrades gracefully to
the judge (or `unjudged` when no judge is configured either).

No legal figures are hardcoded here (AGENTS.md, rule 6); the question text only restates
the support criteria of `rag/prompts/faithfulness.v1.md`.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from rag.citations import AnswerSentence
from rag.faithfulness import Judge, JudgedAnswer, SentenceVerdict

GATE_PROMPT_VERSION = "two-tier-entailment.v1"

_NOUL_INSTRUCTIONS = (
    "You check an answer sentence about French residence permits against the official source "
    "text it cites. Decide whether the source states everything the sentence says. Judge the "
    "sentence only against its cited source, never against general knowledge."
)
_NOUL_TRUE = (
    "Supported ONLY if every claim is stated by the cited source (a faithful translation or "
    "paraphrase counts); every figure (amount, hours, duration, deadline, percentage, article "
    "number) refers to the same thing as in the source; conditions are kept (a prerequisite "
    "already stated in the user's question or established profile, such as holding a student "
    "permit, does not need to be repeated verbatim in every sentence); the meaning is not "
    "reversed or strengthened."
)
_NOUL_FALSE = (
    "Unsupported if any claim or figure is missing, attached to another quantity or condition, "
    "if a condition is dropped, if the meaning is reversed or strengthened, if the sentence "
    "adds a claim no cited source states, or if it cites no source."
)


@dataclass(frozen=True)
class EntailmentConfig:
    """`fast_provider`: `auto` (gemini-decision-1 when GEMINI_API_KEY, else jev-1.14.0 when
    TYPESAFE_API_KEY), `gemini`, or `jev`. The uncertain band `[low, high]` escalates."""

    fast_provider: str = "auto"
    uncertain_low: float = 0.20
    uncertain_high: float = 0.80
    timeout_s: float = 10.0


def _gemini_key() -> str | None:
    env = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if env:
        return env
    try:
        from app.config import get_settings

        key = get_settings().gemini_api_key
        return key.get_secret_value() if key is not None else None
    except Exception:
        return None


def _typesafe_key() -> str | None:
    env = os.environ.get("TYPESAFE_API_KEY")
    if env:
        return env
    try:
        from app.config import get_settings

        key = get_settings().typesafe_api_key
        return key.get_secret_value() if key is not None else None
    except Exception:
        return None


def _deepseek_key() -> str | None:
    """`DEEPSEEK_API_KEY` OS env first (tests monkeypatch it), then `.env` via Settings."""
    env = os.environ.get("DEEPSEEK_API_KEY")
    if env:
        return env
    try:
        from app.config import get_settings

        key = get_settings().deepseek_api_key
        return key.get_secret_value() if key is not None else None
    except Exception:
        return None


def _mistral_key() -> str | None:
    """`MISTRAL_API_KEY` OS env first, then `.env` via Settings."""
    env = os.environ.get("MISTRAL_API_KEY")
    if env:
        return env
    try:
        from app.config import get_settings

        key = get_settings().mistral_api_key
        return key.get_secret_value() if key is not None else None
    except Exception:
        return None


def default_judge() -> Judge:
    """Default mid-band LLM judge for the two-tier gate.

    `DeepSeekJudge` (`deepseek-flash`, thinking explicitly disabled, tight `max_tokens`)
    when `DEEPSEEK_API_KEY` is set — the default since Phase 2; the legacy `MistralJudge`
    (`mistral-large-4-0`) only as a fallback when no DeepSeek key is configured. Mistral is
    never the default judge when a DeepSeek key is available (Mistral = embeddings only).
    """
    from rag.faithfulness import DeepSeekJudge, MistralJudge

    deepseek_key = _deepseek_key()
    if deepseek_key:
        return DeepSeekJudge(deepseek_key)
    mistral_key = _mistral_key()
    if mistral_key:
        return MistralJudge(mistral_key)
    raise RuntimeError("DEEPSEEK_API_KEY and MISTRAL_API_KEY are both unset")


def resolve_fast_provider(config: EntailmentConfig) -> str | None:
    """`gemini` / `jev`, or None when no System 1 key is configured (graceful fallback)."""
    if config.fast_provider == "gemini":
        return "gemini" if _gemini_key() else None
    if config.fast_provider == "jev":
        return "jev" if _typesafe_key() else None
    if _gemini_key():
        return "gemini"
    if _typesafe_key():
        return "jev"
    return None


class TwoTierEntailmentGate:
    """Fast System 1 Noul per claim sentence; mid-band probabilities escalate to `judge`."""

    def __init__(
        self,
        config: EntailmentConfig | None = None,
        *,
        judge: Judge | None = None,
        fast: Any = None,
    ) -> None:
        self.config = config or EntailmentConfig()
        self.judge = judge
        self._fast = fast  # injectable fake for tests

    def available(self) -> bool:
        return (
            self._fast is not None
            or resolve_fast_provider(self.config) is not None
            or self.judge is not None
        )

    # ------------------------------------------------------------------ fast tier
    def _fast_probabilities(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> list[float] | None:
        """P(supported) per claim sentence from one batched System 1 call; None on failure."""
        if self._fast is not None:
            return list(self._fast(question, sentences, sources))
        provider = resolve_fast_provider(self.config)
        if provider == "gemini":
            probs = self._gemini_fast(question, sentences, sources)
            if probs is not None:
                return probs
            if self.config.fast_provider == "auto" and _typesafe_key():
                return self._jev_fast(question, sentences, sources)
            return None
        if provider == "jev":
            return self._jev_fast(question, sentences, sources)
        return None

    def _gemini_fast(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> list[float] | None:
        try:
            from google import genai

            client = genai.Client(api_key=_gemini_key())
            labels = {
                sid: f"S{i + 1}"
                for i, sid in enumerate(
                    {s for sent in sentences for s in sent.chunk_ids if s in sources}
                )
            }
            src_text = "\n\n".join(f"{labels[sid]}\n{sources[sid]}" for sid in labels)
            numbered = "\n".join(
                f"{i + 1}. "
                f"[{', '.join(labels[c] for c in s.chunk_ids if c in labels) or 'none'}] "
                f"{s.text}"
                for i, s in enumerate(sentences)
            )
            inp = f"Question:\n{question}\n\nSources:\n{src_text}\n\nSentences:\n{numbered}"
            questions: dict[str, Any] = {
                f"s{i}": {
                    "type": "noul",
                    "instructions": _NOUL_INSTRUCTIONS,
                    "criteria": {"true_description": _NOUL_TRUE, "false_description": _NOUL_FALSE},
                }
                for i in range(len(sentences))
            }
            resp = client.decisions.create(
                input=inp,
                model="models/gemini-decision-1",
                questions=questions,
                api_version="v1beta",
                timeout=self.config.timeout_s,
            )
            answers = resp.answers or {}
            return [float(cast(Any, answers[f"s{i}"]).noul) for i in range(len(sentences))]
        except Exception:
            return None

    def _jev_fast(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> list[float] | None:
        try:
            from typesafe_sdk import AsyncTypeSafeClient, Noul

            from rag.jev_router import default_model

            async def _call() -> list[float]:
                async with AsyncTypeSafeClient(api_key=_typesafe_key()) as client:
                    state = {
                        "question": question,
                        "sentences": "\n".join(
                            f"{i + 1}. {s.text}" for i, s in enumerate(sentences)
                        ),
                        "sources": "\n\n".join(f"[{sid}]\n{text}" for sid, text in sources.items()),
                    }
                    questions = {
                        f"s{i}": Noul(
                            instructions=_NOUL_INSTRUCTIONS,
                            criteria={"true": _NOUL_TRUE, "false": _NOUL_FALSE},
                        )
                        for i in range(len(sentences))
                    }
                    resp = await client.system_one(
                        state=state,
                        questions=questions,
                        model=default_model(),
                        timeout=self.config.timeout_s,
                    )
                return [resp.nouls[f"s{i}"].noul for i in range(len(sentences))]

            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(_call())
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, _call()).result()
        except Exception:
            return None

    # ------------------------------------------------------------------ gate
    def check(
        self,
        question: str,
        sentences: Sequence[AnswerSentence],
        sources: Mapping[str, str],
    ) -> JudgedAnswer:
        """Verdict per sentence: fast Noul outside the uncertain band, judge inside it.

        With no System 1 available, every sentence goes to the judge (or is `unjudged`
        when no judge is configured either) — never a fabricated verdict.
        """
        claims = [s for s in sentences if s.role == "claim"]
        if not claims:
            return JudgedAnswer(
                [SentenceVerdict(s, "unjudged") for s in sentences],
                model="two-tier:none",
                prompt_version=GATE_PROMPT_VERSION,
            )
        probs = self._fast_probabilities(question, claims, sources)
        low, high = self.config.uncertain_low, self.config.uncertain_high
        model = "two-tier"
        verdicts: list[SentenceVerdict | None] = [None] * len(claims)
        # Mid-band (or fast-tier-unavailable) sentences escalate to the judge in ONE
        # batched call instead of one sequential call per sentence — the dominant latency
        # cost of the gate on answers with many claim sentences.
        mid = [
            i
            for i, sentence in enumerate(claims)
            if (p := probs[i] if probs is not None else None) is None or low < p < high
        ]
        if mid and self.judge is not None:
            judged = self.judge.judge(question, [claims[i] for i in mid], sources)
            model = f"two-tier+judge:{judged.model}"
            for i, v in zip(mid, judged.verdicts, strict=True):
                p = probs[i] if probs is not None else None
                verdicts[i] = SentenceVerdict(
                    claims[i],
                    v.verdict,
                    f"escalated p={p:.3f}: {v.reason}" if p is not None else v.reason,
                )
        elif mid:
            for i in mid:
                verdicts[i] = SentenceVerdict(claims[i], "unjudged", "no fast tier and no judge")
        for i, sentence in enumerate(claims):
            p = probs[i] if probs is not None else None
            if verdicts[i] is not None:
                continue
            if p is not None and p <= low:
                verdicts[i] = SentenceVerdict(
                    sentence, "unsupported", f"system1 p={p:.3f} <= {low}"
                )
            elif p is not None and p >= high:
                verdicts[i] = SentenceVerdict(sentence, "supported", f"system1 p={p:.3f} >= {high}")
            else:  # pragma: no cover - defensive
                verdicts[i] = SentenceVerdict(sentence, "unjudged", "no fast tier and no judge")
        resolved = cast("list[SentenceVerdict]", verdicts)
        # Re-align with the original sentence list (non-claims are unjudged).
        by_id = {id(v.sentence): v for v in resolved}
        full = [by_id.get(id(s)) or SentenceVerdict(s, "unjudged") for s in sentences]
        return JudgedAnswer(full, model=model, prompt_version=GATE_PROMPT_VERSION)
