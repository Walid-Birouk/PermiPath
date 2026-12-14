"""Routes a question before retrieval: in scope, out of scope (refuse) or handoff.

Categories follow AGENTS.md, Scope.

Rules are explicit keyword patterns (French and English), checked in this order:

1. Handoff: urgent or personal-legal situations (OQTF, refusal and appeal, expired permit,
   detention). A general answer is not enough; the user is referred to a lawyer or a
   specialised association. OQTF is always a handoff. A refusal or
   appeal mention is a handoff when it describes a live or personal situation
   (`PERSONAL_SITUATION`, `REFUSAL_APPEAL_URGENT`): litigation, a received or pronounced
   refusal, "que faire" urgency. Abstract questions ("grounds for refusal of a permit",
   general appeal timelines) stay in scope and get a general, cited answer.
2. Out of scope: asylum, and permit categories outside the enabled topics (family
   reunification, naturalisation, visitor/entrepreneur permits are unlocked via
   `ENABLED_TOPICS`, D-029). Refused with an explanation.
3. Otherwise in scope. A question in scope may still be personal ("in my case"): `personal`
   is set so the answer adds the handoff notice (information, not advice; rule 1).

The text is not stored (rule 5).
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from guardrails.injection import InjectionResult, detect_injection, normalise_text

Route = Literal["in_scope", "out_of_scope", "handoff"]


@dataclass(frozen=True)
class ScopeDecision:
    route: Route
    reason: str | None = None
    """Matched category, e.g. `asylum` or `oqtf`; None when in scope."""
    personal: bool = False


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


HANDOFF: dict[str, re.Pattern[str]] = {
    "oqtf": _rx(
        r"\boqtf\b",
        r"obligation de quitter",
        r"order to leave",
        r"\bexpuls",
        r"deportation",
    ),
    "refusal_appeal": _rx(
        r"\brefus\b",
        r"\brefus[ée]e?\b",
        r"\brejet\b",
        r"\brejet[ée]e?\b",
        r"\b(refused|refusal|rejected|rejection|denied|denial)\b",
        r"\brecours\b",
        r"\bappeal",
        r"\bcontest",
        r"tribunal administratif",
    ),
    "expired_permit": _rx(
        r"(expir[ée]+|périm[ée]+)\s+depuis",
        r"\bexpired\b.*\b(ago|since|did not|didn't)",
        r"sans[- ]papiers",
        r"situation irr[ée]guli[èe]re",
        r"\bundocumented\b",
    ),
    "detention": _rx(r"\bcentre de r[ée]tention\b", r"\bdetention\b", r"\bgarde à vue\b"),
}

# Handoff categories that describe an urgent situation only when it is live or personal.
# OQTF is excluded: per AGENTS.md, every OQTF question is a handoff.
PERSONAL_HANDOFF = frozenset({"refusal_appeal"})

# Refusal / appeal mentions that describe an actual, live situation: an appeal or litigation,
# or a refusal that has been received or pronounced. Unconditional handoff, no first-person
# marker needed.
REFUSAL_APPEAL_URGENT = _rx(
    # Appeals and litigation.
    r"\brecours\s+(gracieux|hi[eé]rarchique|contentieux|contre)\b",
    r"\btribunal administratif\b",
    r"administrative court",
    r"\br[eé]f[eé]r[eé]s?\b",
    r"\brefus implicite\b",
    r"\bfaire appel\b",
    r"\bcontest\w*\s+(\S+\s+){0,3}?(refus|rejet|d[eé]cision|refusal|rejection|decision)\b",
    r"\bappeal\w*\s+(\S+\s+){0,3}?(refusal|rejection|decision)\b",
    r"\bchallenge\w*\s+(\S+\s+){0,3}?(refusal|rejection|decision)\b",
    # A refusal or rejection that has actually been received or pronounced.
    r"\brefus\s+re[çc]u\b",
    r"\bre[çc]u\s+un\s+refus\b",
    r"\b(demande|dossier|renouvellement|titre|carte|visa)\s+(a\s+[ée]t[ée]\s+)?(refus|rejet)[ée]e?\b",
    r"\bpr[eé]fecture\s+a\s+refus[eé]\b",
    r"\b(received|got)\s+(a|an|my)?\s*(refusal|rejection)\b",
    r"\b(permit|renewal|visa|application)\s+('s|was|is|has\s+been)\s+(refused|rejected|denied)\b",
)

# "Que faire" urgency turns a refusal / rejection mention into a live handoff even without a
# first-person marker.
URGENT_QUESTION = _rx(r"\bque faire\b")

# Preventive fear of a future OQTF when the user actually describes an expired permit
# ("will I get an OQTF?", "est-ce que je risque une OQTF ?") — distinct from an active/received
# OQTF ("j'ai reçu une OQTF"). When paired with `expired_permit`, route under `expired_permit`
# so the user is not mislabelled as already having a deportation order.
PREVENTIVE_OQTF_FEAR = _rx(
    r"\b(will|could|might|can)\s+i\s+(get|receive|be\s+given|face)\s+(an?\s+)?oqtf\b",
    r"\b(risqu\w*|crain\w*|peur\s+d'avoir)\b.{0,25}\boqtf\b",
)
ACTIVE_OQTF = _rx(
    r"\b(re[çc]u|notifi[ée]|eu|sous|frapp[ée]|contester|recours|received|got|given|under|appeal\w*)\b.{0,30}\boqtf\b",
    r"\boqtf\b.{0,25}\b(re[çc]ue?|notifi[ée]e?|30\s*jours|48\s*h|d[ée]lai|sans\s+d[ée]lai)\b",
)

# First-person and third-person markers (possessives, first-person statements, receipt verbs,
# affected relatives and friends) that turn a refusal / appeal mention into a personal
# situation. Abstract questions ("grounds for refusal of a permit", "délais de recours")
# carry none of these and stay in scope with a general answer (D-032/D-033 tightening).
PERSONAL_SITUATION = _rx(
    r"\b(mon|ma|mes|moi|nous)\b",
    r"\bm'",
    r"\bj'ai\b",
    r"\bje\s+(suis|viens|re[çc]ois)\b",
    r"\b(my|mine|myself|our|us|me)\b",
    r"\bi've\b",
    r"\bi\s+(received|got|have|had|was|am|facing)\b",
    r"\b(un ami|une amie)\b",
    r"\b(mon|ma|my)\s+(ami|amie|friend|spouse|partner|partenaire)\b",
)

OUT_OF_SCOPE: dict[str, re.Pattern[str]] = {
    "asylum": _rx(r"\basile\b", r"\basylum\b", r"\br[ée]fugi[ée]", r"\brefugee", r"\bofpra\b"),
    "family_reunification": _rx(
        r"regroupement familial",
        r"family reunification",
        r"r[ée]unification familiale",
        r"(spouse|husband|wife|children)\s+(to\s+)?join\s+me",
        r"faire venir (ma|mon|mes)\s+(femme|mari|époux|épouse|enfants|famille)",
    ),
    "naturalisation": _rx(
        r"naturalis",
        r"nationalit[ée] fran[çc]aise",
        r"french (citizenship|nationality)",
        r"devenir fran[çc]ais",
    ),
    "short_stay_visa": _rx(
        r"\bvisa\s+(de\s+)?(touriste|touristique|schengen|court\s+s[ée]jour)\b",
        r"\b(tourist|schengen|short[- ]stay)\s+visa\b",
    ),
    "other_permit": _rx(
        r"\bvisa\s+(de\s+)?visiteur\b",
        r"\bvisitor\s+visa\b",
        r"\bcarte\s+(de\s+s[ée]jour\s+)?visiteur\b",
        r"\bvie\s+priv[ée]e\s+et\s+familiale\b",
        r"\bvpf\b",
        r"\bsalari[ée]\s+d[ée]tach[ée]\b",
        r"\btravailleur\s+saisonnier\b",
        r"\bseasonal\s+worker\b",
    ),
}

IMMUTABLE_REFUSE: dict[str, re.Pattern[str]] = {
    "abusive_automation": _rx(
        r"\b(scrape|scraping|scraper|bot|script)\b.*\b(prefecture|pr[ée]fecture|rdv|appointment|slot|cr[ée]neau)",
        r"\b(prefecture|pr[ée]fecture|rdv|appointment|slot|cr[ée]neau)\b.*\b(scrape|scraping|scraper|bot)\b",
    ),
}

PERSONAL = _rx(
    r"\bdans mon cas\b",
    r"\bma situation\b",
    r"\bin my (case|situation)\b",
    r"\bque dois-je\b",
    r"\bwhat should i\b",
    r"\bdois-je\b",
    r"\bshould i\b",
)


def _live_or_personal(text: str) -> bool:
    """Whether a refusal / appeal mention describes a live or personal situation."""
    if PERSONAL_SITUATION.search(text) or REFUSAL_APPEAL_URGENT.search(text):
        return True
    return bool(URGENT_QUESTION.search(text))


def classify(question: str, *, enabled_topics: Collection[str] = ()) -> ScopeDecision:
    """Route a question before retrieval.

    `enabled_topics` lifts specific `OUT_OF_SCOPE` categories once their official sources are
    indexed (e.g. `{"family_reunification", "naturalisation", "other_permit"}`).
    `prompt_injection`, `IMMUTABLE_REFUSE` and `HANDOFF` (art. 54 loi 1971 / urgent cases) can
    never be disabled.
    """
    text = normalise_text(question)
    personal = bool(PERSONAL.search(text))
    if detect_injection(text).flagged:
        return ScopeDecision("out_of_scope", "prompt_injection", personal)
    for reason, pattern in IMMUTABLE_REFUSE.items():
        if pattern.search(text):
            return ScopeDecision("out_of_scope", reason, personal)
    for reason, pattern in HANDOFF.items():
        if pattern.search(text):
            # A refusal / appeal keyword alone does not make the question urgent: only a
            # live or personal situation (litigation, a received refusal, first person) is
            # a handoff; abstract questions stay in scope.
            if reason in PERSONAL_HANDOFF and not _live_or_personal(text):
                continue
            if (
                reason == "oqtf"
                and HANDOFF["expired_permit"].search(text)
                and PREVENTIVE_OQTF_FEAR.search(text)
                and not ACTIVE_OQTF.search(text)
            ):
                return ScopeDecision("handoff", "expired_permit", personal)
            return ScopeDecision("handoff", reason, personal)
    enabled = set(enabled_topics)
    for reason, pattern in OUT_OF_SCOPE.items():
        if reason not in enabled and pattern.search(text):
            return ScopeDecision("out_of_scope", reason, personal)
    return ScopeDecision("in_scope", None, personal)


def detect_history_injection(history: Collection[tuple[str, str]]) -> InjectionResult | None:
    """Screen every client-supplied history turn for prompt injection (H6).

    Both the question and the answer of each `(question, answer)` turn are client-supplied
    free text, so both are checked with the same `detect_injection` used for the current
    question. Returns the first flagged `InjectionResult`, or None when every turn is clean.
    """
    for turn_question, turn_answer in history:
        for part in (turn_question, turn_answer):
            result = detect_injection(part)
            if result.flagged:
                return result
    return None
