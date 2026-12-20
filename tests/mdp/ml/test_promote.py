"""승격 판정 시험 — 기준 미달 모델은 별칭이 옮겨지지 않는다."""

from __future__ import annotations

import math

from mdp.ml.promote import (
    BASELINE_EWMA,
    BASELINE_PRIOR,
    Decision,
    apply_decision,
    decide,
)

BASELINES = {BASELINE_PRIOR: 0.20, BASELINE_EWMA: 0.19}


class FakeRegistry:
    """[쓰임] 별칭 이동만 기억하는 가짜 레지스트리."""

    def __init__(self) -> None:
        self.moves: list[str] = []

    def set_champion(self, version: str) -> None:
        self.moves.append(version)


def test_first_training_beats_both_baselines_and_is_promoted() -> None:
    decision = decide(0.18, BASELINES, None)
    assert decision.promote
    assert decision.compared["champion"] is None
    registry = FakeRegistry()
    assert apply_decision(registry, "1", decision)
    assert registry.moves == ["1"]


def test_loses_to_one_baseline_is_rejected_and_alias_stays() -> None:
    decision = decide(0.195, BASELINES, None)  # prior 보다는 낫지만 EWMA 보다 못함
    assert not decision.promote
    assert BASELINE_EWMA in decision.reason
    registry = FakeRegistry()
    assert not apply_decision(registry, "2", decision)
    assert registry.moves == []


def test_must_also_beat_the_current_champion() -> None:
    assert not decide(0.18, BASELINES, 0.17).promote
    assert decide(0.16, BASELINES, 0.17).promote


def test_tie_is_not_a_win() -> None:
    assert not decide(0.19, BASELINES, None).promote
    assert not decide(0.17, BASELINES, 0.17).promote


def test_nan_candidate_is_never_promoted() -> None:
    decision = decide(math.nan, BASELINES, None)
    assert not decision.promote
    registry = FakeRegistry()
    assert not apply_decision(registry, "3", decision)
    assert registry.moves == []


def test_decision_keeps_every_compared_value_for_the_run_tag() -> None:
    decision: Decision = decide(0.21, BASELINES, 0.18)
    assert decision.compared == {BASELINE_PRIOR: 0.20, BASELINE_EWMA: 0.19, "champion": 0.18}
    assert decision.candidate_rmse == 0.21
