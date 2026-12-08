"""Retrieval metrics (`evals.metrics`) and the user-voice follow-up check (D-031)."""

import pytest

from evals.metrics import (
    Hit,
    bootstrap_ci,
    first_rank,
    follow_up_voice_violations,
    intake_phrasing,
    mean_of,
    ndcg_at_k,
    percentile,
    recall_at_k,
    reciprocal_rank,
    right_source_wins,
    source_ranking,
)

RANKING = ["fact_sheet:A", "law:B", "treaty:C", "fact_sheet:D"]


def test_source_ranking_keeps_first_appearance_of_each_source() -> None:
    hits = [Hit("a0", "fact_sheet:A", 0.9), Hit("b0", "law:B", 0.8), Hit("a1", "fact_sheet:A", 0.7)]
    assert source_ranking(hits) == ["fact_sheet:A", "law:B"]


def test_recall_at_k() -> None:
    assert recall_at_k(RANKING, ["law:B", "fact_sheet:D"], 2) == 0.5
    assert recall_at_k(RANKING, ["law:B", "fact_sheet:D"], 4) == 1.0
    assert recall_at_k(RANKING, [], 5) is None


def test_first_and_reciprocal_rank() -> None:
    assert first_rank(RANKING, ["treaty:C", "fact_sheet:D"]) == 3
    assert reciprocal_rank(RANKING, ["treaty:C"]) == pytest.approx(1 / 3)
    assert reciprocal_rank(RANKING, ["law:Z"]) == 0.0
    assert first_rank(RANKING, ["law:Z"]) is None
    assert reciprocal_rank(RANKING, []) is None


def test_right_source_wins_when_governing_source_ranks_first_among_expected() -> None:
    expected = ["treaty:C", "fact_sheet:D"]
    assert right_source_wins(RANKING, expected, "treaty:C") is True
    assert right_source_wins(RANKING, expected, "fact_sheet:D") is False
    assert right_source_wins(RANKING, ["law:Z"], "law:Z") is False
    assert right_source_wins(RANKING, expected, None) is None


def test_mean_of_skips_values_that_do_not_apply() -> None:
    assert mean_of([1.0, None, 0.0]) == 0.5
    assert mean_of([True, False, None, True]) == pytest.approx(2 / 3)
    assert mean_of([None]) is None


def test_nearest_rank_percentile() -> None:
    values = [float(v) for v in range(1, 11)]
    assert percentile(values, 50) == 5.0
    assert percentile(values, 95) == 10.0
    assert percentile([7.0], 95) == 7.0
    assert percentile([], 50) is None


def test_ndcg_at_k() -> None:
    assert ndcg_at_k(RANKING, ["fact_sheet:A", "law:B"], 10) == pytest.approx(1.0)
    assert ndcg_at_k(RANKING, ["law:B"], 10) == pytest.approx(1.0 / 1.5849625, rel=1e-4)
    assert ndcg_at_k(RANKING, ["law:Z"], 10) == 0.0
    assert ndcg_at_k(RANKING, [], 10) is None


def test_bootstrap_ci_is_deterministic_and_bounds_the_mean() -> None:
    ci = bootstrap_ci([0.0, 0.5, 1.0, 1.0, None], resamples=500, seed=7)
    assert ci is not None
    assert ci["n"] == 4
    assert ci["low"] <= ci["mean"] <= ci["high"]
    assert ci == bootstrap_ci([0.0, 0.5, 1.0, 1.0, None], resamples=500, seed=7)
    assert bootstrap_ci([None]) is None
    assert bootstrap_ci([0.8]) == {"mean": 0.8, "low": 0.8, "high": 0.8, "n": 1}


INTAKE_FOLLOW_UPS = (
    "Quel type de titre de séjour souhaitez-vous renouveler ?",
    "De quelle nationalité êtes-vous ?",
    "Quelle est votre situation actuelle ?",
    "Pouvez-vous préciser votre date d'arrivée ?",
    "Dans quelle ville habitez-vous ?",
    "What type of permit do you want to renew?",
    "What is your nationality?",
    "Which city do you live in?",
    "Could you specify your employer?",
)

USER_VOICE_FOLLOW_UPS = (
    "Comment renouveler un titre de séjour étudiant sur l'ANEF ?",
    "Combien d'heures peut travailler un étudiant étranger en France ?",
    "Quels documents pour un changement de statut en salarié ?",
    "How do I validate a student VLS-TS after arriving in France?",
    "Which permits allow working while studying?",
)


@pytest.mark.parametrize("follow_up", INTAKE_FOLLOW_UPS)
def test_intake_phrasing_flags_assistant_to_user_questions(follow_up: str) -> None:
    assert intake_phrasing(follow_up)


@pytest.mark.parametrize("follow_up", USER_VOICE_FOLLOW_UPS)
def test_intake_phrasing_passes_user_voice_queries(follow_up: str) -> None:
    assert not intake_phrasing(follow_up)


def test_follow_up_voice_violations_keep_order_and_flag_each_item() -> None:
    follow_ups = [
        USER_VOICE_FOLLOW_UPS[0],
        INTAKE_FOLLOW_UPS[0],
        USER_VOICE_FOLLOW_UPS[3],
        INTAKE_FOLLOW_UPS[6],
    ]
    assert follow_up_voice_violations(follow_ups) == [INTAKE_FOLLOW_UPS[0], INTAKE_FOLLOW_UPS[6]]
    assert follow_up_voice_violations(list(USER_VOICE_FOLLOW_UPS)) == []
    assert follow_up_voice_violations([]) == []
