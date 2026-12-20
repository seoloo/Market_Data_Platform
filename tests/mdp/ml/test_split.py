"""날짜 분할 시험 — 학습 | 20 거래일 제외 | 검증 | 20 거래일 제외 | 시험, 정답 기간이 겹치지
않는다."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from mdp.ml.schema import HORIZON_DAYS
from mdp.ml.split import DateSplit, assign, label_horizon_clear, split_dates


def _days(n: int) -> list[date]:
    return [date(2020, 1, 1) + timedelta(days=i) for i in range(n)]


def test_gap_is_one_label_horizon_between_every_pair_of_sections() -> None:
    dates = _days(1000)
    split = split_dates(dates)
    index = {d: i for i, d in enumerate(dates)}
    assert index[split.valid_start] - index[split.train_end] - 1 == HORIZON_DAYS
    assert index[split.test_start] - index[split.valid_end] - 1 == HORIZON_DAYS
    assert split.test_end == dates[-1]
    assert label_horizon_clear(dates, split)


def test_last_training_label_window_ends_before_validation_starts() -> None:
    """학습 마지막 줄의 정답 기간(뒤 20 거래일)이 검증 첫 날과 겹치지 않는다."""
    dates = _days(500)
    split = split_dates(dates)
    index = {d: i for i, d in enumerate(dates)}
    assert index[split.train_end] + HORIZON_DAYS < index[split.valid_start]
    assert index[split.valid_end] + HORIZON_DAYS < index[split.test_start]


def test_a_split_without_gap_is_detected_as_leaking() -> None:
    dates = _days(500)
    leaking = split_dates(dates, gap_days=HORIZON_DAYS - 1)
    assert not label_horizon_clear(
        dates, DateSplit(**{**leaking.__dict__, "gap_days": HORIZON_DAYS})
    )


def test_sections_keep_time_order_and_do_not_overlap() -> None:
    split = split_dates(_days(800))
    assert split.train_start < split.train_end < split.valid_start < split.valid_end
    assert split.valid_end < split.test_start <= split.test_end


def test_assign_leaves_gap_days_out_of_every_section() -> None:
    dates = _days(400)
    split = split_dates(dates)
    train, valid, test = assign(np.asarray(dates, dtype="datetime64[D]"), split)
    assert not (train & valid).any() and not (valid & test).any() and not (train & test).any()
    assert int((train | valid | test).sum()) == len(dates) - 2 * HORIZON_DAYS


def test_too_few_days_stop() -> None:
    with pytest.raises(ValueError, match="만들 수 없다"):
        split_dates(_days(50))


def test_unsorted_dates_stop() -> None:
    dates = _days(100)
    with pytest.raises(ValueError, match="오름차순"):
        split_dates([dates[1], dates[0], *dates[2:]])
