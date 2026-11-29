"""Read-only rules tool: sourced figures, deadlines, fees and documents (build step 5, D-027).

The `eligibility` node calls `RulesTool.lookup`. A question is matched to rule topics (what is
asked: hours, fees, deadlines...) and permits (which card) with French and English patterns.
Rows are scoped like retrieval: Algerian rows for an Algerian national, general rows otherwise
(the agreement governs Algerian residence rights). Selection, first non-empty step wins:

1. rows whose topic is asked and, when the question names permits, whose permit is named;
2. when a specific permit is named (anything more precise than "student"): that permit's rows,
   whatever their topic ("what is the talent card?" gets its salary and duration rows); when
   only "student" is named and no topic is asked: the student rows;
3. rows of an asked topic that compares permits (`CROSS_PERMIT_TOPICS`): "is there a minimum
   salary to change status?" gets the salary rows of every permit.

Selected rows are ranked by permit precision, then by the words they share with the question,
and capped at `MAX_ROWS`. Only verified rows are used unless `include_unverified` is set
(evaluation of drafts). The tool only reads: one SELECT on `rules`.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from db.models import Rule

MAX_ROWS = 5


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


TOPICS: dict[str, re.Pattern[str]] = {
    "work_limit": _rx(r"\bheures?\b", r"\bhours?\b", r"\btravaill", r"\bwork(ing)?\b"),
    "resources": _rx(
        r"\bressources\b", r"\bresources\b", r"moyens d'existence", r"\bfinanc", r"\bmoney\b"
    ),
    "deadline": _rx(
        r"\bquand\b",
        r"\bd[ée]lai",
        r"\bwhen\b",
        r"\bdeadline",
        r"date limite",
        r"\bavant (la )?fin\b",
        r"\bbefore\b",
        r"\bexpir",
    ),
    "fee": _rx(
        r"\bco[ûu]t",
        r"\bcombien co[ûu]te",
        r"\bprix\b",
        r"\btarif",
        r"\btaxe",
        r"\btimbre",
        r"\bfees?\b",
        r"\bcosts?\b",
        r"\bprice\b",
    ),
    "duration": _rx(
        r"\bdur[ée]e\b", r"\bvalable\b", r"\bvalidit", r"how long", r"\bduration\b", r"valid for"
    ),
    "salary_threshold": _rx(
        r"\bsalaire", r"\br[ée]mun[ée]ration", r"\bsalary", r"\bminimum\b", r"\bseuil", r"threshold"
    ),
    "residence_requirement": _rx(
        r"r[ée]sidence ininterrompue",
        r"certificat de r[ée]sidence de 10 ans",
        r"\b10 ans\b",
        r"\bdix ans\b",
        r"10-year",
        r"ten-year",
    ),
    "internship": _rx(r"\bstages?\b", r"\binternships?\b", r"\bstagiaire", r"\bgratification"),
    "documents": _rx(r"\bdocuments?\b", r"\bpi[èe]ces\b", r"\bjustificatifs?\b", r"\bpapers\b"),
}

PERMITS: dict[str, re.Pattern[str]] = {
    "vls_ts_etudiant": _rx(
        r"\bvls-ts\b", r"visa (de )?long s[ée]jour", r"long-stay", r"\bvalid(er|ate)\b"
    ),
    "cst_etudiant": _rx(r"\b[ée]tudiants?\b", r"\bstudents?\b"),
    "csp_etudiant": _rx(r"pluriannuel", r"multi-year"),
    "rece": _rx(
        r"recherche d'emploi",
        r"cr[ée]ation d'entreprise",
        r"job[- ]search",
        r"create a company",
        r"after graduating",
        r"fini mes [ée]tudes",
        r"fini mon master",
        r"apr[èe]s (mes|ses) [ée]tudes",
    ),
    "cst_salarie": _rx(
        r"\bsalari[ée]",
        r"\bemployee\b",
        r"changement de statut",
        r"change of status",
        r"promesse d'embauche",
    ),
    "csp_salarie": _rx(r"pluriannuel", r"multi-year"),
    "talent_salarie_qualifie": _rx(r"\btalent\b"),
    "stage_etudiant": _rx(r"\bstages?\b", r"\binternships?\b"),
    "cr_etudiant": _rx(r"\b[ée]tudiants?\b", r"\bstudents?\b"),
    "cr_salarie": _rx(
        r"\bsalari[ée]", r"offre d'emploi", r"\bemployee\b", r"changement de statut", r"job offer"
    ),
    "cr_10_ans": _rx(r"\b10 ans\b", r"\bdix ans\b", r"10-year", r"ten-year"),
}


@dataclass(frozen=True)
class Match:
    topics: frozenset[str]
    permits: frozenset[str]


def match(question: str) -> Match:
    return Match(
        frozenset(t for t, rx in TOPICS.items() if rx.search(question)),
        frozenset(p for p, rx in PERMITS.items() if rx.search(question)),
    )


@dataclass(frozen=True)
class RuleRow:
    id: str
    permit: str
    nationality_scope: str
    topic: str
    label_fr: str
    label_en: str
    value: str
    quote: str
    source_type: str
    source_id: str
    source_title: str
    url: str
    source_checked_at: datetime | None
    verified_at: date | None

    @property
    def ref(self) -> str:
        return f"rule:{self.id}"

    @property
    def source_ref(self) -> str:
        return f"{self.source_type}:{self.source_id}"

    def label(self, lang: Literal["fr", "en"]) -> str:
        return self.label_fr if lang == "fr" else self.label_en

    def text(self, lang: Literal["fr", "en"] = "fr") -> str:
        """What the model sees and the citation checker reads."""
        return f"{self.label(lang)}: {self.value}\n{self.source_title}: « {self.quote} »"


GENERIC_PERMITS = frozenset({"cst_etudiant", "cr_etudiant"})
"""Permits matched by the word "student" alone: too broad to select rows without a topic when a
more precise permit is also named."""
CROSS_PERMIT_TOPICS = frozenset({"salary_threshold"})
"""Topics whose rows are compared across permits (step 3 of the selection)."""
_WORD = re.compile(r"[a-z0-9]+")
_PREFIX = 5
_MIN_WORD = 4


def terms(text: str) -> frozenset[str]:
    """Accent-free word prefixes (5 letters) of the words of at least 4 letters: a crude,
    language-agnostic stem (`renouvellement` and `renouveler` share `renou`)."""
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return frozenset(w[:_PREFIX] for w in _WORD.findall(plain) if len(w) >= _MIN_WORD)


def _row_terms(row: RuleRow) -> frozenset[str]:
    return terms(f"{row.label_fr} {row.label_en} {row.value}")


def select_rows(
    rows: Sequence[RuleRow], found: Match, algerian: bool, question: str = ""
) -> list[RuleRow]:
    scope = "algerian" if algerian else "all"
    scoped = [r for r in rows if r.nationality_scope == scope]
    specific = found.permits - GENERIC_PERMITS
    generic = found.permits & GENERIC_PERMITS

    def tier(row: RuleRow) -> int:
        return 2 if row.permit in specific else 1 if row.permit in generic else 0

    on_topic = [r for r in scoped if r.topic in found.topics]
    selected = [r for r in on_topic if tier(r)] if found.permits else on_topic
    if not selected and specific:
        selected = [r for r in scoped if r.permit in specific]
    if not selected and generic and not found.topics:
        selected = [r for r in scoped if r.permit in generic]
    if not selected:
        selected = [r for r in on_topic if r.topic in CROSS_PERMIT_TOPICS]
    asked = terms(question)
    ranked = sorted(selected, key=lambda r: (-tier(r), -len(asked & _row_terms(r)), r.id))
    return ranked[:MAX_ROWS]


@dataclass
class RulesTool:
    engine: Engine
    include_unverified: bool = False

    def lookup(self, question: str, algerian: bool) -> list[RuleRow]:
        found = match(question)
        if not found.topics and not found.permits:
            return []
        query = select(Rule).order_by(Rule.id)
        if not self.include_unverified:
            query = query.where(Rule.verified_at.is_not(None))
        with Session(self.engine) as session:
            rows = [_row(r) for r in session.execute(query).scalars()]
        return select_rows(rows, found, algerian, question)


def _row(rule: Rule) -> RuleRow:
    return RuleRow(
        id=rule.id,
        permit=rule.permit,
        nationality_scope=rule.nationality_scope,
        topic=rule.topic,
        label_fr=rule.label_fr,
        label_en=rule.label_en,
        value=rule.value,
        quote=rule.quote,
        source_type=rule.source_type,
        source_id=rule.source_id,
        source_title=rule.source_title,
        url=rule.url,
        source_checked_at=rule.source_checked_at,
        verified_at=rule.verified_at,
    )
