"""Citation checker for structured answers (AGENTS.md, rules 2 and 6).

The `answer` node returns sentences, each with the ids of the retrieved chunks that support
it. A sentence is kept only if:

1. it cites at least one chunk;
2. every cited id is one of the retrieved sources (no invented ids);
3. every figure it states (amounts, hours, durations, percentages, dates, article numbers)
   appears in the retrieved evidence: in the sources it cites or, when the figure comes
   from another retrieved chunk, rule or tool fact, that source is appended to the
   sentence's citations. A figure absent from ALL retrieved evidence drops the sentence.

Non-claim sentences (`role` "gap" or "clarify") are the clean slot for gap statements and
clarifying questions: they survive only figure-free, at most one of each role, and are forced
to `chunk_ids=()` so they never render a fake citation badge. They never count as supported
sentences for the abstain gate (`rag.abstain`).

Dropped sentences are reported with the reason; they are never shown. Figures are compared
after normalisation, and a figure matches when ANY plausible reading of it appears in the
evidence: `2 846,02 €`, `2.846,02 €` and `2,846.02` all read as 2846.02 (dot-thousands and
decimal-comma styles normalise like the English comma-thousands style; a bare `2.846` is
both 2846 and 2.846, so both readings are tried). Legal texts write small numbers in
words: French number words count as figures on both sides (`12` for "douze" in a source,
and "douze mois" in a generated sentence reads as 12; `120` for "cent vingt", `2000` for
"deux mille"), and English number words always match ("four years" = "quatre ans").
"(et) demi" adds a half ("deux ans et demi" = 2.5).
"un"/"une" read as 1 only before a unit ("un an"); alone they are the article "a". "neuf"
reads as 9 before a unit ("neuf mois") or inside a compound. Source labels and fiche ids
(S1, R2, T3, F2231) are identifiers, never figures.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

DropReason = Literal[
    "no_citation", "unknown_chunk", "figure_not_in_source", "duplicate_non_claim", "unsupported"
]
"""`duplicate_non_claim`: a second `gap` or `clarify` sentence (at most one of each survives).
`unsupported`: dropped by the optional two-tier entailment gate (`rag.entailment`), not by
this module."""

_SPACES = " " + chr(0x00A0) + chr(0x202F)
"""Space, no-break space and narrow no-break space (French thousands separators)."""
_EN_THOUSANDS = re.compile(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?")
"""English style: comma thousands, dot decimals (`2,846.02`)."""
_FR_THOUSANDS = re.compile(r"[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?")
"""French style: dot thousands, comma decimals (`2.846,02`, bare `2.846`)."""
_NUMBER = re.compile(
    rf"[1-9]\d{{0,2}}(?:,\d{{3}})+(?:\.\d+)?"
    rf"|[1-9]\d{{0,2}}(?:\.\d{{3}})+(?:,\d+)?"
    rf"|\d+(?:[{_SPACES}]\d{{3}})*(?:[.,]\d+)?"
)
_IDS = re.compile(r"\b(?:[SRT]\d{1,2}|F\d{3,5})\b", re.IGNORECASE)
"""Prompt labels (S1, R2, T3) and service-public fiche ids (F2231): identifiers, never
legal figures — their digits must not trip the citation check."""


@dataclass(frozen=True)
class AnswerSentence:
    text: str
    chunk_ids: tuple[str, ...]
    section: str | None = None
    style: Literal["prose", "bullet"] = "prose"
    role: Literal["claim", "gap", "clarify"] = "claim"
    """`claim` sentences go through the citation and figure gate unchanged. `gap` (what the
    retrieved sources do not cover) and `clarify` (one practical question asking for a concrete
    missing detail) survive only figure-free, uncited (`chunk_ids=()`), at most one of each."""


@dataclass(frozen=True)
class DroppedSentence:
    sentence: AnswerSentence
    reason: DropReason
    detail: str = ""


@dataclass(frozen=True)
class CheckedAnswer:
    kept: list[AnswerSentence]
    dropped: list[DroppedSentence]

    @property
    def cited_chunk_ids(self) -> list[str]:
        seen: dict[str, None] = {}
        for sentence in self.kept:
            seen.update(dict.fromkeys(sentence.chunk_ids))
        return list(seen)


_FR_SMALL = {
    "zéro": 0, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6,
    "sept": 7, "huit": 8, "dix": 10, "onze": 11, "douze": 12, "treize": 13,
    "quatorze": 14, "quinze": 15, "seize": 16, "vingt": 20, "vingts": 20, "trente": 30,
    "quarante": 40, "cinquante": 50, "soixante": 60,
}  # fmt: skip
_IN_COMPOUND = {"un": 1, "une": 1, "neuf": 9}
"""Ambiguous alone (article, adjective); numbers only inside a compound (vingt-et-un, dix-neuf)."""
_FR_MULT = {
    "cent": 100,
    "cents": 100,
    "mille": 1_000,
    "milles": 1_000,
    "million": 1_000_000,
    "millions": 1_000_000,
}
_FR_HEAD = "|".join(sorted({**_FR_SMALL, **_FR_MULT}, key=len, reverse=True))
_FR_TAIL = "|".join(sorted({**_FR_SMALL, **_IN_COMPOUND, **_FR_MULT}, key=len, reverse=True))
_WORD_NUMBER = re.compile(
    rf"(?<![\w-])(?:{_FR_HEAD})(?:[-\s](?:et[-\s])?(?:{_FR_TAIL}))*(?![\w-])",
    re.IGNORECASE,
)
"""French number-word phrases, compounds joined by `-`, `et` or a space (`cent vingt`)."""

_ONE_UNIT = re.compile(
    r"(?<![\w-])une?\s+(an|ans|année|mois|jour|semaine|heure|fois)(?![\w-])", re.IGNORECASE
)
"""`un an`, `une semaine`: "un" / "une" before a unit is the number 1."""
_NINE_UNIT = re.compile(
    r"(?<![\w-])neuf\s+(?:an|ans|année|années|mois|jour|jours|semaine|semaines|heure|heures"
    r"|fois)(?![\w-])",
    re.IGNORECASE,
)
"""`neuf mois`: "neuf" before a unit is the number 9 (alone it is the adjective "new")."""
_UN_MULT = re.compile(r"(?<![\w-])un\s+(?:cents?|milles?|millions?)(?![\w-])", re.IGNORECASE)
"""`un million`: "un" before a multiplier is a quantity (never the article)."""
_POUR_CENT = re.compile(r"\bpour\s+cents?\b", re.IGNORECASE)
"""`vingt pour cent` is a percentage, not "cent" the number 100."""
_DEMI = re.compile(r"\bdemi(?:e|es)?\b", re.IGNORECASE)
"""`(et) demi`: adds 0.5 to the figure before it (`deux ans et demi` = 2.5)."""

_EN_SMALL = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_EN_HEAD = "|".join(sorted(set(_EN_SMALL) - {"one"}, key=len, reverse=True))
_EN_ONES = "|".join(
    sorted(
        set(_EN_SMALL)
        - {
            "zero",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
            "thirty",
            "forty",
            "fifty",
            "sixty",
            "seventy",
            "eighty",
            "ninety",
        },
        key=len,
        reverse=True,
    )
)
_EN_WORD_NUMBER = re.compile(
    rf"(?<![\w-])(?:{_EN_HEAD})(?:[-\s](?:{_EN_ONES}))*(?![\w-])", re.IGNORECASE
)
"""English number words zero..ninety-nine (`twenty-one`), for bilingual EN answers."""
_EN_ONE_UNIT = re.compile(
    r"(?<![\w-])one\s+(?:year|years|month|months|week|weeks|day|days|hour|hours"
    r"|time|times)(?![\w-])",
    re.IGNORECASE,
)
"""`one year`: "one" before a unit is the number 1; alone it is the article "a"."""


def word_number(words: str) -> int:
    """`dix-huit` -> 18, `vingt-et-un` -> 21, `cent vingt` -> 120, `deux mille` -> 2000,
    `cent mille` -> 100000. Compounds may be joined by `-`, `et` or a space; multipliers
    (cent, mille, million) scale everything before them."""
    total, current, scale = 0, 0, 1
    previous = None
    for token in [t for t in re.split(r"[-\s]+", words.lower()) if t and t != "et"]:
        value = _FR_SMALL.get(token, _IN_COMPOUND.get(token))
        if value is not None:
            if token in ("vingt", "vingts") and previous == "quatre":
                value = 76  # quatre-vingt(s): the 4 already counted becomes 80
            current += value
        else:
            multiplier = _FR_MULT[token]
            if multiplier > scale:
                # Higher scale applies to everything before it: `cent mille` = 100 000.
                if current:
                    total = (total + current) * multiplier
                elif total:
                    total *= multiplier
                else:
                    total = multiplier
                scale = multiplier
            else:
                # Same or lower scale: multiply the group and add: `cinq cents` = 500.
                total += max(current, 1) * multiplier
            current = 0
        previous = token
    return total + current


def _en_word_number(words: str) -> int:
    """`twenty-one` -> 21, `ninety-nine` -> 99 (hyphen or space compounds)."""
    return sum(_EN_SMALL.get(token, 0) for token in re.split(r"[-\s]+", words.lower()))


def _plain(number: str) -> str:
    """Single-reading normalisation: separator spaces removed, decimal comma as a point."""
    compact = re.sub(f"[{_SPACES}]", "", number).replace(",", ".")
    if "." in compact:
        compact = compact.rstrip("0").rstrip(".")
    return compact.lstrip("0") or "0"


def _normalise(number: str) -> str:
    """The primary reading: thousands separators collapsed (`2.846,02` and `2,846.02` both
    give `2846.02`; a bare `2.846` reads as dot-thousands, `2846`)."""
    if _EN_THOUSANDS.fullmatch(number):
        return _plain(number.replace(",", ""))
    if _FR_THOUSANDS.fullmatch(number):
        return _plain(number.replace(".", "").replace(",", "."))
    return _plain(number)


def _candidates(number: str) -> frozenset[str]:
    """Every plausible reading of a number token. A token that fixes its own decimal
    separator (`2.846,02`, `2,846.02`, `2 846,02`) has one reading; a bare `2.846` is
    dot-thousands (2846) or a decimal (2.846), and a bare `2,846` is comma-thousands
    (2846) or a French decimal (2.846) — matching tries them all."""
    if _EN_THOUSANDS.fullmatch(number):
        readings = {number.replace(",", "")}
        if "." not in number and number.count(",") == 1:
            readings.add(_plain(number))  # French decimal reading: 2,846 = 2.846
        return frozenset(readings)
    if _FR_THOUSANDS.fullmatch(number):
        if "," in number:
            return frozenset({number.replace(".", "").replace(",", ".")})
        readings = {number.replace(".", "")}
        if number.count(".") == 1:
            readings.add(_plain(number))  # decimal reading: 2.846 = 2.846
        return frozenset(readings)
    return frozenset({_plain(number)})


def _halves(text: str, number_words: bool) -> set[str]:
    """`(et) demi` adds 0.5 to the closest figure before it: `2 ans et demi` -> 2.5,
    `deux ans et demi` -> 2.5 (word anchors only with `number_words`)."""
    if not _DEMI.search(text):
        return set()
    anchors: list[tuple[int, float]] = [
        (m.end(), float(_normalise(m.group(0)))) for m in _NUMBER.finditer(text)
    ]
    anchors.extend(
        (m.end(), float(_en_word_number(m.group(0)))) for m in _EN_WORD_NUMBER.finditer(text)
    )
    if number_words:
        anchors.extend(
            (m.end(), float(word_number(m.group(0)))) for m in _WORD_NUMBER.finditer(text)
        )
        for pattern, value in ((_ONE_UNIT, 1.0), (_NINE_UNIT, 9.0)):
            anchors.extend((m.end(), value) for m in pattern.finditer(text))
        anchors.extend((m.end(), float(word_number(m.group(0)))) for m in _UN_MULT.finditer(text))
    halves: set[str] = set()
    for m in _DEMI.finditer(text):
        # The closest figure before "demi" with no other digit in between.
        best_end, best_value = -1, None
        for end, value in anchors:
            if end <= m.start() and end > best_end and not re.search(r"\d", text[end : m.start()]):
                best_end, best_value = end, value
        if best_value is not None:
            halves.add(f"{best_value + 0.5:.1f}")
    return halves


def _figure_tokens(text: str, number_words: bool = False) -> list[tuple[str, frozenset[str]]]:
    """Every figure in `text` as `(primary reading, all plausible readings)`. Identifier
    tokens (prompt labels S1/R2/T3, fiche ids F2231) are stripped first: never figures.
    English number words always count (bilingual answers); French number words, and
    word anchors for halves, only with `number_words` (source texts and figure-checked
    sentences)."""
    cleaned = _IDS.sub(" ", text)
    tokens: list[tuple[str, frozenset[str]]] = [
        (_normalise(m.group(0)), _candidates(m.group(0))) for m in _NUMBER.finditer(cleaned)
    ]
    for m in _EN_WORD_NUMBER.finditer(cleaned):
        value = str(_en_word_number(m.group(0)))
        tokens.append((value, frozenset({value})))
    if _EN_ONE_UNIT.search(cleaned):
        tokens.append(("1", frozenset({"1"})))
    if number_words:
        words_only = _POUR_CENT.sub(" ", cleaned)
        for m in _WORD_NUMBER.finditer(words_only):
            value = str(word_number(m.group(0)))
            tokens.append((value, frozenset({value})))
        if _ONE_UNIT.search(words_only):
            tokens.append(("1", frozenset({"1"})))
        if _NINE_UNIT.search(words_only):
            tokens.append(("9", frozenset({"9"})))
        for m in _UN_MULT.finditer(words_only):
            value = str(word_number(m.group(0)))
            tokens.append((value, frozenset({value})))
    tokens.extend((half, frozenset({half})) for half in _halves(cleaned, number_words))
    return tokens


def figures(text: str, number_words: bool = False) -> set[str]:
    """Normalised numbers in `text`; with `number_words`, French number words too."""
    return {primary for primary, _ in _figure_tokens(text, number_words)}


def _pool_figures(text: str) -> set[str]:
    """Every plausible reading of every figure in a source text (French words included)."""
    pool: set[str] = set()
    for _, candidates in _figure_tokens(text, number_words=True):
        pool |= candidates
    return pool


def check(
    sentences: Sequence[AnswerSentence],
    chunks: Mapping[str, str],
    *,
    excluded_fallback_ids: Collection[str] = (),
) -> CheckedAnswer:
    """`chunks`: every retrieved source id -> its citable text (chunks, rules, tool facts;
    see `rag.faithfulness.citable_texts`). A figure must appear in a source the sentence
    cites; when only another retrieved source carries it, the highest-ranked covering source
    (preferring non-excluded in-regime sources and reusing already-added fallbacks) is appended
    to the sentence's citations. A figure absent from all retrieved sources drops the sentence."""
    pools = {source_id: _pool_figures(text) for source_id, text in chunks.items()}
    excluded = set(excluded_fallback_ids)
    kept: list[AnswerSentence] = []
    dropped: list[DroppedSentence] = []
    non_claim_seen: set[str] = set()
    for sentence in sentences:
        if sentence.role != "claim":
            # gap/clarify sentences are the clean non-claim slot: they may state a gap or ask
            # one practical question, but never carry a figure and never a fake citation
            # badge — surviving ones are forced to `chunk_ids=()`.
            if figures(sentence.text, number_words=True):
                dropped.append(DroppedSentence(sentence, "figure_not_in_source"))
                continue
            if sentence.role in non_claim_seen:
                dropped.append(DroppedSentence(sentence, "duplicate_non_claim"))
                continue
            non_claim_seen.add(sentence.role)
            kept.append(replace(sentence, chunk_ids=()))
            continue
        if not sentence.chunk_ids:
            dropped.append(DroppedSentence(sentence, "no_citation"))
            continue
        unknown = [i for i in sentence.chunk_ids if i not in chunks]
        if unknown:
            dropped.append(DroppedSentence(sentence, "unknown_chunk", ", ".join(unknown)))
            continue
        cited = set().union(*(pools[i] for i in sentence.chunk_ids))
        missing = [
            (primary, readings)
            for primary, readings in _figure_tokens(sentence.text, number_words=True)
            if not readings & cited
        ]
        if not missing:
            kept.append(sentence)
            continue
        # The figure may come from a retrieved source the sentence forgot to cite: keep the
        # sentence and cite that source too. Only a figure absent from ALL retrieved
        # evidence is unsupported.
        supporting: list[str] = []
        absent: list[str] = []
        for primary, readings in missing:
            # Prefer a fallback source already chosen for this sentence, then the highest-ranked
            # non-excluded source, and only fall back to excluded (out-of-regime) sources if no
            # in-regime source carries the figure. Prevents stuffing every chunk mentioning "1".
            already = [s for s in supporting if readings & pools[s]]
            if already:
                continue
            preferred = [
                source_id
                for source_id, pool in pools.items()
                if source_id not in excluded and readings & pool
            ]
            if preferred:
                best = preferred[0]
                if best not in sentence.chunk_ids:
                    supporting.append(best)
                continue
            fallback_any = [source_id for source_id, pool in pools.items() if readings & pool]
            if fallback_any:
                best = fallback_any[0]
                if best not in sentence.chunk_ids:
                    supporting.append(best)
            else:
                absent.append(primary)
        if absent:
            dropped.append(
                DroppedSentence(sentence, "figure_not_in_source", ", ".join(sorted(set(absent))))
            )
            continue
        merged = tuple(dict.fromkeys((*sentence.chunk_ids, *dict.fromkeys(supporting))))
        kept.append(replace(sentence, chunk_ids=merged))
    return CheckedAnswer(kept, dropped)


_SUMMARY_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sanitise_summary(
    summary: str | None,
    supported_chunks: Mapping[str, str],
    *,
    has_claims: bool,
    max_chars: int = 850,
) -> str | None:
    """Deterministic Rule 2 / Rule 6 guard on the friendly `summary` layer.

    `supported_chunks` MUST contain ONLY sources cited by surviving `claim` sentences. Any
    summary sentence that states a figure absent from those surviving sources is dropped while
    preserving clean paragraph breaks (`\n\n`); returns None when no claims survived or no
    clean summary sentence remains.
    """
    if not summary or not has_claims:
        return None
    normalised = summary.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalised:
        return None
    pool: set[str] = set()
    for text in supported_chunks.values():
        pool |= _pool_figures(text)
    paragraphs: list[list[str]] = []
    for raw_para in re.split(r"\n+", normalised):
        cleaned = re.sub(r"[ \t]+", " ", raw_para).strip()
        if not cleaned:
            continue
        para_kept: list[str] = []
        for raw_sent in _SUMMARY_SENTENCE_SPLIT.split(cleaned):
            sent = raw_sent.strip()
            if not sent:
                continue
            tokens = _figure_tokens(sent, number_words=True)
            if any(not (readings & pool) for _, readings in tokens):
                continue
            para_kept.append(sent)
        if para_kept:
            paragraphs.append(para_kept)
    if not paragraphs:
        return None
    out_paragraphs: list[str] = []
    total = 0
    for para in paragraphs:
        para_out: list[str] = []
        para_sep = 2 if out_paragraphs else 0
        for sent in para:
            sent_sep = 1 if para_out else para_sep
            extra = len(sent) + sent_sep
            if (out_paragraphs or para_out) and total + extra > max_chars:
                break
            para_out.append(sent)
            total += extra
        if para_out:
            out_paragraphs.append(" ".join(para_out))
        if len(para_out) < len(para):
            break
    return "\n\n".join(out_paragraphs) if out_paragraphs else None
