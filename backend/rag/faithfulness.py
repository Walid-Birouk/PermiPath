"""Faithfulness judge: is each answer sentence supported by the sources it cites? (D-025)

The citation checker (`rag.citations`) verifies that a sentence cites retrieved sources and that
its figures appear in them. It cannot tell whether a figure is attached to the right quantity
("exempt below 4,50 €" read as "minimum of 4,50 €"), nor catch a claim without figures that the
source contradicts. The judge reads each sentence with the text of the sources it cites and
returns `supported` or `unsupported`, with a reason.

The model is behind `Judge`, so callers are tested with a fake. The DEFAULT judge is
`DeepSeekJudge` on the direct DeepSeek API, model `deepseek-flash` (DeepSeek-V4.1-Flash),
thinking mode explicitly disabled (`"thinking": {"type": "disabled"}`) and a
tight `max_tokens` — selected by `rag.entailment.default_judge()` whenever `DEEPSEEK_API_KEY`
is set. `MistralJudge` (`mistral-large-4-0`, Mistral Large 4, GA; docs.mistral.ai/models/
mistral-large-4-0, read 2026-11-28 — a different, larger model than the answer model, to
limit self-preference) remains available as an opt-in/injected judge for tests and evals;
Mistral is for embeddings only and is never the default judge when a DeepSeek key is set.
"""

import hashlib
import random
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from rag._http import post_chat
from rag.answer import DEEPSEEK_BASE_URL, DEEPSEEK_MODEL, EXCERPT_CHARS
from rag.citations import AnswerSentence
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow
from tools.runtime import ToolFact

PROMPT_VERSION = "faithfulness.v1"
"""Prompt history: v1 first version (2026-11-28)."""
PROMPT_PATH = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
JUDGE_MODEL = "mistral-large-4-0"
"""Opt-in Mistral judge model (tests/evals injection only — never the default judge)."""
DEEPSEEK_JUDGE_MODEL = DEEPSEEK_MODEL
"""Default judge model: `deepseek-flash` (DeepSeek-V4.1-Flash) on the direct API."""
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
"""Google Gemini OpenAI-compatible REST base URL (`ai.google.dev/gemini-api/docs/openai`)."""
GEMINI_JUDGE_MODEL = "gemini-3.8-flash"
"""Neutral third-family eval judge (Google Gemini, independent of Mistral and DeepSeek)."""
DEEPSEEK_JUDGE_MAX_TOKENS = 512
"""Tight output cap for the verdicts JSON on the default DeepSeek judge."""
_THINKING_DISABLED: dict[str, Any] = {"type": "disabled"}
"""Top-level `thinking` payload sent on DeepSeek direct-API calls: thinking mode disabled."""
JUDGE_TEMPERATURE = 0.0
JUDGE_TIMEOUT_S = 90.0
JUDGE_MAX_RETRIES = 2
_JSON_SYSTEM = (
    "Return only a valid JSON object matching this exact schema: "
    '{"verdicts": [{"sentence": integer, "reason": string, "supported": boolean}]}. '
    "Include one entry per numbered sentence."
)
_VERDICTS_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sentence": {"type": "integer"},
                    "reason": {"type": "string"},
                    "supported": {"type": "boolean"},
                },
                "required": ["sentence", "reason", "supported"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}
ReasoningEffort = Literal["low", "medium", "high"]
JUDGE_REASONING_EFFORT: ReasoningEffort = "low"
"""Mistral Large 4 defaults to `high` when omitted (~6,400 completion tokens per call in the
2026-11-28 baseline run); `low` limits reasoning tokens billed as output."""


def prompt_sha256(path: Path = PROMPT_PATH) -> str:
    """SHA-256 hex digest of the faithfulness judge prompt template for provenance."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


Verdict = Literal["supported", "unsupported", "unjudged"]
"""`unjudged`: the judge returned no verdict for the sentence (excluded from the score)."""


@dataclass(frozen=True)
class SentenceVerdict:
    sentence: AnswerSentence
    verdict: Verdict
    reason: str = ""


@dataclass(frozen=True)
class JudgedAnswer:
    verdicts: list[SentenceVerdict]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    prompt_version: str = ""

    @property
    def unsupported(self) -> list[SentenceVerdict]:
        return [v for v in self.verdicts if v.verdict == "unsupported"]

    @property
    def score(self) -> float | None:
        """Share of judged sentences that are supported; None when none was judged."""
        judged = [v for v in self.verdicts if v.verdict != "unjudged"]
        if not judged:
            return None
        return sum(v.verdict == "supported" for v in judged) / len(judged)


class Judge(Protocol):
    def judge(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> JudgedAnswer: ...


def citable_texts(
    chunks: Sequence[RetrievedChunk],
    rules: Sequence[RuleRow],
    lang: Literal["fr", "en"] = "fr",
    tool_facts: Sequence[ToolFact] = (),
) -> dict[str, str]:
    """Source id -> the text a sentence citing it may rely on (as shown to the answer model:
    titles carry figures too, e.g. the agreement's date, chunk text is sliced to `EXCERPT_CHARS`,
    rules use the answer language, and quarantined tool facts use `tool:{fact.id}`)."""
    texts = {c.id: f"{c.title}\n{c.text[:EXCERPT_CHARS]}" for c in chunks}
    texts |= {r.ref: r.text(lang) for r in rules}
    texts |= {f"tool:{f.id}": f.render() for f in tool_facts}
    return texts


def render_prompt(
    question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
) -> str:
    """Sources cited by at least one sentence, labelled S1..Sn in order of first citation.
    Only `claim` sentences are numbered and sent to the judge (`gap`/`clarify` sentences are
    excluded — they are marked `unjudged` by `to_judged` and never scored); an id missing from
    `sources` is not listed (the sentence then cites nothing the judge can read)."""
    labels: dict[str, str] = {}
    for sentence in sentences:
        for source_id in sentence.chunk_ids:
            if source_id in sources and source_id not in labels:
                labels[source_id] = f"S{len(labels) + 1}"
    listed = "\n\n".join(f"{label}\n{sources[i]}" for i, label in labels.items())
    numbered = "\n".join(
        f"{n}. [{', '.join(labels[i] for i in s.chunk_ids if i in labels) or 'none'}] {s.text}"
        for n, s in enumerate((s for s in sentences if s.role == "claim"), start=1)
    )
    return PROMPT_PATH.read_text(encoding="utf-8").format(
        question=question, sources=listed, sentences=numbered
    )


class _Verdict(BaseModel):
    sentence: int = Field(description="Number of the sentence, as given.")
    reason: str = Field(description="One short sentence: what the sources say, or what is missing.")
    supported: bool = Field(description="True only if the cited sources state the whole sentence.")


class StructuredVerdicts(BaseModel):
    """One verdict per answer sentence."""

    verdicts: list[_Verdict]


def to_judged(
    structured: StructuredVerdicts | None, sentences: Sequence[AnswerSentence]
) -> list[SentenceVerdict]:
    """Verdicts in sentence order. A sentence the model skipped (or numbered out of range) is
    `unjudged`; when the model judges a sentence twice, the first verdict counts. Non-`claim`
    sentences (`gap`/`clarify`) are always `unjudged`: they are never sent to the judge, so the
    score reflects legal claims only."""
    by_number: dict[int, _Verdict] = {}
    for given in structured.verdicts if structured else []:
        by_number.setdefault(given.sentence, given)
    result = []
    n = 0
    for sentence in sentences:
        if sentence.role != "claim":
            result.append(SentenceVerdict(sentence, "unjudged"))
            continue
        n += 1
        v = by_number.get(n)
        if v is None:
            result.append(SentenceVerdict(sentence, "unjudged"))
        else:
            result.append(
                SentenceVerdict(sentence, "supported" if v.supported else "unsupported", v.reason)
            )
    return result


class MistralJudge:
    def __init__(
        self,
        api_key: str,
        model: str = JUDGE_MODEL,
        reasoning_effort: ReasoningEffort = JUDGE_REASONING_EFFORT,
        temperature: float = JUDGE_TEMPERATURE,
        timeout_s: float = JUDGE_TIMEOUT_S,
        max_retries: int = JUDGE_MAX_RETRIES,
    ) -> None:
        from langchain_mistralai import ChatMistralAI

        chat = ChatMistralAI(
            model=model,
            api_key=api_key,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            timeout=timeout_s,
            max_retries=max_retries,
        )
        self.provider = "mistral"
        self.model = model
        self.temperature = temperature
        self.reasoning_effort: ReasoningEffort | None = reasoning_effort
        self._structured = chat.with_structured_output(
            StructuredVerdicts, method="json_schema", include_raw=True
        )

    def judge(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> JudgedAnswer:
        if not sentences:
            return JudgedAnswer([], model=self.model, prompt_version=PROMPT_VERSION)
        result = self._structured.invoke(render_prompt(question, sentences, sources))
        parsed = result.get("parsed") if isinstance(result, dict) else None
        raw = result.get("raw") if isinstance(result, dict) else None
        usage = getattr(raw, "usage_metadata", None) or {}
        return JudgedAnswer(
            to_judged(parsed if isinstance(parsed, StructuredVerdicts) else None, sentences),
            prompt_tokens=int(usage.get("input_tokens", 0)),
            completion_tokens=int(usage.get("output_tokens", 0)),
            model=self.model,
            prompt_version=PROMPT_VERSION,
        )


class DeepSeekJudge:
    """Default LLM judge over the DeepSeek direct API (`httpx2`), model `deepseek-flash`
    (DeepSeek-V4.1-Flash) by default: temperature 0, `response_format` json_object, tight
    `max_tokens` (512), and thinking mode EXPLICITLY disabled via
    `"thinking": {"type": "disabled"}`. Selected by
    `rag.entailment.default_judge()` whenever `DEEPSEEK_API_KEY` is set."""

    def __init__(
        self,
        api_key: str,
        model: str = DEEPSEEK_JUDGE_MODEL,
        temperature: float = JUDGE_TEMPERATURE,
        base_url: str = DEEPSEEK_BASE_URL,
        max_tokens: int = DEEPSEEK_JUDGE_MAX_TOKENS,
        client: Any = None,
        max_retries: int = JUDGE_MAX_RETRIES,
        timeout_s: float = JUDGE_TIMEOUT_S,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        import httpx2

        self.provider = "deepseek"
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.reasoning_effort: ReasoningEffort | None = None
        self._max_retries = max_retries
        self._sleep = sleep
        self._jitter = jitter or (lambda d: random.uniform(d * 0.5, d))
        self._client = client or httpx2.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )

    def judge(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> JudgedAnswer:
        if not sentences:
            return JudgedAnswer([], model=self.model, prompt_version=PROMPT_VERSION)
        body = post_chat(
            self._client,
            {
                "model": self.model,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "response_format": {"type": "json_object"},
                "thinking": _THINKING_DISABLED,
                "messages": [
                    {"role": "system", "content": _JSON_SYSTEM},
                    {"role": "user", "content": render_prompt(question, sentences, sources)},
                ],
            },
            max_retries=self._max_retries,
            sleep=self._sleep,
            jitter=self._jitter,
        )
        raw_usage = body.get("usage") or {}
        prompt_tokens = int(raw_usage.get("prompt_tokens", 0))
        completion_tokens = int(raw_usage.get("completion_tokens", 0))
        content = ""
        choices = body.get("choices") or []
        if choices:
            content = str((choices[0].get("message") or {}).get("content") or "").strip()
        parsed = _parse_verdicts_json(content)
        return JudgedAnswer(
            to_judged(parsed, sentences),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self.model,
            prompt_version=PROMPT_VERSION,
        )


def _parse_verdicts_json(content: str) -> StructuredVerdicts | None:
    cleaned = content.strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            cleaned = "\n".join(lines[1:-1]).strip()
    try:
        return StructuredVerdicts.model_validate_json(cleaned)
    except ValidationError:
        return None


class GeminiJudge:
    """Neutral third-family eval judge over Google Gemini's OpenAI-compatible API (`httpx2`).

    Uses a separate provider family from both Mistral and DeepSeek so head-to-head evals between
    Mistral and DeepSeek answer models carry no same-family self-preference bias. Requires
    `GEMINI_API_KEY`. Defaults to `gemini-3.8-flash` at `reasoning_effort="low"` (Gemini 3.8/4
    default to `high` when omitted and bill thinking tokens as output).
    """

    def __init__(
        self,
        api_key: str,
        model: str = GEMINI_JUDGE_MODEL,
        reasoning_effort: ReasoningEffort = JUDGE_REASONING_EFFORT,
        temperature: float = JUDGE_TEMPERATURE,
        base_url: str = GEMINI_BASE_URL,
        client: Any = None,
        max_retries: int = JUDGE_MAX_RETRIES,
        timeout_s: float = JUDGE_TIMEOUT_S,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        import httpx2

        self.provider = "gemini"
        self.model = model
        self.temperature = temperature
        self.reasoning_effort: ReasoningEffort | None = reasoning_effort
        self._max_retries = max_retries
        self._sleep = sleep
        self._jitter = jitter or (lambda d: random.uniform(d * 0.5, d))
        self._client = client or httpx2.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
        )

    def judge(
        self, question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
    ) -> JudgedAnswer:
        if not sentences:
            return JudgedAnswer([], model=self.model, prompt_version=PROMPT_VERSION)
        body = post_chat(
            self._client,
            {
                "model": self.model,
                "temperature": self.temperature,
                "reasoning_effort": self.reasoning_effort,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "structured_verdicts",
                        "strict": True,
                        "schema": _VERDICTS_JSON_SCHEMA,
                    },
                },
                "messages": [
                    {"role": "system", "content": _JSON_SYSTEM},
                    {"role": "user", "content": render_prompt(question, sentences, sources)},
                ],
            },
            max_retries=self._max_retries,
            sleep=self._sleep,
            jitter=self._jitter,
        )
        raw_usage = body.get("usage") or {}
        prompt_tokens = int(raw_usage.get("prompt_tokens", 0))
        completion_tokens = int(raw_usage.get("completion_tokens", 0))
        content = ""
        choices = body.get("choices") or []
        if choices:
            content = str((choices[0].get("message") or {}).get("content") or "").strip()
        parsed = _parse_verdicts_json(content)
        return JudgedAnswer(
            to_judged(parsed, sentences),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self.model,
            prompt_version=PROMPT_VERSION,
        )
