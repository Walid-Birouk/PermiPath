"""Read-only rules tool: sourced figures, deadlines, fees and documents (D-027).

The `eligibility` node calls `RulesTool.lookup`. A question is matched to rule topics (what is
asked: hours, fees, deadlines...) and permits (which card) with French and English patterns.
Rows are scoped like retrieval, per the governing regime (`sources/regimes.yaml`):

- `algerian`: Algerian rows only (complete exclusivity — the 1968 agreement governs);
- `tunisian` / `moroccan`: the union of regime-specific and general rows, with regime-specific
  rows ranked ahead of general ones (partial exclusivity — the agreement overrides CESEDA on
  the provisions it covers, CESEDA governs the rest);
- `eu_eea`: EU/EEA-scoped rows only; general CESEDA rows are never shown to an EU/EEA/Swiss
  national (free movement governs — non-EU CESEDA permits do not apply);
- `all` / legacy two-argument call: `algerian` rows for an Algerian national, general rows
  otherwise.

Selection, first non-empty step wins:

1. rows whose topic is asked and, when the question names permits, whose permit is named;
2. when a specific permit is named (anything more precise than "student"): that permit's rows,
   whatever their topic ("what is the talent card?" gets its salary and duration rows); when
   only "student" is named and no topic is asked: the student rows;
3. rows of an asked topic that compares permits (`CROSS_PERMIT_TOPICS`): "is there a minimum
   salary to change status?" gets the salary rows of every permit.

Selected rows are ranked by nationality scope (regime-specific before general), then by permit
precision, then by the words they share with the question, and capped at `MAX_ROWS`. Only
verified rows are used unless `include_unverified` is set (evaluation of drafts). The tool
only reads: one SELECT on `rules`.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from db.models import Rule

MAX_ROWS = 5

NATIONALITY_SCOPES = frozenset({"all", "algerian", "tunisian", "moroccan", "eu_eea"})
"""Scopes a rules row (and a lookup) can carry; mirrors `db.models.NATIONALITY_SCOPES`."""


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


TOPICS: dict[str, re.Pattern[str]] = {
    "work_limit": _rx(
        r"\bheures?\b",
        r"\bhours?\b",
        r"\btravaill",
        r"\bwork(ing)?\b",
        r"mi-temps",
        r"temps partiel",
        r"part-time",
        r"(work|working) time",
        r"switch\w*\s+employer",
        r"chang\w*\s+(d'|de\s+)?employeur",
        r"new\s+employer",
        r"nouvel\s+employeur",
    ),
    "resources": _rx(
        r"\bressources\b",
        r"\bresources\b",
        r"moyens d'existence",
        r"\bfinanc",
        r"\bmoney\b",
        r"\bmoyens\b",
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
        r"jusqu'à quand",
        r"\bby when\b",
        r"\bhow soon\b",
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
        r"\bfrais\b",
        r"\bhow much\b",
    ),
    "duration": _rx(
        r"\bdur[ée]e",
        r"\bvalable\b",
        r"\bvalide\b",
        r"\bvalidit",
        r"combien de temps",
        r"how long",
        r"\bduration\b",
        r"valid for",
        r"validity",
        r"\bann[ée]es?\b",
        r"\byears?\b",
        r"\bans\b",
        r"\bmois\b",
        r"\bmonths?\b",
        r"\bunemploy",
        r"\bch[ôo]mage\b",
        r"\bare\b",
        r"perte\s+d'emploi",
        r"\blayoff",
        r"licenciement",
        r"france\s+travail",
    ),
    "salary_threshold": _rx(
        r"\bsalaire",
        r"\br[ée]mun[ée]ration",
        r"\bsmic\b",
        r"\bsalary",
        r"\bminimum\b",
        r"\bseuil",
        r"threshold",
        r"\bincome\b",
        r"\bressources?\b",
    ),
    "residence_requirement": _rx(
        r"r[ée]sidence ininterrompue",
        r"certificat de r[ée]sidence de 10 ans",
        r"r[ée]sider",
        r"r[ée]sidence",
        r"vivre en france",
        r"live in france",
        r"stay(?:ed)? in france",
        r"\bann[ée]e",
        r"\b10 ans\b",
        r"\bdix ans\b",
        r"10-year",
        r"ten-year",
        r"naturalis",
        r"nationalit[ée]",
        r"citoyennet[ée]",
        r"citizenship",
        r"\bmaster\b",
        r"dipl[ôo]me",
        r"long[- ]term",
        r"carte de r[ée]sident",
        r"\bmari[ée]",
        r"\bmarried\b",
        r"\bmariage\b",
        r"\bmarriage\b",
        r"\bpermanent\b",
    ),
    "internship": _rx(r"\bstages?\b", r"\binternships?\b", r"\bstagiaire", r"\bgratification"),
    "documents": _rx(r"\bdocuments?\b", r"\bpi[èe]ces\b", r"\bjustificatifs?\b", r"\bpapers\b"),
    "language_requirement": _rx(
        r"niveau (de|en) langue",
        r"niveau (de|en) fran[çc]ais",
        r"connaissance (suffisante )?(de la|du) fran",
        r"french (level|language|proficiency|test|diploma)",
        r"\b[ab][12]\b",
        r"\btcf\b",
        r"\btef\b",
        r"\blangue\b",
        r"\blanguage\b",
        r"assimilation",
    ),
    "family_resources": _rx(
        r"regroupement",
        r"reunification",
        r"accueillir (ma|ta|sa|votre|leur) famille",
    ),
    "contract_duration": _rx(
        r"\bcdd\b",
        r"\bcdi\b",
        r"contrat [àa] dur[ée]e",
        r"contract (duration|type|length)",
        r"duration of (the )?contract",
    ),
}

PERMITS: dict[str, re.Pattern[str]] = {
    "vls_ts_etudiant": _rx(
        r"\bvls-ts\b", r"visa (de )?long s[ée]jour", r"long-stay", r"\bvalid(er|ate)\b"
    ),
    "cst_etudiant": _rx(r"\b[ée]tudiants?\b", r"\bstudents?\b"),
    "csp_etudiant": _rx(r"pluriannuel", r"multi-year"),
    "rece": _rx(
        r"\brece\b",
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
    "carte_bleue_europeenne": _rx(r"carte bleue", r"blue card"),
    "talent_chercheur": _rx(
        r"\bchercheur\b", r"\bresearcher\b", r"convention d'accueil", r"hosting agreement"
    ),
    "visiteur": _rx(r"\bvisiteur\b", r"\bvisitor\b"),
    "vpf": _rx(r"vie priv[ée]e et familiale", r"private and family"),
    "regroupement_familial": _rx(r"regroupement familial", r"family reunification"),
    "naturalisation": _rx(
        r"naturalis",
        r"nationalit[ée] fran[çc]aise",
        r"french (nationality|citizenship)",
        r"\bcitizenship\b",
    ),
    "entrepreneur": _rx(r"entrepreneur", r"profession lib[ée]rale", r"liberal profession"),
    "cr_ld_ue": _rx(r"longue dur[ée]e", r"long-term residen", r"long-term EU residen"),
    "eu_family": _rx(
        r"famille d'un (europ[ée]en|citoyen)",
        r"membre de la famille",
        r"family member",
    ),
    "eu_citizen": _rx(
        r"citoyen europ[ée]en",
        r"europ[ée]en(?:ne)?s?\b",
        r"\bue\s*/\s*eee\b",
        r"\beu\s*/\s*eea\b",
        r"\beu\s+citizen",
        r"\beuropean\s+(citizen|student|worker|national)",
        r"\beea\b",
        r"\bswiss\b",
        r"\bsuisse\b",
    ),
    "cr_tunisien_10_ans": _rx(
        r"\bdix ans\b", r"\b10 ans\b", r"10-year", r"ten-year", r"conjoint tunisien"
    ),
    "cr_marocain_10_ans": _rx(
        r"\bdix ans\b", r"\b10 ans\b", r"10-year", r"ten-year", r"salari[ée] marocain"
    ),
    "cst_travailleur_temporaire": _rx(r"travailleur temporaire", r"temporary worker"),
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


STAGE_LOCKED_TOPICS = frozenset({"deadline", "work_limit"})
"""Procedural topics bound to one journey stage: when the stage is known (explicit request or
inferred), a row of one of these topics is selected only when its own stage matches. This keeps
the student-permit 2-working-day pre-hiring verification (`working`) from bleeding into a
first-time change of status (`job_offer`) or a renewal."""

CROSS_STAGE_TOPICS = frozenset({"fee", "salary_threshold", "duration"})
"""Permit-intrinsic topics valid across stages (a fee applies at first issue and at renewal):
their rows are never dropped by the stage, only softly ranked after stage-matching rows."""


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
    stage: str = ""
    """Journey stage the row belongs to (`rules.yaml` `stage`); empty for legacy rows."""
    value_en: str | None = None
    """Verified English rendering of `value` (`rules.yaml` `value_en`); falls back to regex."""

    @property
    def ref(self) -> str:
        return f"rule:{self.id}"

    @property
    def source_ref(self) -> str:
        return f"{self.source_type}:{self.source_id}"

    def label(self, lang: Literal["fr", "en"]) -> str:
        return self.label_fr if lang == "fr" else self.label_en

    def display_value(self, lang: Literal["fr", "en"] = "fr") -> str:
        if lang == "en" and self.value_en:
            return self.value_en
        return localize_rule_value(self.value, lang)

    def text(self, lang: Literal["fr", "en"] = "fr") -> str:
        """What the model sees and the citation checker reads."""
        return (
            f"{self.label(lang)}: {self.display_value(lang)}\n{self.source_title}: « {self.quote} »"
        )


_EN_VALUE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\bdroit de timbre de\s+(\d[\d\s.,]*\s*€)", r"\1 stamp duty"),
    (r"\btaxe de\s+(\d[\d\s.,]*\s*€)", r"\1 tax"),
    (r"\bau minimum\b", "at least"),
    (r"\bau moins égales à\b", "at least"),
    (r"\bau moins\b", "at least"),
    (r"\bau maximum\b", "at most"),
    (r"\bmaximum\b", "max"),
    (r"\bpar mois\b", "per month"),
    (r"\bpar an\b", "per year"),
    (r"\bsoit\b", "i.e."),
    (r"\bdans les\s+(\d+)\s+derniers mois\b", r"in the last \1 months"),
    (r"\bdurée du contrat de travail, dans la limite de\b", "duration of the work contract, up to"),
    (
        r"\brenouvelée pour une durée équivalente à celle des droits acquis "
        r"à l'allocation d'assurance chômage\b",
        "renewed for the duration of acquired unemployment-insurance rights",
    ),
    (r"\bdu code du travail\b", "of the Labour Code"),
    (r"\bjours\b", "days"),
    (r"\bheures\b", "hours"),
    (r"\bmois\b", "months"),
    (r"\bans\b", "years"),
    (r"\bun an\b", "1 year"),
    (r"\bgratuit(?:e|s)?\b", "free of charge"),
    (r"\bdont\b", "including"),
    (r"\bnon remboursables\b", "non-refundable"),
    (r"\bou\b", "or"),
)


def localize_rule_value(value: str, lang: Literal["fr", "en"]) -> str:
    """Translate recurring French administrative value phrases into English while keeping
    every figure 100% verbatim (AGENTS.md, rule 6). French values are returned unchanged."""
    if lang == "fr":
        return value
    out = value
    for pattern, repl in _EN_VALUE_REPLACEMENTS:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)
    return out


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
    return terms(f"{row.label_fr} {row.label_en} {row.value} {row.value_en or ''}")


def resolve_scope(algerian: bool, nationality_scope: str | None) -> str:
    """The nationality scope a lookup selects rows for: an explicit regime scope wins, an
    unknown or absent scope falls back to the legacy two-argument behaviour."""
    if nationality_scope in NATIONALITY_SCOPES:
        return str(nationality_scope)
    return "algerian" if algerian else "all"


def _scoped_rows(rows: Sequence[RuleRow], scope: str) -> list[RuleRow]:
    """Rows visible under a scope (see the module docstring for the regime doctrine)."""
    if scope in ("all", "algerian"):
        return [r for r in rows if r.nationality_scope == scope]
    if scope == "eu_eea":
        # Free movement governs: general CESEDA rows never apply to an EU/EEA/Swiss national.
        return [r for r in rows if r.nationality_scope == "eu_eea"]
    return [r for r in rows if r.nationality_scope in (scope, "all")]


def select_rows(
    rows: Sequence[RuleRow],
    found: Match,
    algerian: bool,
    question: str = "",
    *,
    nationality_scope: str | None = None,
    stage: str | None = None,
) -> list[RuleRow]:
    scope = resolve_scope(algerian, nationality_scope)
    scoped = _scoped_rows(rows, scope)
    specific = found.permits - GENERIC_PERMITS
    generic = found.permits & GENERIC_PERMITS

    def tier(row: RuleRow) -> int:
        return 2 if row.permit in specific else 1 if row.permit in generic else 0

    def scope_rank(row: RuleRow) -> int:
        """Regime-specific rows are ranked ahead of general ones (partial exclusivity)."""
        return 1 if row.nationality_scope == scope else 0

    def soft_stage_rank(row: RuleRow) -> int:
        """Cross-stage rows of the same permit rank ahead when their stage matches; rows of
        stage-locked topics are filtered, not ranked (see below)."""
        return 1 if (stage is None or not row.stage or row.stage == stage) else 0

    on_topic = [r for r in scoped if r.topic in found.topics]
    selected = [r for r in on_topic if tier(r)] if found.permits else on_topic
    if not selected and specific:
        selected = [r for r in scoped if r.permit in specific]
    if not selected and generic and not found.topics:
        selected = [r for r in scoped if r.permit in generic]
    if not selected:
        selected = [r for r in on_topic if r.topic in CROSS_PERMIT_TOPICS]
    if stage:
        # Stage-locked procedural topics fire only on their own stage; cross-stage topics
        # (fee, salary_threshold, duration) are kept and softly ranked instead.
        selected = [
            r
            for r in selected
            if r.topic not in STAGE_LOCKED_TOPICS or not r.stage or r.stage == stage
        ]
    asked = terms(question)
    ranked = sorted(
        selected,
        key=lambda r: (
            -scope_rank(r),
            -(soft_stage_rank(r) if r.topic in CROSS_STAGE_TOPICS else 1),
            -tier(r),
            -len(asked & _row_terms(r)),
            r.id,
        ),
    )
    return ranked[:MAX_ROWS]


def _allowed_scopes(scope: str) -> tuple[str, ...]:
    """Nationality scopes a lookup may select rows from: the exact `_scoped_rows` doctrine,
    applied as a SQL `WHERE` prefilter so invisible rows are never even fetched."""
    if scope in ("all", "algerian", "eu_eea"):
        return (scope,)
    return (scope, "all")


class RulesLookup(Protocol):
    """What the graph and the eligibility endpoint need from a rules tool."""

    def lookup(
        self,
        question: str,
        algerian: bool,
        *,
        nationality_scope: str | None = None,
        stage: str | None = None,
    ) -> list[RuleRow]: ...


def scoped_lookup(
    rules: RulesLookup,
    question: str,
    algerian: bool,
    nationality_scope: str | None = None,
    stage: str | None = None,
) -> list[RuleRow]:
    """Regime- and stage-aware lookup with a legacy fallback: a tool that does not accept
    `nationality_scope` or `stage` (an older deployment, a two-argument test fake) is called
    without the unsupported keyword, so it still returns its rows."""
    try:
        return rules.lookup(question, algerian, nationality_scope=nationality_scope, stage=stage)
    except TypeError:
        pass
    try:
        return rules.lookup(question, algerian, nationality_scope=nationality_scope)
    except TypeError:
        return rules.lookup(question, algerian)


@dataclass
class RulesTool:
    engine: Engine
    include_unverified: bool = False

    def lookup(
        self,
        question: str,
        algerian: bool = False,
        *,
        nationality_scope: str | None = None,
        stage: str | None = None,
    ) -> list[RuleRow]:
        found = match(question)
        if not found.topics and not found.permits:
            return []
        scope = resolve_scope(algerian, nationality_scope)
        query = select(Rule).order_by(Rule.id)
        if not self.include_unverified:
            query = query.where(Rule.verified_at.is_not(None))
        query = query.where(Rule.nationality_scope.in_(_allowed_scopes(scope)))
        with Session(self.engine) as session:
            rows = [_row(r) for r in session.execute(query).scalars()]
        return select_rows(
            rows, found, algerian, question, nationality_scope=nationality_scope, stage=stage
        )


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
        stage=rule.stage or "",
        value_en=rule.value_en,
    )
