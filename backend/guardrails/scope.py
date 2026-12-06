"""Routes a question before retrieval: in scope, out of scope (refuse) or handoff.

Categories follow AGENTS.md, Scope.

Rules are explicit keyword patterns (French and English), checked in this order:

1. Handoff: urgent or personal-legal situations (OQTF, refusal and appeal, expired permit,
   detention). A general answer is not enough; the user is referred to a lawyer, student
   associations or the school's international office. For `oqtf` and `refusal_appeal` the
   situation must be the user's own (`PERSONAL_SITUATION`): an abstract question about the
   same topics ("what is an OQTF?", "grounds for refusal of a permit", general appeal
   timelines) stays in scope and gets a general, cited answer.
2. Out of scope: asylum, family reunification, naturalisation, and permit categories outside
   the student-to-employee journey. Refused with an explanation.
3. Otherwise in scope. A question in scope may still be personal ("in my case"): `personal`
   is set so the answer adds the handoff notice (information, not advice; rule 1).

The text is not stored (rule 5).
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from guardrails.injection import detect_injection, normalise_text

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

# Handoff categories that describe an urgent situation only when it is the user's own.
PERSONAL_HANDOFF = frozenset({"oqtf", "refusal_appeal"})

# First-person markers (possessives, first-person statements, receipt verbs) that turn an
# OQTF / refusal / appeal mention into a personal situation. Abstract questions ("what is
# an OQTF?", "grounds for refusal of a permit", "délais de recours") carry none of these
# and stay in scope with a general answer (D-032/D-033 tightening).
PERSONAL_SITUATION = _rx(
    r"\b(mon|ma|mes|moi|nous)\b",
    r"\bm'",
    r"\bj'ai\b",
    r"\bje\s+(suis|viens|re[çc]ois)\b",
    r"\b(my|mine|myself|our|us|me)\b",
    r"\bi've\b",
    r"\bi\s+(received|got|have|had|was|am|facing)\b",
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
    "other_permit": _rx(
        r"\bvisa\s+(de\s+)?(touriste|touristique|visiteur|schengen|court\s+s[ée]jour)\b",
        r"\b(tourist|visitor|schengen|short[- ]stay)\s+visa\b",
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


def classify(question: str, *, enabled_topics: Collection[str] = ()) -> ScopeDecision:
    """Route a question before retrieval.

    `enabled_topics` lifts specific `OUT_OF_SCOPE` categories once their official sources are
    indexed (e.g. `{"family_reunification", "naturalisation", "other_permit"}` in Phase 2).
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
            # An OQTF / refusal / appeal keyword alone does not make the question urgent:
            # only a question about the user's own situation is a personal handoff.
            if reason in PERSONAL_HANDOFF and not PERSONAL_SITUATION.search(text):
                continue
            return ScopeDecision("handoff", reason, personal)
    enabled = set(enabled_topics)
    for reason, pattern in OUT_OF_SCOPE.items():
        if reason not in enabled and pattern.search(text):
            return ScopeDecision("out_of_scope", reason, personal)
    return ScopeDecision("in_scope", None, personal)
