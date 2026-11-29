"""Faithfulness judge: is each answer sentence supported by the sources it cites? (D-025)

The citation checker (`rag.citations`) verifies that a sentence cites retrieved sources and that
its figures appear in them. It cannot tell whether a figure is attached to the right quantity
("exempt below 4,50 €" read as "minimum of 4,50 €"), nor catch a claim without figures that the
source contradicts. The judge reads each sentence with the text of the sources it cites and
returns `supported` or `unsupported`, with a reason.

The model is behind `Judge`, so callers are tested with a fake. `MistralJudge` uses
`ChatMistralAI.with_structured_output` (`json_schema`) with the pinned model
`mistral-large-4-0` (Mistral Large 4, GA; docs.mistral.ai/models/mistral-large-4-0, read
2026-11-28): a different, larger model than the answer model, to limit self-preference.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from rag.citations import AnswerSentence
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow

PROMPT_VERSION = "faithfulness.v1"
"""Prompt history: v1 first version (2026-11-28)."""
PROMPT_PATH = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
JUDGE_MODEL = "mistral-large-4-0"
ReasoningEffort = Literal["low", "medium", "high"]
JUDGE_REASONING_EFFORT: ReasoningEffort = "low"
"""Mistral Large 4 defaults to `high` when omitted (~6,400 completion tokens per call in the
2026-11-28 baseline run); `low` limits reasoning tokens billed as output."""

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
) -> dict[str, str]:
    """Source id -> the text a sentence citing it may rely on (as shown to the answer model:
    titles carry figures too, e.g. the agreement's date, and rules use the answer language)."""
    texts = {c.id: f"{c.title}\n{c.text}" for c in chunks}
    texts |= {r.ref: r.text(lang) for r in rules}
    return texts


def render_prompt(
    question: str, sentences: Sequence[AnswerSentence], sources: Mapping[str, str]
) -> str:
    """Sources cited by at least one sentence, labelled S1..Sn in order of first citation;
    sentences numbered from 1 with the labels they cite. An id missing from `sources` is not
    listed (the sentence then cites nothing the judge can read)."""
    labels: dict[str, str] = {}
    for sentence in sentences:
        for source_id in sentence.chunk_ids:
            if source_id in sources and source_id not in labels:
                labels[source_id] = f"S{len(labels) + 1}"
    listed = "\n\n".join(f"{label}\n{sources[i]}" for i, label in labels.items())
    numbered = "\n".join(
        f"{n}. [{', '.join(labels[i] for i in s.chunk_ids if i in labels) or 'none'}] {s.text}"
        for n, s in enumerate(sentences, start=1)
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
    `unjudged`; when the model judges a sentence twice, the first verdict counts."""
    by_number: dict[int, _Verdict] = {}
    for given in structured.verdicts if structured else []:
        by_number.setdefault(given.sentence, given)
    result = []
    for n, sentence in enumerate(sentences, start=1):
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
    ) -> None:
        from langchain_mistralai import ChatMistralAI

        chat = ChatMistralAI(
            model=model,
            api_key=api_key,
            temperature=0.0,
            reasoning_effort=reasoning_effort,
        )
        self.model = model
        self.reasoning_effort = reasoning_effort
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
