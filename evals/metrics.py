"""Deterministic eval metrics: retrieval metrics over a ranked list of retrieved chunks, at
source level, and the user-voice check on answer follow-ups (D-031).

A source is cited when any of its chunks is retrieved, so chunk hits are first reduced to the
ordered list of distinct sources. Ranks are 1-based. A metric that does not apply to an item
(e.g. recall for a question with no expected source) is `None` and is left out of the means.
"""

import math
import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import mean

# D-031 §2: `follow_ups` are user voice — self-contained search queries a user could click.
# Assistant-to-user intake/clarification phrasing is forbidden there (context collection
# happens in the answer prose or through `missing_context`), so these patterns flag a
# follow-up that reads as the assistant interviewing the user.
INTAKE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"quel type de titre",
        r"de quelle nationalit[ée]",
        r"quelle est votre",
        r"souhaitez[- ]vous",
        r"pouvez[- ]vous pr[ée]ciser",
        r"dans quelle ville",
        r"what type of permit",
        r"what is your nationality",
        r"which city do you",
        r"could you specify",
    )
)


def intake_phrasing(follow_up: str) -> bool:
    """True when a follow-up uses assistant-to-user intake/clarification phrasing (FR/EN)."""
    return any(pattern.search(follow_up) for pattern in INTAKE_PATTERNS)


def follow_up_voice_violations(follow_ups: Sequence[str]) -> list[str]:
    """The follow-ups that break the user-voice rule (D-031 §2), in order."""
    return [follow_up for follow_up in follow_ups if intake_phrasing(follow_up)]


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    source_ref: str
    """`{source_type}:{source_id}` of the chunk."""
    score: float
    """Similarity (higher is closer)."""


def source_ranking(hits: Iterable[Hit]) -> list[str]:
    """Distinct source references in order of first appearance."""
    seen: dict[str, None] = {}
    for hit in hits:
        seen.setdefault(hit.source_ref, None)
    return list(seen)


def recall_at_k(ranking: Sequence[str], expected: Sequence[str], k: int) -> float | None:
    """Share of the expected sources found in the top `k` sources."""
    if not expected:
        return None
    top = set(ranking[:k])
    return sum(1 for ref in expected if ref in top) / len(expected)


def ndcg_at_k(ranking: Sequence[str], expected: Sequence[str], k: int) -> float | None:
    """Binary-relevance NDCG@k over distinct retrieved sources; None when `expected` is empty."""
    if not expected or k <= 0:
        return None
    wanted = set(expected)
    dcg = sum(
        1.0 / math.log2(rank + 1) for rank, ref in enumerate(ranking[:k], start=1) if ref in wanted
    )
    ideal_hits = min(len(wanted), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg > 0 else 0.0


def first_rank(ranking: Sequence[str], expected: Sequence[str]) -> int | None:
    """Rank of the first expected source retrieved, or None if none is retrieved."""
    wanted = set(expected)
    return next((i for i, ref in enumerate(ranking, start=1) if ref in wanted), None)


def reciprocal_rank(ranking: Sequence[str], expected: Sequence[str]) -> float | None:
    if not expected:
        return None
    rank = first_rank(ranking, expected)
    return 0.0 if rank is None else 1.0 / rank


def right_source_wins(
    ranking: Sequence[str], expected: Sequence[str], winning: str | None
) -> bool | None:
    """True when the governing source is retrieved and ranks above every other expected
    source (precedence cases, D-009); None when the item has no governing source."""
    if winning is None:
        return None
    winner_rank = first_rank(ranking, [winning])
    return winner_rank is not None and winner_rank == first_rank(ranking, expected)


def mean_of(values: Iterable[float | bool | None]) -> float | None:
    """Mean of the applicable values (booleans count as 0/1); None when none applies."""
    present = [float(v) for v in values if v is not None]
    return mean(present) if present else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile (`q` in 0..100)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def bootstrap_ci(
    values: Iterable[float | bool | None],
    *,
    resamples: int = 1000,
    confidence: float = 0.95,
    seed: int = 42,
) -> dict[str, float] | None:
    """Percentile bootstrap confidence interval over applicable (non-None) values."""
    present = [float(v) for v in values if v is not None]
    if not present:
        return None
    point = mean(present)
    if len(present) == 1:
        return {"mean": round(point, 4), "low": round(point, 4), "high": round(point, 4), "n": 1}
    rng = random.Random(seed)
    n = len(present)
    means = sorted(mean(rng.choices(present, k=n)) for _ in range(resamples))
    alpha = (1.0 - confidence) / 2.0
    low = means[max(0, math.floor(alpha * resamples))]
    high = means[min(resamples - 1, math.ceil((1.0 - alpha) * resamples) - 1)]
    return {"mean": round(point, 4), "low": round(low, 4), "high": round(high, 4), "n": n}
