"""The `answer` step: a structured answer from retrieved chunks and rules (`prompts/`).

The model is behind `Answerer`, so the graph is tested with a fake. `MistralAnswerer` uses
`langchain_mistralai.ChatMistralAI.with_structured_output` (`json_schema` mode: with
function calling the model returned sentences as `[text, "[id]"]` lists that fail the schema,
21 of 24 answer items on golden v1, 2026-11-27) with the pinned
model `zai-glm-5-3` (EU-hosted, D-035; reasoning effort `low`).
"""

import hashlib
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from rag.citations import AnswerSentence, figures
from rag.precedence import PrecedenceDecision
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow
from tools.runtime import ToolFact

MISSING_CONTEXT_KEYS: tuple[str, ...] = ("nationality", "permit_type", "city")
"""The context variables the UI can collect inline and re-run the query with."""

PROMPT_VERSION = "answer"
"""Active answer prompt (`prompts/answer.md`); the version string is recorded in eval reports.
History: v1..v10 were iterated during the 2026-11-27..29 evals (labelled sources, rules as R*,
conversational history block, Socratic follow-up, vague-renewal handling); the consolidated
active prompt is the v10 content."""
PROMPT_PATH = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
ANSWER_MODEL = "zai-glm-5-3"
MODEL_DEFAULT_REASONING_EFFORT: dict[str, str] = {"zai-glm-5-3": "low"}
"""Per-model default reasoning effort (D-035); models absent here never send the parameter."""
ANSWER_TIMEOUT_S = 60.0
ANSWER_MAX_RETRIES = 2
DEEPSEEK_MODEL = "deepseek-flash"
"""Active direct-API model, per the live `GET https://api.deepseek.com/models` listing
(checked 2026-12-08): only `deepseek-flash` (DeepSeek-V4.1-Flash) and `deepseek-v4-pro`
remain — the `deepseek-chat` / `deepseek-reasoner` aliases are retired and must never be
used."""
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_DELAY_S = 30.0


def prompt_sha256(path: Path = PROMPT_PATH) -> str:
    """SHA-256 hex digest of the answer prompt template for evaluation provenance."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


_JSON_SYSTEM = (
    "Return a JSON object matching this exact structure and nothing else:\n"
    '{"declined": false, "sentences": [{"text": "One sentence.", "source_ids": ["S1"], '
    '"section": null, "style": "prose"}], "follow_ups": ["Short follow-up question?"], '
    '"missing_context": []}\n'
    'When declining, return: {"declined": true, "sentences": [], "follow_ups": [], '
    '"missing_context": []}\n'
    '"missing_context" lists the context variables the answer needed but the user did not '
    'state, using only the values "nationality", "permit_type", "city".'
)
EXCERPT_CHARS = 2500
"""Aligned with `ingestion.chunker.MAX_CHUNK_CHARS` so the answer model and verifiers see the
exact same chunk text without tail truncation skew."""
LANG_NAMES = {"fr": "French", "en": "English"}

PRECEDENCE_INSTRUCTIONS = {
    "agreement": (
        "The question is about an Algerian national. The Franco-Algerian agreement of 27 December "
        "1968 governs residence rights: base the answer on the agreement, and open sentence 1 "
        "by citing the specific operative agreement article the answer rests on (for example "
        "Article 7, Article 7 bis, or the Protocole), never a court decision that merely "
        "recites the agreement's exclusivity. A court decision, when provided, may support a "
        "point but never leads: always cite the agreement article before the court decision. "
        "Name only the sources you cite. Do not "
        "apply a CESEDA residence rule to an Algerian national. Only when the question asks "
        "about a CESEDA permit category with no treaty equivalent (such as passeport talent, "
        "RECE or carte bleue européenne) say so by restating the certificates the agreement "
        "provides (citing the source that lists them) and naming the requested permit as not "
        "among them. NEVER treat a change of status (changement de statut) into a certificate "
        "the agreement provides (such as salarié under Article 7) as an absent permit, and "
        "never recite unrelated Article 7 / 7 bis categories when the question is about one "
        "status change. When a court decision confirms that a CESEDA permit does not apply, "
        "still open sentence 1 by citing the governing agreement article itself first, and "
        "cite the court decision only after it as supporting authority."
    ),
    "algerian_procedure": (
        "The question is about an Algerian national and about procedure (where, how, documents, "
        "fees). The general procedure sources apply; the certificate itself is set by the "
        "Franco-Algerian agreement."
    ),
    "tunisian_agreement": (
        "The question is about a Tunisian national. The Franco-Tunisian agreement of 17 March "
        "1988 (as amended) governs the residence and work rules it covers, while the general "
        "CESEDA rules apply to points not covered by the agreement. When the agreement covers "
        "the provision asked about, open sentence 1 by citing the specific operative agreement "
        "article first; when CESEDA governs instead, open sentence 1 by citing the governing "
        "CESEDA or Service-Public source first. Court decisions never lead sentence 1 ahead of "
        "the operative text. Base the answer on the "
        "agreement where it applies and state clearly which text governs. Name only the sources "
        "you cite. Examine the bilateral agreement excerpts — including its residual "
        "non-impediment clause (article 11) — and the CESEDA/Service-Public excerpts "
        "side-by-side, and open with whichever text governs the user's case."
    ),
    "moroccan_agreement": (
        "The question is about a Moroccan national. The Franco-Moroccan agreement of 9 October "
        "1987 governs the residence and employment rules it covers (such as salaried work and "
        "the 10-year residence card after 3 years under Article 3), while the general CESEDA "
        "rules apply to points not covered by the agreement (Article 9). When the agreement "
        "covers the provision asked about, open sentence 1 by citing the specific operative "
        "agreement article first; when CESEDA governs instead, open sentence 1 by citing the "
        "governing CESEDA or Service-Public source first. Court decisions never lead sentence 1 "
        "ahead of the operative text. Base the answer on the "
        "agreement where it applies and state clearly when CESEDA governs instead. Name only the "
        "sources you cite. Examine the bilateral agreement excerpts — including its residual "
        "non-impediment clause (article 9) — and the CESEDA/Service-Public excerpts "
        "side-by-side, and open with whichever text governs the user's case."
    ),
    "treaty_procedure": (
        "The question is about procedure (where, how, documents, fees) under a bilateral "
        "agreement regime. General procedure sources apply alongside the applicable bilateral "
        "agreement."
    ),
    "eu_free_movement": (
        "The question is about an EU/EEA/Swiss citizen. EU free-movement rules govern "
        "residence and work rights: base the answer on the EU/EEA free-movement sources and "
        "state that the CESEDA permits for non-EU nationals do not apply to them. Name only "
        "the sources you cite."
    ),
    "eu_procedure": (
        "The question is about an EU/EEA/Swiss citizen and about procedure (where, how, "
        "documents, fees). General procedure sources apply; residence and work rights are "
        "set by EU free-movement rules, not by the CESEDA permits for non-EU nationals. "
        "Name only the sources you cite."
    ),
    "unindexed_agreement": (
        "The question is about a national of a country with which France has a bilateral "
        "residence/work agreement that is not indexed in the provided sources. State in one "
        "sentence, citing nothing from it, that a bilateral agreement exists between France "
        "and that country and is not part of PermiPath's indexed sources, so the answer "
        "applies the general CESEDA rules of the cited sources without checking the "
        "agreement. Never state, summarise or invent any clause, condition, figure or "
        "deadline of the unindexed agreement."
    ),
    "general": "",
}


def _precedence_instruction(decision: PrecedenceDecision) -> str:
    if decision.regime_id == "eu_eea_swiss":
        if decision.topic == "procedure":
            return PRECEDENCE_INSTRUCTIONS["eu_procedure"]
        return PRECEDENCE_INSTRUCTIONS["eu_free_movement"]
    if decision.unindexed_agreement:
        # General CESEDA regime + a non-indexed Franco-bilateral agreement (D-033): the
        # caveat is the precedence instruction; the cited sources still govern.
        return PRECEDENCE_INSTRUCTIONS["unindexed_agreement"]
    if decision.topic == "procedure":
        if decision.regime_id == "algerian_1968":
            return PRECEDENCE_INSTRUCTIONS["algerian_procedure"]
        if decision.regime_id:
            return PRECEDENCE_INSTRUCTIONS["treaty_procedure"]
        return PRECEDENCE_INSTRUCTIONS["general"]
    if decision.governing == "agreement":
        if decision.regime_id == "tunisian_1988":
            return PRECEDENCE_INSTRUCTIONS["tunisian_agreement"]
        if decision.regime_id == "moroccan_1987":
            return PRECEDENCE_INSTRUCTIONS["moroccan_agreement"]
        return PRECEDENCE_INSTRUCTIONS["agreement"]
    return PRECEDENCE_INSTRUCTIONS["general"]


class _Sentence(BaseModel):
    text: str = Field(description="One sentence of the answer.")
    source_ids: list[str] = Field(
        description='Labels of the sources that support the sentence, e.g. "S1".'
    )
    section: str | None = Field(
        default=None,
        description="Optional short section heading (2-5 words) grouping related sentences.",
    )
    style: Literal["prose", "bullet"] = Field(
        default="prose",
        description='"bullet" for checklist/document/condition items, "prose" for narrative text.',
    )


class StructuredAnswer(BaseModel):
    """Answer to the user's question, built only from the provided sources."""

    declined: bool = Field(description="True when the sources do not answer the question.")
    sentences: list[_Sentence] = Field(default_factory=list)
    follow_ups: list[str] = Field(
        default_factory=list,
        description="Up to 3 short, figure-free follow-up questions in the answer language.",
    )
    missing_context: list[Literal["nationality", "permit_type", "city"]] = Field(
        default_factory=list,
        description=(
            "Context variables this answer needed to be precise but the user did not state "
            "in the question or history; empty when nothing decisive is missing."
        ),
    )


@dataclass(frozen=True)
class DraftAnswer:
    declined: bool
    sentences: list[AnswerSentence]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    prompt: str = ""
    """The rendered prompt; recorded by tracing only in `full` mode (D-021)."""
    prompt_version: str = ""
    follow_ups: tuple[str, ...] = ()
    missing_context: tuple[str, ...] = ()
    """Context variables the model says the answer needed; the graph filters them against the
    state (an explicit request field or an extraction always wins)."""


class Answerer(Protocol):
    def answer(
        self,
        question: str,
        lang: Literal["fr", "en"],
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[ToolFact] = (),
    ) -> DraftAnswer: ...


def _escape_xml(text: str) -> str:
    """Escape XML delimiters in untrusted data so it cannot break out of prompt tags."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_messages(
    question: str,
    lang: Literal["fr", "en"],
    chunks: Sequence[RetrievedChunk],
    decision: PrecedenceDecision,
    rules: Sequence[RuleRow] = (),
    history: Sequence[tuple[str, str]] = (),
    tool_facts: Sequence[ToolFact] = (),
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` with instructions separated from XML-delimited
    untrusted data (`<conversation_history>`, `<user_question>`, `<verified_rules>`,
    `<verified_tool_facts>`, `<retrieved_sources>`)."""
    system = (
        PROMPT_PATH.read_text(encoding="utf-8")
        .format(
            lang_name=LANG_NAMES[lang],
            precedence_instruction=_precedence_instruction(decision),
        )
        .strip()
    )
    sources = "\n\n".join(
        f"{label(i)} {_escape_xml(c.title)}\n{_escape_xml(c.text[:EXCERPT_CHARS])}"
        for i, c in enumerate(chunks)
    )
    parts: list[str] = []
    if history:
        turns = "\n".join(
            f"<turn>\n<q>{_escape_xml(q[:400])}</q>\n<a>{_escape_xml(a[:600])}</a>\n</turn>"
            for q, a in history[-4:]
        )
        parts.append(f"<conversation_history>\n{turns}\n</conversation_history>")
    parts.append(f"<user_question>\n{_escape_xml(question)}\n</user_question>")
    if rules:
        listed = "\n\n".join(
            f"{rule_label(i)} {_escape_xml(r.text(lang))}" for i, r in enumerate(rules)
        )
        parts.append(f"<verified_rules>\n{listed}\n</verified_rules>")
    if tool_facts:
        listed_tools = "\n\n".join(
            f"{tool_label(i)} {_escape_xml(f.render())}" for i, f in enumerate(tool_facts)
        )
        parts.append(f"<verified_tool_facts>\n{listed_tools}\n</verified_tool_facts>")
    parts.append(f"<retrieved_sources>\n{sources}\n</retrieved_sources>")
    return system, "\n\n".join(parts)


def render_prompt(
    question: str,
    lang: Literal["fr", "en"],
    chunks: Sequence[RetrievedChunk],
    decision: PrecedenceDecision,
    rules: Sequence[RuleRow] = (),
    history: Sequence[tuple[str, str]] = (),
    tool_facts: Sequence[ToolFact] = (),
) -> str:
    """Combined system + user prompt text (for inspection and full-mode tracing)."""
    system, user = render_messages(question, lang, chunks, decision, rules, history, tool_facts)
    return f"{system}\n\n{user}"


def label(index: int) -> str:
    return f"S{index + 1}"


def rule_label(index: int) -> str:
    return f"R{index + 1}"


def tool_label(index: int) -> str:
    return f"T{index + 1}"


def _clean_section(section: str | None) -> str | None:
    if not section:
        return None
    cleaned = " ".join(section.strip().split())
    if not cleaned or len(cleaned) > 80:
        return None
    # Strip any section heading containing unverified figures (rule 6), French number
    # words included ("douze mois" is a figure on the sentence side too).
    if figures(cleaned, number_words=True):
        return None
    return cleaned


def sanitise_follow_ups(items: Sequence[str]) -> tuple[str, ...]:
    """Keep up to 3 concise, figure-free follow-up questions (AGENTS.md, rule 6)."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in items:
        cleaned = " ".join(raw.strip().split())
        if len(cleaned) < 8 or len(cleaned) > 160:
            continue
        if figures(cleaned, number_words=True):
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        kept.append(cleaned)
        if len(kept) == 3:
            break
    return tuple(kept)


_INLINE_LABELS_RE = re.compile(r"\s*[\(\[]\s*[SRT]\d+(?:\s*[,;/]\s*[SRT]\d+)*\s*[\)\]]")


def _strip_inline_labels(text: str) -> str:
    """Remove parenthetical/bracketed prompt labels (`(S1)`, `[S1, R2]`) models occasionally
    echo inside `sentence.text` alongside `source_ids`, so raw labels never appear in UI text
    and label digits (`S4`) never trip the figure check in `rag.citations`."""
    cleaned = _INLINE_LABELS_RE.sub("", text)
    cleaned = re.sub(r"\s+([.,])", r"\1", cleaned)
    return re.sub(r" {2,}", " ", cleaned).strip()


def to_draft(
    structured: StructuredAnswer,
    usage: dict[str, Any] | None = None,
    chunks: Sequence[RetrievedChunk] = (),
    rules: Sequence[RuleRow] = (),
    tool_facts: Sequence[ToolFact] = (),
) -> DraftAnswer:
    """Maps source labels back to chunk ids. An unknown label is kept as is, so the citation
    checker removes the sentence."""
    usage = usage or {}
    ids = {label(i): c.id for i, c in enumerate(chunks)}
    ids |= {rule_label(i): r.ref for i, r in enumerate(rules)}
    ids |= {tool_label(i): f"tool:{f.id}" for i, f in enumerate(tool_facts)}
    return DraftAnswer(
        declined=structured.declined,
        sentences=[
            AnswerSentence(
                _strip_inline_labels(s.text),
                tuple(ids.get(_clean_id(i), _clean_id(i)) for i in s.source_ids),
                section=_clean_section(s.section),
                style=s.style,
            )
            for s in structured.sentences
        ],
        prompt_tokens=int(usage.get("input_tokens", 0)),
        completion_tokens=int(usage.get("output_tokens", 0)),
        follow_ups=() if structured.declined else sanitise_follow_ups(structured.follow_ups),
        missing_context=() if structured.declined else tuple(structured.missing_context),
    )


def _clean_id(source_id: str) -> str:
    """Ids as shown in the prompt, without the square brackets models sometimes copy."""
    return source_id.strip().strip("[]").strip()


class MistralAnswerer:
    def __init__(
        self,
        api_key: str,
        model: str = ANSWER_MODEL,
        temperature: float = 0.0,
        timeout_s: float = ANSWER_TIMEOUT_S,
        max_retries: int = ANSWER_MAX_RETRIES,
        reasoning_effort: str | None = None,
    ) -> None:
        from langchain_mistralai import ChatMistralAI

        # `reasoning_effort` is only sent when the model has a default (or it is set
        # explicitly), so models without a default stay byte-identical.
        effective_reasoning = (
            reasoning_effort
            if reasoning_effort is not None
            else MODEL_DEFAULT_REASONING_EFFORT.get(model)
        )
        chat_kwargs: dict[str, Any] = {
            "model": model,
            "api_key": api_key,
            "temperature": temperature,
            "timeout": timeout_s,
            "max_retries": max_retries,
        }
        if effective_reasoning is not None:
            chat_kwargs["reasoning_effort"] = effective_reasoning
        chat = ChatMistralAI(**chat_kwargs)
        self.model = model
        self.temperature = temperature
        self.reasoning_effort = effective_reasoning
        self._structured = chat.with_structured_output(
            StructuredAnswer, method="json_schema", include_raw=True
        )

    def answer(
        self,
        question: str,
        lang: Literal["fr", "en"],
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[ToolFact] = (),
    ) -> DraftAnswer:
        system, user = render_messages(question, lang, chunks, decision, rules, history, tool_facts)
        prompt = f"{system}\n\n{user}"
        result = self._structured.invoke([("system", system), ("human", user)])
        parsed = result.get("parsed") if isinstance(result, dict) else None
        raw = result.get("raw") if isinstance(result, dict) else None
        usage = getattr(raw, "usage_metadata", None)
        if not isinstance(parsed, StructuredAnswer):
            # Unparseable output: treated as no supported sentence (the gate abstains).
            tokens = _tokens(usage)
            draft = DraftAnswer(
                declined=False,
                sentences=[],
                prompt_tokens=tokens["prompt_tokens"],
                completion_tokens=tokens["completion_tokens"],
            )
        else:
            draft = to_draft(parsed, usage, chunks, rules, tool_facts)
        return replace(draft, model=self.model, prompt=prompt, prompt_version=PROMPT_VERSION)


def _tokens(usage: dict[str, Any] | None) -> dict[str, int]:
    usage = usage or {}
    return {
        "prompt_tokens": int(usage.get("input_tokens", 0)),
        "completion_tokens": int(usage.get("output_tokens", 0)),
    }


class DeepSeekAnswerer:
    """OpenAI-compatible DeepSeek answerer for evaluation comparisons (`httpx2`, D-010)."""

    def __init__(
        self,
        api_key: str,
        model: str = DEEPSEEK_MODEL,
        temperature: float = 0.0,
        base_url: str = DEEPSEEK_BASE_URL,
        client: Any = None,
        max_retries: int = ANSWER_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        import httpx2

        self.model = model
        self.temperature = temperature
        self._max_retries = max_retries
        self._sleep = sleep
        self._jitter = jitter or (lambda d: random.uniform(d * 0.5, d))
        self._client = client or httpx2.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=120.0,
        )

    def _post_chat(self, payload: dict[str, Any]) -> Any:
        import httpx2

        response: Any = None
        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.post("/chat/completions", json=payload)
            except (httpx2.TimeoutException, httpx2.TransportError):
                if attempt >= self._max_retries:
                    raise
                self._sleep(min(self._jitter(float(2**attempt)), _MAX_RETRY_DELAY_S))
                continue
            if response.status_code not in _RETRY_STATUSES or attempt >= self._max_retries:
                break
            retry_after = response.headers.get("Retry-After", "")
            delay = (
                min(float(retry_after), _MAX_RETRY_DELAY_S)
                if retry_after.isdigit()
                else min(self._jitter(float(2**attempt)), _MAX_RETRY_DELAY_S)
            )
            self._sleep(delay)
        response.raise_for_status()
        return response.json()

    def answer(
        self,
        question: str,
        lang: Literal["fr", "en"],
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[ToolFact] = (),
    ) -> DraftAnswer:
        system, user = render_messages(question, lang, chunks, decision, rules, history, tool_facts)
        prompt = f"{system}\n\n{user}"
        body = self._post_chat(
            {
                "model": self.model,
                "temperature": self.temperature,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": f"{system}\n\n{_JSON_SYSTEM}"},
                    {"role": "user", "content": user},
                ],
            }
        )
        raw_usage = body.get("usage") or {}
        usage = {
            "input_tokens": int(raw_usage.get("prompt_tokens", 0)),
            "output_tokens": int(raw_usage.get("completion_tokens", 0)),
        }
        content = ""
        choices = body.get("choices") or []
        if choices:
            content = str((choices[0].get("message") or {}).get("content") or "").strip()
        try:
            parsed = StructuredAnswer.model_validate_json(content) if content else None
        except ValidationError:
            parsed = None
        if parsed is None:
            draft = DraftAnswer(
                declined=False,
                sentences=[],
                prompt_tokens=usage["input_tokens"],
                completion_tokens=usage["output_tokens"],
            )
        else:
            draft = to_draft(parsed, usage, chunks, rules, tool_facts)
        return replace(draft, model=self.model, prompt=prompt, prompt_version=PROMPT_VERSION)
