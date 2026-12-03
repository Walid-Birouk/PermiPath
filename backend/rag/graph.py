"""The PermiPath agent as a LangGraph `StateGraph` (diagram in docs/architecture.md).

    route ──out of scope──▶ refuse
      │  ──handoff───────▶ handoff
      ▼
    clarify ─▶ eligibility ─▶ retrieve ──nothing found──▶ abstain
                  │
                  ▼
                answer ─▶ check_citations ──no supported sentence──▶ abstain
                                 │
                                 ▼
                              respond

Decision logic lives in project modules (`guardrails.scope`, `guardrails.nationality`,
`rag.search`, `rag.rules`, `rag.citations`, `rag.abstain`); the nodes only wire them. The
model, the retriever and the rules tool are injected (`Deps`), so every path is tested with
fakes. `eligibility` looks up verified rows of the rules table (build step 5); the model may cite
them like sources. Every response carries the "not legal advice" notice.
"""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from guardrails import texts
from guardrails.nationality import detect_nationality, detect_regime
from guardrails.pii import scrub_pii
from guardrails.scope import ScopeDecision, classify
from ingestion.annuaire.client import LocalOffice
from rag.abstain import abstain_reason
from rag.answer import Answerer, DraftAnswer
from rag.citations import CheckedAnswer, check
from rag.faithfulness import citable_texts
from rag.local_office import LocalOfficeLookup, office_to_dict
from rag.retrieval import RetrievedChunk
from rag.rules import RuleRow
from rag.search import Retriever, SearchResult, search
from rag.tracing import NOOP, Tracer, text
from tools.diploma import DiplomaLookupInput
from tools.employer import EmployerLookupInput
from tools.runtime import ToolFact, ToolOutput
from tools.salary import SalaryThresholdInput
from tools.tension import JobTensionInput

Kind = Literal["answer", "refuse", "handoff", "abstain"]
Nationality = Literal["algerian", "other", "unknown"]

_NEXT_QUESTION_LOCATION: dict[Literal["fr", "en"], str] = {
    "fr": (
        "Dans quelle ville ou quel code postal résidez-vous ? Cela me permet d'afficher votre "
        "préfecture compétente (adresse, horaires et lien de rendez-vous) et de préciser vos "
        "prochaines démarches."
    ),
    "en": (
        "Which French city or postal code do you live in? Sharing it lets me show your competent "
        "prefecture (address, opening hours, and booking link) and tailor your next steps."
    ),
}


class AskState(TypedDict, total=False):
    # Request
    question: str
    lang: Literal["fr", "en"]
    fallback_lang: Literal["fr", "en"]
    lang_detected: bool
    nationality: Nationality
    nationality_code: str | None
    regime_id: str
    domains: tuple[str, ...] | None
    commune_code: str | None
    salary_gross: float | None
    salary_period: Literal["monthly", "annual"]
    salary_cadre: bool
    employer_query: str | None
    diploma_query: str | None
    rome_code: str | None
    region_code: str | None
    on: date
    history: list[tuple[str, str]]
    # Filled by the nodes
    scope: ScopeDecision
    rules: list[RuleRow]
    search: SearchResult
    local_office: LocalOffice | None
    tool_outputs: list[ToolOutput]
    tools_invoked: list[str]
    draft: DraftAnswer
    checked: CheckedAnswer
    abstain_reason: str
    response: dict[str, Any]


def _retrieval_query(question: str, history: Sequence[tuple[str, str]]) -> str:
    """Enrich short follow-up questions with the previous turn's question for retrieval."""
    if not history or len(question) >= 120:
        return question
    prev_q = history[-1][0].strip()
    return f"{prev_q} {question}" if prev_q else question


def _group_blocks(
    sentences: Sequence[tuple[str | None, Literal["prose", "bullet"], dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Group consecutive verified sentences with the same (section, style) into UI blocks."""
    blocks: list[dict[str, Any]] = []
    for section, style, item in sentences:
        block_style = "list" if style == "bullet" else "prose"
        if blocks and blocks[-1]["heading"] == section and blocks[-1]["style"] == block_style:
            blocks[-1]["items"].append(item)
        else:
            blocks.append({"heading": section, "style": block_style, "items": [item]})
    return blocks


class RulesLookup(Protocol):
    def lookup(self, question: str, algerian: bool) -> list[RuleRow]: ...


class SalaryToolProto(Protocol):
    def execute(self, params: SalaryThresholdInput) -> ToolOutput | None: ...


class EmployerToolProto(Protocol):
    def execute(self, params: EmployerLookupInput) -> ToolOutput | None: ...


class DiplomaToolProto(Protocol):
    def execute(self, params: DiplomaLookupInput) -> ToolOutput | None: ...


class TensionToolProto(Protocol):
    def execute(self, params: JobTensionInput) -> ToolOutput | None: ...


@dataclass(frozen=True)
class Deps:
    retriever: Retriever
    answerer: Answerer
    rules: RulesLookup | None = None
    """None: no rules table (the `eligibility` node returns no row)."""
    tracer: Tracer = NOOP
    """One typed observation per node (D-021); text recorded only when `tracer.capture`."""
    local_office: LocalOfficeLookup | None = None
    """Optional DINUM API Géo + Annuaire lookup; None disables local prefecture cards."""
    enabled_topics: frozenset[str] = frozenset()
    """Optional `OUT_OF_SCOPE` topics unlocked once their official sources are indexed (D-029)."""
    salary_tool: SalaryToolProto | None = None
    employer_tool: EmployerToolProto | None = None
    diploma_tool: DiplomaToolProto | None = None
    tension_tool: TensionToolProto | None = None


def _notices(state: AskState, *names: str) -> list[str]:
    return [texts.notice(n, state["lang"]) for n in ("not_legal_advice", *names)]


def _source(chunk: RetrievedChunk, number: int, on: date) -> dict[str, Any]:
    return {
        "n": number,
        "ref": chunk.source_ref,
        "title": chunk.title,
        "url": chunk.url,
        "source_type": chunk.source_type,
        "authority": chunk.authority,
        "in_force_on": on.isoformat(),
        "in_force_from": chunk.in_force_from.isoformat() if chunk.in_force_from else None,
        "checked_at": chunk.fetched_at.date().isoformat() if chunk.fetched_at else None,
        "rule": None,
    }


def _rule_source(rule: RuleRow, number: int, on: date) -> dict[str, Any]:
    """A cited rule is shown as the official source it quotes."""
    checked = rule.source_checked_at
    return {
        "n": number,
        "ref": rule.source_ref,
        "title": rule.source_title,
        "url": rule.url,
        "source_type": rule.source_type,
        "authority": "official",
        "in_force_on": on.isoformat(),
        "in_force_from": None,
        "checked_at": checked.date().isoformat() if checked else None,
        "rule": rule.id,
    }


def _tool_source(fact: ToolFact, tool_name: str, number: int, on: date) -> dict[str, Any]:
    """A cited deterministic tool fact shown as an official API source."""
    return {
        "n": number,
        "ref": f"tool:{tool_name}",
        "title": fact.source_name,
        "url": fact.source_url,
        "source_type": "tool",
        "authority": "official",
        "in_force_on": on.isoformat(),
        "in_force_from": None,
        "checked_at": fact.fetched_at,
        "rule": None,
    }


def _collect_tool_facts(outputs: Sequence[ToolOutput]) -> list[ToolFact]:
    return [fact for out in outputs for fact in out.facts]


def _office_tool_output(office: LocalOffice) -> ToolOutput:
    """Project a quarantined, citable `ToolFact` from `LocalOffice` so the LLM can name and
    cite the competent prefecture when asked, while the full card stays in `local_office`."""
    source_name = "Annuaire des services publics (DILA)"
    source_url = (
        office.service_public_url
        or office.website_url
        or "https://lannuaire.service-public.fr/"
    )
    fetched_date = (office.fetched_at or "")[:10]
    fact_value = (
        f"{office.office_name} (commune {office.commune_name}, code {office.commune_code}, "
        f"département {office.department})"
    )
    return ToolOutput(
        tool_name="lookup_local_office",
        card=office_to_dict(office),
        facts=(
            ToolFact(
                id="tool:lookup_local_office:0",
                label=f"Préfecture compétente ({office.commune_name})",
                value=fact_value,
                source_name=source_name,
                source_url=source_url,
                fetched_at=fetched_date,
            ),
        ),
        source_name=source_name,
        source_url=source_url,
        fetched_at=fetched_date,
    )


def build_graph(deps: Deps) -> Any:
    tracer = deps.tracer

    def route(state: AskState) -> AskState:
        scrubbed = scrub_pii(state["question"])
        raw_history = state.get("history") or []
        clean_history = [(scrub_pii(q).text, scrub_pii(a).text) for q, a in raw_history[-6:]]
        with tracer.observe(
            "classify-scope", "guardrail", input=text(tracer, scrubbed.text)
        ) as obs:
            scope = classify(scrubbed.text, enabled_topics=deps.enabled_topics)
            explicit_lang = state.get("lang")
            if explicit_lang:
                lang: Literal["fr", "en"] = explicit_lang
                lang_detected = True
            else:
                fallback: Literal["fr", "en"] = state.get("fallback_lang", "fr")
                lang, lang_detected = texts.detect_lang_with_confidence(scrubbed.text, fallback)
            obs.update(
                output={"route": scope.route, "reason": scope.reason},
                metadata={
                    "route": scope.route,
                    "reason": scope.reason,
                    "personal": scope.personal,
                    "lang": lang,
                    "lang_detected": lang_detected,
                    "pii_redacted": list(scrubbed.redacted),
                    "history_turns": len(clean_history),
                },
            )
        return {
            "question": scrubbed.text,
            "history": clean_history,
            "scope": scope,
            "lang": lang,
            "lang_detected": lang_detected,
        }

    def after_route(state: AskState) -> str:
        return {"out_of_scope": "refuse", "handoff": "handoff"}.get(state["scope"].route, "clarify")

    def clarify(state: AskState) -> AskState:
        given = state.get("nationality", "unknown")
        regime_id = state.get("regime_id")
        if not regime_id:
            if given == "algerian":
                regime_id = "algerian_1968"
            else:
                regime_id = detect_regime(state["question"], state.get("nationality_code"))
        if given == "unknown" and (
            regime_id == "algerian_1968" or detect_nationality(state["question"]) == "algerian"
        ):
            given = "algerian"
        return {"nationality": given, "regime_id": regime_id}

    def eligibility(state: AskState) -> AskState:
        if deps.rules is None:
            return {"rules": []}
        query = _retrieval_query(state["question"], state.get("history") or ())
        with tracer.observe("lookup-rules", "tool", input=text(tracer, query)) as obs:
            rows = deps.rules.lookup(query, state["nationality"] == "algerian")
            obs.update(
                output=text(tracer, [{"id": r.id, "value": r.value} for r in rows]),
                metadata={"rule_ids": [r.id for r in rows]},
            )
        return {"rules": rows}

    def _lookup_office(commune_code: str | None) -> LocalOffice | None:
        if not commune_code or deps.local_office is None:
            return None
        with tracer.observe("lookup-local-office", "tool") as obs:
            office = deps.local_office.lookup(commune_code)
            obs.update(
                metadata={
                    "hit": office is not None,
                    "office_type": office.office_type if office else None,
                }
            )
        return office

    def _run_tool(name: str, fn: Any) -> ToolOutput | None:
        with tracer.observe(f"tool-{name}", "tool") as obs:
            try:
                out: ToolOutput | None = fn()
            except Exception:
                out = None
            obs.update(
                metadata={
                    "tool_name": name,
                    "hit": out is not None,
                    "facts": len(out.facts) if out else 0,
                }
            )
        return out

    def _planned_tools(state: AskState) -> list[tuple[str, Any]]:
        tasks: list[tuple[str, Any]] = []
        if deps.salary_tool is not None and state.get("salary_gross") is not None:
            salary_params = SalaryThresholdInput(
                gross_amount=float(state["salary_gross"]),  # type: ignore[arg-type]
                period=state.get("salary_period", "annual"),
                cadre=bool(state.get("salary_cadre", False)),
            )
            salary_tool = deps.salary_tool
            tasks.append(("compute_salary_thresholds", lambda: salary_tool.execute(salary_params)))
        if deps.employer_tool is not None and state.get("employer_query"):
            clean_emp = scrub_pii(str(state["employer_query"])).text
            if len(clean_emp) >= 2:
                emp_params = EmployerLookupInput(query=clean_emp[:120])
                employer_tool = deps.employer_tool
                tasks.append(("lookup_employer", lambda: employer_tool.execute(emp_params)))
        if deps.diploma_tool is not None and state.get("diploma_query"):
            clean_dip = scrub_pii(str(state["diploma_query"])).text
            if len(clean_dip) >= 2:
                dip_params = DiplomaLookupInput(query=clean_dip[:140])
                diploma_tool = deps.diploma_tool
                tasks.append(("lookup_diploma_rncp", lambda: diploma_tool.execute(dip_params)))
        if deps.tension_tool is not None and state.get("rome_code"):
            tension_params = JobTensionInput(
                rome_code=str(state["rome_code"]),
                region_code=state.get("region_code"),
            )
            tension_tool = deps.tension_tool
            tasks.append(("lookup_job_tension", lambda: tension_tool.execute(tension_params)))
        return tasks

    def retrieve(state: AskState) -> AskState:
        query = _retrieval_query(state["question"], state.get("history") or ())
        commune_code = state.get("commune_code")
        tool_tasks = _planned_tools(state)

        def _do_search() -> SearchResult:
            with tracer.observe("retrieve-sources", "retriever", input=text(tracer, query)) as obs:
                found = search(
                    deps.retriever,
                    query,
                    state["nationality"] == "algerian",
                    state["on"],
                    regime_id=state.get("regime_id"),
                    domains=state.get("domains"),
                )
                obs.update(
                    output=text(
                        tracer,
                        [
                            {
                                "id": c.id,
                                "title": c.title,
                                "score": round(c.score, 4),
                                "text": c.text,
                            }
                            for c in found.chunks
                        ],
                    ),
                    metadata={
                        "retrieved_chunk_ids": [c.id for c in found.chunks],
                        "governing": found.decision.governing,
                        "regime_id": found.decision.regime_id,
                        "topic": found.decision.topic,
                        "embedding_tokens": found.embedding_tokens,
                    },
                )
            return found

        want_office = bool(commune_code and deps.local_office is not None)
        if want_office or tool_tasks:
            with ThreadPoolExecutor(max_workers=4) as pool:
                search_fut = pool.submit(_do_search)
                office_fut = pool.submit(_lookup_office, commune_code) if want_office else None
                tool_futs = [(name, pool.submit(_run_tool, name, fn)) for name, fn in tool_tasks]
                found = search_fut.result()
                office = office_fut.result() if office_fut is not None else None
                tool_outputs = [out for _, fut in tool_futs if (out := fut.result()) is not None]
        else:
            found = _do_search()
            office = None
            tool_outputs = []
        if office is not None:
            tool_outputs = [*tool_outputs, _office_tool_output(office)]
        invoked = [o.tool_name for o in tool_outputs]
        return {
            "search": found,
            "local_office": office,
            "tool_outputs": tool_outputs,
            "tools_invoked": invoked,
        }

    def after_retrieve(state: AskState) -> str:
        has_tools = bool(_collect_tool_facts(state.get("tool_outputs", [])))
        return "answer" if (state["search"].chunks or has_tools) else "abstain"

    def answer(state: AskState) -> AskState:
        found = state["search"]
        history = state.get("history") or []
        tool_facts = _collect_tool_facts(state.get("tool_outputs", []))
        with tracer.observe("generate-answer", "generation") as obs:
            if tool_facts:
                draft = deps.answerer.answer(
                    state["question"],
                    state["lang"],
                    found.chunks,
                    found.decision,
                    state.get("rules", []),
                    history,
                    tool_facts,
                )
            elif history:
                draft = deps.answerer.answer(
                    state["question"],
                    state["lang"],
                    found.chunks,
                    found.decision,
                    state.get("rules", []),
                    history,
                )
            else:
                draft = deps.answerer.answer(
                    state["question"],
                    state["lang"],
                    found.chunks,
                    found.decision,
                    state.get("rules", []),
                )
            obs.update(
                model=draft.model or None,
                input=text(tracer, [{"role": "user", "content": draft.prompt}]),
                output=text(
                    tracer,
                    {
                        "declined": draft.declined,
                        "sentences": [
                            {"text": s.text, "source_ids": list(s.chunk_ids)}
                            for s in draft.sentences
                        ],
                    },
                ),
                usage_details={
                    "input_tokens": draft.prompt_tokens,
                    "output_tokens": draft.completion_tokens,
                },
                metadata={"prompt_version": draft.prompt_version},
            )
        return {"draft": draft}

    def check_citations(state: AskState) -> AskState:
        tool_facts = _collect_tool_facts(state.get("tool_outputs", []))
        citable = citable_texts(
            state["search"].chunks, state.get("rules", []), state["lang"], tool_facts
        )
        with tracer.observe(
            "check-citations",
            "guardrail",
            input=text(
                tracer,
                [
                    {"text": s.text, "source_ids": list(s.chunk_ids)}
                    for s in state["draft"].sentences
                ],
            ),
        ) as obs:
            checked = check(state["draft"].sentences, citable)
            evidence_count = len(state["search"].chunks) + len(tool_facts)
            reason = abstain_reason(evidence_count, state["draft"].declined, checked)
            obs.update(
                output=text(
                    tracer,
                    {
                        "removed": [
                            {"text": d.sentence.text, "reason": d.reason, "detail": d.detail}
                            for d in checked.dropped
                        ]
                    },
                ),
                metadata={
                    "kept_sentences": len(checked.kept),
                    "removed_sentences": len(checked.dropped),
                    "removed_reasons": [d.reason for d in checked.dropped],
                    "abstain_reason": reason,
                },
            )
        return {"checked": checked, "abstain_reason": reason or ""}

    def after_check(state: AskState) -> str:
        return "abstain" if state.get("abstain_reason") else "respond"

    def respond(state: AskState) -> AskState:
        found, checked = state["search"], state["checked"]
        by_id = {c.id: c for c in found.chunks}
        rules = {r.ref: r for r in state.get("rules", [])}
        tool_outputs = state.get("tool_outputs", [])
        tool_by_id = {
            f"tool:{fact.id}": (fact, out.tool_name) for out in tool_outputs for fact in out.facts
        }
        numbers: dict[str, int] = {}
        sources: list[dict[str, Any]] = []
        sentences = []
        block_inputs: list[tuple[str | None, Literal["prose", "bullet"], dict[str, Any]]] = []
        for sentence in checked.kept:
            refs = []
            for cited in sentence.chunk_ids:
                rule = rules.get(cited)
                tool_entry = tool_by_id.get(cited)
                if rule:
                    ref = rule.source_ref
                elif tool_entry:
                    ref = f"tool:{tool_entry[1]}"
                else:
                    ref = by_id[cited].source_ref
                if ref not in numbers:
                    numbers[ref] = len(numbers) + 1
                    if rule:
                        sources.append(_rule_source(rule, numbers[ref], state["on"]))
                    elif tool_entry:
                        sources.append(
                            _tool_source(tool_entry[0], tool_entry[1], numbers[ref], state["on"])
                        )
                    else:
                        sources.append(_source(by_id[cited], numbers[ref], state["on"]))
                refs.append(numbers[ref])
            item = {"text": sentence.text, "sources": sorted(set(refs))}
            sentences.append(item)
            block_inputs.append((sentence.section, sentence.style, item))
        extra = []
        if found.decision.governing == "agreement":
            extra.append("agreement_governs")
        if state["nationality"] == "unknown":
            extra.append("algerian_rules_differ")
        if state["scope"].personal:
            extra.append("personal")
        office = state.get("local_office")
        next_question = (
            None if state.get("commune_code") else _NEXT_QUESTION_LOCATION[state["lang"]]
        )
        return {
            "response": {
                "kind": "answer",
                "lang": state["lang"],
                "lang_detected": state.get("lang_detected", True),
                "model": state["draft"].model or None,
                "sentences": sentences,
                "blocks": _group_blocks(block_inputs),
                "follow_ups": list(state["draft"].follow_ups),
                "next_question": next_question,
                "local_office": office_to_dict(office) if office else None,
                "tool_cards": [
                    o.card for o in tool_outputs if o.tool_name != "lookup_local_office"
                ],
                "sources": sources,
                "governing": found.decision.governing,
                "notices": _notices(state, *extra),
            }
        }

    def refuse(state: AskState) -> AskState:
        return {"response": _fixed(state, "refuse", state["scope"].reason)}

    def handoff(state: AskState) -> AskState:
        response = _fixed(state, "handoff", state["scope"].reason)
        office = _lookup_office(state.get("commune_code"))
        if office is not None:
            response["local_office"] = office_to_dict(office)
        return {"response": response}

    def abstain(state: AskState) -> AskState:
        response = _fixed(state, "abstain", None)
        found = state.get("search")
        if found and found.chunks:
            top = found.chunks[0]
            response["sources"] = [_source(top, 1, state["on"])]
        office = state.get("local_office")
        if office is not None:
            response["local_office"] = office_to_dict(office)
        tool_outputs = [
            o for o in state.get("tool_outputs", []) if o.tool_name != "lookup_local_office"
        ]
        if tool_outputs:
            response["tool_cards"] = [o.card for o in tool_outputs]
        response["abstain_reason"] = state.get("abstain_reason") or "no_retrieval"
        return {"response": response}

    graph = StateGraph(AskState)
    graph.add_node("route", route)
    graph.add_node("clarify", clarify)
    graph.add_node("eligibility", eligibility)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_node("check_citations", check_citations)
    graph.add_node("respond", respond)
    graph.add_node("refuse", refuse)
    graph.add_node("handoff", handoff)
    graph.add_node("abstain", abstain)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", after_route, ["refuse", "handoff", "clarify"])
    graph.add_edge("clarify", "eligibility")
    graph.add_edge("eligibility", "retrieve")
    graph.add_conditional_edges("retrieve", after_retrieve, ["answer", "abstain"])
    graph.add_edge("answer", "check_citations")
    graph.add_conditional_edges("check_citations", after_check, ["respond", "abstain"])
    for terminal in ("respond", "refuse", "handoff", "abstain"):
        graph.add_edge(terminal, END)
    return graph.compile()


def _fixed(state: AskState, kind: Kind, topic: str | None) -> dict[str, Any]:
    return {
        "kind": kind,
        "lang": state["lang"],
        "lang_detected": state.get("lang_detected", True),
        "model": None,
        "sentences": [{"text": texts.response(kind, state["lang"], topic), "sources": []}],
        "blocks": [],
        "follow_ups": [],
        "next_question": None,
        "local_office": None,
        "tool_cards": [],
        "sources": [],
        "governing": None,
        "notices": _notices(state),
        "reason": topic,
    }
