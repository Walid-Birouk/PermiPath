"""The `answer` step: a structured answer from retrieved chunks and rules (`prompts/`).

The model is behind `Answerer`, so the graph is tested with a fake. `MistralAnswerer` uses
`langchain_mistralai.ChatMistralAI.with_structured_output` (`json_schema` mode: with
function calling the model returned sentences as `[text, "[id]"]` lists that fail the schema,
21 of 24 answer items on golden v1, 2026-11-27) with the pinned
model `mistral-5-flash` (reasoning effort `low`).
"""

import hashlib
import random
import re
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from rag._http import post_chat
from rag.citations import AnswerSentence, _pool_figures, figures
from rag.dossier import Dossier
from rag.precedence import PrecedenceDecision
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow
from tools.runtime import ToolFact

MISSING_CONTEXT_KEYS: tuple[str, ...] = ("nationality", "permit_type", "stage", "city")
"""The context variables the UI can collect inline and re-run the query with."""

PROMPT_VERSION = "answer"
"""Active answer prompt (`prompts/answer.md`); the version string is recorded in eval reports.
History: v1..v10 were iterated during the 2026-11-27..29 evals (labelled sources, rules as R*,
conversational history block, Socratic follow-up, vague-renewal handling); the consolidated
active prompt is the v10 content."""
PROMPT_PATH = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
ANSWER_MODEL = "mistral-5-flash"
MODEL_DEFAULT_REASONING_EFFORT: dict[str, str] = {
    "zai-glm-5-3": "low",
    "mistral-large-4-0": "low",
    "mistral-5-flash": "low",
}
"""Per-model default reasoning effort (D-035); models absent here never send the parameter."""
ANSWER_TIMEOUT_S = 60.0
ANSWER_MAX_RETRIES = 2
DEEPSEEK_MODEL = "deepseek-flash"
"""Active direct-API model alias (`DeepSeek-V4.1-Flash-1214` checkpoint as of Dec 2026).
Only `deepseek-flash` and `deepseek-v4-pro` remain active on the DeepSeek API; the retired
`deepseek-chat` / `deepseek-reasoner` aliases must never be used."""
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
_THINKING_DISABLED: dict[str, Any] = {"type": "disabled"}
"""Top-level `thinking` payload sent on DeepSeek direct-API calls: thinking mode disabled."""


def prompt_sha256(path: Path = PROMPT_PATH) -> str:
    """SHA-256 hex digest of the answer prompt template for evaluation provenance."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


_JSON_SYSTEM = (
    "Return a JSON object matching this exact structure and nothing else:\n"
    '{"plan": "2-3 short lines: the exact question, Turn 1 vs follow-up, which S/R/T facts '
    "answer this turn, what the history already established, any gap or missing detail. "
    'Never shown to the user.", "declined": false, '
    '"summary": "Warm, approachable plain-language summary (2-4 short sentences, using \\n\\n '
    "between paragraphs when helpful to separate the takeaway from key conditions or next steps; "
    'null when declined).", "sentences": [{"text": "One sentence.", '
    '"source_ids": ["S1"], "section": null, "style": "prose", "role": "claim"}], '
    '"follow_ups": ["Short follow-up question?"], "missing_context": []}\n'
    '"role" is "claim" (default) for sourced statements, "gap" ONLY when a core point the user '
    'explicitly asked about is missing from the sources (omit "gap" whenever the sources answer '
    "what was asked; never volunteer gaps for unasked filing steps, checklists or delays), or "
    '"clarify" for at most one short question asking for a concrete missing detail (e.g. the '
    'exact job title); "gap" and "clarify" sentences MUST use "source_ids": [] and MUST NOT '
    "contain any figure (a figure drops them).\n"
    '"style" is "prose" for explanations, online filing steps and general conditions '
    '(1 to 3 sentences per section), or "bullet" only for compact grouped lists '
    "(3 to 6 bullets per section, never 15+ single-item bullets): group related documents "
    "on one bullet (for example civil status and passport together) instead of one bullet "
    'per document, and never repeat a boilerplate prefix such as "Pièce à fournir:" on '
    'every bullet when the "section" heading already introduces the list. "section" '
    "headings are short, descriptive and figure-free (no digits or number words); "
    'distinct permits or paths go under distinct "section" headings.\n'
    'When declining, return: {"declined": true, "sentences": [], "follow_ups": [], '
    '"missing_context": []}\n'
    '"missing_context" lists the context variables the answer needed but the user did not '
    'state, using only the values "nationality", "permit_type", "stage", "city".'
)
EXCERPT_CHARS = 2500
"""Aligned with `ingestion.chunker.MAX_CHUNK_CHARS` so the answer model and verifiers see the
exact same chunk text without tail truncation skew."""
LANG_NAMES = {"fr": "French", "en": "English"}

HISTORY_TURNS_FULL = 4
"""Conversation turns rendered in the answer prompt when no dossier is populated."""
HISTORY_TURNS_WITH_DOSSIER = 3
"""Conversation turns rendered when a dossier IS populated: the `<dossier>` block already
carries the persistent user facts (nationality, regime, permit, stage, city), so only the
most recent turns are needed to resolve follow-up references (Priority 1 token saving)."""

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
    "general": "",
}

_FOLLOWUP_NOTE = (
    " This is a follow-up turn (`<conversation_history>` is present): answer the user's new "
    "question directly in sentence 1, and do not repeat the legal preamble already established "
    "in the conversation history."
)
"""Appended to precedence instructions on follow-up turns (and embedded in the agreement
follow-up variants): the governing-regime constraint stays, the Turn-1 operative-article
opener requirement is dropped."""

PRECEDENCE_FOLLOWUP_INSTRUCTIONS = {
    "agreement": (
        "The question is about an Algerian national. The Franco-Algerian agreement of 27 December "
        "1968 governs residence rights: base the answer on the agreement, stay within the "
        "agreement's regime, and never apply a CESEDA residence rule to an Algerian national. A "
        "court decision, when provided, may support a point but never leads: always cite the "
        "agreement article before the court decision. Name only the sources you cite. Only when "
        "the question asks about a CESEDA permit category with no treaty equivalent (such as "
        "passeport talent, RECE or carte bleue européenne) say so by restating the certificates "
        "the agreement provides (citing the source that lists them) and naming the requested "
        "permit as not among them. NEVER treat a change of status (changement de statut) into a "
        "certificate the agreement provides (such as salarié under Article 7) as an absent "
        "permit, and never recite unrelated Article 7 / 7 bis categories when the question is "
        "about one status change." + _FOLLOWUP_NOTE
    ),
    "tunisian_agreement": (
        "The question is about a Tunisian national. The Franco-Tunisian agreement of 17 March "
        "1988 (as amended) governs the residence and work rules it covers, while the general "
        "CESEDA rules apply to points not covered by the agreement. Base the answer on the "
        "agreement where it applies and state clearly which text governs. Court decisions never "
        "lead the answer ahead of the operative text. Name only the sources you cite."
        + _FOLLOWUP_NOTE
    ),
    "moroccan_agreement": (
        "The question is about a Moroccan national. The Franco-Moroccan agreement of 9 October "
        "1987 governs the residence and employment rules it covers (such as salaried work and "
        "the 10-year residence card after 3 years under Article 3), while the general CESEDA "
        "rules apply to points not covered by the agreement (Article 9). Base the answer on the "
        "agreement where it applies and state clearly when CESEDA governs instead. Court "
        "decisions never lead the answer ahead of the operative text. Name only the sources you "
        "cite." + _FOLLOWUP_NOTE
    ),
}
"""Follow-up variants of the bilateral-agreement instructions: identical regime constraint, but
no "open sentence 1 by citing the operative agreement article" requirement, so a follow-up
answers the new question directly instead of repeating the Turn-1 preamble."""


def _precedence_instruction(decision: PrecedenceDecision, has_history: bool = False) -> str:
    if decision.regime_id == "eu_eea_swiss":
        key = "eu_procedure" if decision.topic == "procedure" else "eu_free_movement"
    elif decision.topic == "procedure":
        if decision.regime_id == "algerian_1968":
            key = "algerian_procedure"
        elif decision.regime_id:
            key = "treaty_procedure"
        else:
            key = "general"
    elif decision.governing == "agreement":
        # D-033: a non-indexed Franco-bilateral agreement (decision.unindexed_agreement) adds
        # no prompt instruction — the caveat is a deterministic notice (guardrails/texts.yaml,
        # rag/graph.py), and a model sentence citing nothing would be dropped by the citation
        # gate.
        if decision.regime_id == "tunisian_1988":
            key = "tunisian_agreement"
        elif decision.regime_id == "moroccan_1987":
            key = "moroccan_agreement"
        else:
            key = "agreement"
    else:
        key = "general"
    instruction = PRECEDENCE_INSTRUCTIONS[key]
    if not has_history or not instruction:
        return instruction
    followup = PRECEDENCE_FOLLOWUP_INSTRUCTIONS.get(key)
    return followup if followup is not None else instruction + _FOLLOWUP_NOTE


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
    role: Literal["claim", "gap", "clarify"] = Field(
        default="claim",
        description=(
            '"claim" (default) for statements grounded in the cited sources; "gap" for at most '
            "one sentence stating what the retrieved sources do not cover — emit ONLY when a core "
            "point the user explicitly asked about is absent from the sources (omit on complete "
            'answers; never volunteer unasked filing steps or checklists); "clarify" for at most '
            "one short practical question asking for a concrete missing detail (e.g. the exact "
            'job title). "gap"/"clarify" sentences must have empty source_ids and contain no '
            "figure."
        ),
    )


class StructuredAnswer(BaseModel):
    """Answer to the user's question, built only from the provided sources."""

    plan: str = Field(
        default="",
        description=(
            "Hidden planning step, never shown to the user: 2-3 short lines identifying (a) the "
            "exact question asked, (b) whether this is Turn 1 (<conversation_history> absent) or "
            "a follow-up (<conversation_history> present), (c) which S/R/T facts answer THIS "
            "turn (practical essentials on Turn 1, strictly narrow scope on follow-ups), (d) "
            "what the history already established so it must not be repeated, (e) any concrete "
            "evidence gap or missing user detail (such as the exact job title)."
        ),
    )
    declined: bool = Field(description="True when the sources do not answer the question.")
    summary: str | None = Field(
        default=None,
        description=(
            "Warm, approachable plain-language summary (2 to 4 short sentences, using \n\n "
            "between short paragraphs when helpful to separate the direct takeaway from key "
            "conditions or next steps; framed as general information, never personal advice; "
            "every figure copied verbatim from cited sources; null when declined)."
        ),
    )
    sentences: list[_Sentence] = Field(default_factory=list)
    follow_ups: list[str] = Field(
        default_factory=list,
        description="Up to 3 short, figure-free follow-up questions in the answer language.",
    )
    missing_context: list[Literal["nationality", "permit_type", "stage", "city"]] = Field(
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
    summary: str | None = None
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
        dossier: Dossier | None = None,
        pack_chunk_ids: Collection[str] = (),
    ) -> DraftAnswer: ...


def _escape_xml(text: str) -> str:
    """Escape XML delimiters in untrusted data so it cannot break out of prompt tags."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _order_chunks_for_prompt(
    chunks: Sequence[RetrievedChunk], pack_chunk_ids: Collection[str] = ()
) -> list[RetrievedChunk]:
    """Deterministic prompt order: regime-pack chunks first, then the remaining hybrid
    chunks in their merged order, deduplicated by chunk id (a chunk merged from both the
    pack and hybrid retrieval is rendered exactly once, in the pack block). Pack-first keeps
    the user-prompt prefix stable across requests sharing a regime, so the provider's prefix
    cache hits on the regime pack (Priority 1). `to_draft` maps labels through the same
    order, so `S#` labels stay consistent between prompt and citation check."""
    seen: set[str] = set()
    deduped: list[RetrievedChunk] = []
    for c in chunks:
        if c.id not in seen:
            seen.add(c.id)
            deduped.append(c)
    if not pack_chunk_ids:
        return deduped
    by_id = {c.id: c for c in deduped}
    pack_ordered: list[RetrievedChunk] = []
    pack_seen: set[str] = set()
    for cid in pack_chunk_ids:
        if cid in by_id and cid not in pack_seen:
            pack_seen.add(cid)
            pack_ordered.append(by_id[cid])
    return pack_ordered + [c for c in deduped if c.id not in pack_seen]


def _render_dossier(dossier: Dossier) -> str:
    """Deterministic `key: value` summary of the persistent dossier (dataclass field order),
    byte-identical across requests carrying the same dossier."""
    return "\n".join(
        f"{f.name}: {getattr(dossier, f.name)}"
        for f in fields(dossier)
        if getattr(dossier, f.name) is not None and getattr(dossier, f.name) != ""
    )


def render_messages(
    question: str,
    lang: Literal["fr", "en"],
    chunks: Sequence[RetrievedChunk],
    decision: PrecedenceDecision,
    rules: Sequence[RuleRow] = (),
    history: Sequence[tuple[str, str]] = (),
    tool_facts: Sequence[ToolFact] = (),
    dossier: Dossier | None = None,
    pack_chunk_ids: Collection[str] = (),
) -> tuple[str, str]:
    """Return `(system_prompt, user_prompt)` with instructions separated from XML-delimited
    untrusted data. Block order in the user prompt is prefix-cache friendly: the static
    system instructions stay in the system message, then `<regime_pack>` (deterministic per
    regime), then the dynamic per-request blocks `<dossier>`, `<conversation_history>`,
    `<user_question>`, `<verified_rules>`, `<verified_tool_facts>` and `<retrieved_sources>`
    (hybrid chunks only — pack chunks are deduplicated into `<regime_pack>`)."""
    system = (
        PROMPT_PATH.read_text(encoding="utf-8")
        .format(
            lang_name=LANG_NAMES[lang],
            precedence_instruction=_precedence_instruction(decision, has_history=bool(history)),
        )
        .strip()
    )
    has_dossier = dossier is not None and not dossier.is_empty()
    ordered = _order_chunks_for_prompt(chunks, pack_chunk_ids)
    pack_set = set(pack_chunk_ids)

    # Clean `title + raw text` only: the synthetic `search_context` prefix is index-only
    # (BM25 `tsv` + embeddings, D-038) and must never reach the generation prompt —
    # `RetrievedChunk` does not carry the field at all.
    def _excerpt(i: int, c: RetrievedChunk) -> str:
        return f"{label(i)} {_escape_xml(c.title)}\n{_escape_xml(c.text[:EXCERPT_CHARS])}"

    parts: list[str] = []
    if pack_set:
        pack_sources = "\n\n".join(
            _excerpt(i, c) for i, c in enumerate(ordered) if c.id in pack_set
        )
        if pack_sources:
            parts.append(f"<regime_pack>\n{pack_sources}\n</regime_pack>")
    if has_dossier and dossier is not None:
        parts.append(f"<dossier>\n{_escape_xml(_render_dossier(dossier))}\n</dossier>")
    if history:
        cap = HISTORY_TURNS_WITH_DOSSIER if has_dossier else HISTORY_TURNS_FULL
        turns = "\n".join(
            f"<turn>\n<q>{_escape_xml(q[:400])}</q>\n<a>{_escape_xml(a[:600])}</a>\n</turn>"
            for q, a in history[-cap:]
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
    hybrid = "\n\n".join(_excerpt(i, c) for i, c in enumerate(ordered) if c.id not in pack_set)
    parts.append(f"<retrieved_sources>\n{hybrid}\n</retrieved_sources>")
    return system, "\n\n".join(parts)


def render_prompt(
    question: str,
    lang: Literal["fr", "en"],
    chunks: Sequence[RetrievedChunk],
    decision: PrecedenceDecision,
    rules: Sequence[RuleRow] = (),
    history: Sequence[tuple[str, str]] = (),
    tool_facts: Sequence[ToolFact] = (),
    dossier: Dossier | None = None,
    pack_chunk_ids: Collection[str] = (),
) -> str:
    """Combined system + user prompt text (for inspection and full-mode tracing)."""
    system, user = render_messages(
        question, lang, chunks, decision, rules, history, tool_facts, dossier, pack_chunk_ids
    )
    return f"{system}\n\n{user}"


def label(index: int) -> str:
    return f"S{index + 1}"


def rule_label(index: int) -> str:
    return f"R{index + 1}"


def tool_label(index: int) -> str:
    return f"T{index + 1}"


def _clean_section(
    section: str | None, allowed_figures: Collection[str] = frozenset()
) -> str | None:
    if not section:
        return None
    cleaned = " ".join(section.strip().split())
    if not cleaned or len(cleaned) > 80:
        return None
    # Rule 6: a heading never carries an unverified figure (French number words included:
    # "douze mois" is a figure too). A figure is kept only when it appears verbatim in a
    # source cited by the sentence carrying the heading (`allowed_figures` is the union of
    # those sources' figure pools, mirroring the citation gate); otherwise the heading is
    # dropped so it can never be merged into the wrong section.
    heading_figures = figures(cleaned, number_words=True)
    if heading_figures and not heading_figures.issubset(allowed_figures):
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


_INLINE_LABELS_RE = re.compile(
    r"[ \t]*[\(\[][ \t]*[SRT]\d+(?:[ \t]*[,;/][ \t]*[SRT]\d+)*[ \t]*[\)\]]"
)

_GUILLEMET_FIXES: tuple[tuple[str, str], ...] = (
    ("<<", "«"),
    (">>", "»"),
    (">»", "»"),
    ("«<", "«"),
)
"""Malformed ASCII guillemet pairs models emit instead of « » (typical of direct-API
models); normalised so raw `<<` never leaks into a rendered answer."""


def _strip_inline_labels(text: str) -> str:
    """Remove parenthetical/bracketed prompt labels (`(S1)`, `[S1, R2]`) models occasionally
    echo inside `sentence.text` alongside `source_ids`, so raw labels never appear in UI text
    and label digits (`S4`) never trip the figure check in `rag.citations`. Malformed ASCII
    guillemets (`<<`, `>>`, `>»`, `«<`, and a `« … >` pair) are normalised to clean « »."""
    cleaned = _INLINE_LABELS_RE.sub("", text)
    for malformed, clean in _GUILLEMET_FIXES:
        cleaned = cleaned.replace(malformed, clean)
    # A single trailing `>` paired with an opening « (`<< étudiant >` -> `« étudiant >` after
    # the fixes above) closes the guillemet; a standalone `>` (e.g. `> 3 mois`) never matches.
    cleaned = re.sub(r"«([^»<>]*?)>", r"«\1»", cleaned)
    cleaned = re.sub(r"[ \t]+([.,])", r"\1", cleaned)
    # Collapse repeated horizontal spaces per line while preserving explicit paragraph breaks.
    normalised = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in normalised.split("\n")]
    return "\n".join(lines).strip()


def to_draft(
    structured: StructuredAnswer,
    usage: dict[str, Any] | None = None,
    chunks: Sequence[RetrievedChunk] = (),
    rules: Sequence[RuleRow] = (),
    tool_facts: Sequence[ToolFact] = (),
    lang: Literal["fr", "en"] = "fr",
    pack_chunk_ids: Collection[str] = (),
) -> DraftAnswer:
    """Maps source labels back to chunk ids. An unknown label is kept as is, so the citation
    checker removes the sentence. Labels follow the prompt order (`_order_chunks_for_prompt`),
    so `S#` maps to the same chunk the model saw at that label."""
    usage = usage or {}
    ordered = _order_chunks_for_prompt(chunks, pack_chunk_ids)
    ids = {label(i): c.id for i, c in enumerate(ordered)}
    ids |= {rule_label(i): r.ref for i, r in enumerate(rules)}
    ids |= {tool_label(i): f"tool:{f.id}" for i, f in enumerate(tool_facts)}
    # Figure pool of every citable source, mirroring `faithfulness.citable_texts`, so a
    # section heading may keep a figure only when a source cited by its sentence states it
    # verbatim (rule 6); an unverified heading figure still drops the heading.
    source_texts = {c.id: f"{c.title}\n{c.text[:EXCERPT_CHARS]}" for c in ordered}
    source_texts |= {r.ref: r.text(lang) for r in rules}
    source_texts |= {f"tool:{f.id}": f.render() for f in tool_facts}
    pools = {source_id: _pool_figures(text) for source_id, text in source_texts.items()}

    def _cited_figures(source_ids: Sequence[str]) -> set[str]:
        pool: set[str] = set()
        for raw in source_ids:
            source_id = ids.get(_clean_id(raw), _clean_id(raw))
            pool |= pools.get(source_id, set())
        return pool

    # `structured.plan` is the hidden planning step: parsed, then discarded here so it never
    # enters the DraftAnswer or any user-visible output.
    clean_summary = (
        None
        if structured.declined or not structured.summary
        else (_strip_inline_labels(structured.summary) or None)
    )
    return DraftAnswer(
        declined=structured.declined,
        summary=clean_summary,
        sentences=[
            AnswerSentence(
                _strip_inline_labels(s.text),
                tuple(ids.get(_clean_id(i), _clean_id(i)) for i in s.source_ids),
                section=_clean_section(s.section, _cited_figures(s.source_ids)),
                style=s.style,
                role=s.role,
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
        dossier: Dossier | None = None,
        pack_chunk_ids: Collection[str] = (),
    ) -> DraftAnswer:
        system, user = render_messages(
            question, lang, chunks, decision, rules, history, tool_facts, dossier, pack_chunk_ids
        )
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
            draft = to_draft(
                parsed, usage, chunks, rules, tool_facts, lang=lang, pack_chunk_ids=pack_chunk_ids
            )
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

    def answer(
        self,
        question: str,
        lang: Literal["fr", "en"],
        chunks: Sequence[RetrievedChunk],
        decision: PrecedenceDecision,
        rules: Sequence[RuleRow] = (),
        history: Sequence[tuple[str, str]] = (),
        tool_facts: Sequence[ToolFact] = (),
        dossier: Dossier | None = None,
        pack_chunk_ids: Collection[str] = (),
    ) -> DraftAnswer:
        system, user = render_messages(
            question, lang, chunks, decision, rules, history, tool_facts, dossier, pack_chunk_ids
        )
        prompt = f"{system}\n\n{user}"
        body = post_chat(
            self._client,
            {
                "model": self.model,
                "temperature": self.temperature,
                "thinking": _THINKING_DISABLED,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": f"{system}\n\n{_JSON_SYSTEM}"},
                    {"role": "user", "content": user},
                ],
            },
            max_retries=self._max_retries,
            sleep=self._sleep,
            jitter=self._jitter,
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
            draft = to_draft(
                parsed, usage, chunks, rules, tool_facts, lang=lang, pack_chunk_ids=pack_chunk_ids
            )
        return replace(draft, model=self.model, prompt=prompt, prompt_version=PROMPT_VERSION)
