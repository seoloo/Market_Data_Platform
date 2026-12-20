"""날짜 순서 분할 — 학습 | 20 거래일 제외 | 검증 | 20 거래일 제외 | 시험.

언제 쓰나: 학습이 특징 표를 나눌 때(:func:`split_dates`, :func:`assign`).
읽고 쓰는 것: 없음(날짜 목록만 받는다).

[이유] 정답 ``label_vol_20d`` 는 앞 20 거래일 수익률을 본다. 구간 경계에 간격이 없으면 학습 마지막
줄의 정답
       기간이 검증 첫 날과 겹쳐, 검증에서 이미 본 값으로 학습한 셈이 된다. 그래서 경계마다 정답이
       보는 만큼
       (20 거래일)을 뺀다. 무작위 분할, K-fold 는 쓰지 않는다 — 미래 정보가 학습에 섞인다(ADR 0014).
       날짜는 ``정답이 있는 줄이 하나라도 있는 거래일`` 을 시간 순서로 센다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from typing import TYPE_CHECKING, Final

from mdp.ml.schema import HORIZON_DAYS

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["DateSplit", "assign", "label_horizon_clear", "split_dates"]

TRAIN_FRACTION: Final = 0.70
VALID_FRACTION: Final = 0.15
"""거래일 수 비율 — 학습 70 %, 검증 15 %, 시험은 간격 두 개를 뺀 나머지(약 15 %)."""


@dataclass(frozen=True)
class DateSplit:
    """[쓰임] 세 구간의 첫 날, 마지막 날(둘 다 포함)과 사이 간격(거래일 수)."""

    train_start: date
    train_end: date
    valid_start: date
    valid_end: date
    test_start: date
    test_end: date
    gap_days: int

    def as_params(self) -> dict[str, str]:
        """[쓰임] MLflow 에 남길 글자 모양 — 날짜는 ISO."""
        return {
            "split_train_start": self.train_start.isoformat(),
            "split_train_end": self.train_end.isoformat(),
            "split_valid_start": self.valid_start.isoformat(),
            "split_valid_end": self.valid_end.isoformat(),
            "split_test_start": self.test_start.isoformat(),
            "split_test_end": self.test_end.isoformat(),
            "split_gap_trading_days": str(self.gap_days),
        }


def split_dates(
    dates: Sequence[date],
    train_fraction: float = TRAIN_FRACTION,
    valid_fraction: float = VALID_FRACTION,
    gap_days: int = HORIZON_DAYS,
) -> DateSplit:
    """[쓰임] 거래일 목록(오름차순, 겹침 없음) → 구간 경계. 구간이 비면 ValueError.
    [이유] 비율은 날짜 수로 센다 — 줄 수로 세면 종목이 많이 상장된 최근 구간이 시험으로 몰린다."""
    ordered = list(dates)
    if any(a >= b for a, b in pairwise(ordered)):
        raise ValueError("날짜는 오름차순이고 겹치지 않아야 한다")
    total = len(ordered)
    train_len = int(total * train_fraction)
    valid_len = int(total * valid_fraction)
    valid_first = train_len + gap_days
    test_first = valid_first + valid_len + gap_days
    if train_len < 1 or valid_len < 1 or test_first >= total:
        raise ValueError(
            f"거래일 {total} 개로는 학습, 검증, 시험과 간격 {gap_days} 개 둘을 만들 수 없다"
        )
    return DateSplit(
        train_start=ordered[0],
        train_end=ordered[train_len - 1],
        valid_start=ordered[valid_first],
        valid_end=ordered[valid_first + valid_len - 1],
        test_start=ordered[test_first],
        test_end=ordered[-1],
        gap_days=gap_days,
    )


def assign(
    trade_date: NDArray[np.datetime64], split: DateSplit
) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
    """[쓰임] 줄마다 학습, 검증, 시험 어디에 속하는지(간격 날짜는 어디에도 속하지 않는다)."""
    import numpy as np

    def inside(first: date, last: date) -> NDArray[np.bool_]:
        return np.asarray(
            (trade_date >= np.datetime64(first)) & (trade_date <= np.datetime64(last)),
            dtype=np.bool_,
        )

    return (
        inside(split.train_start, split.train_end),
        inside(split.valid_start, split.valid_end),
        inside(split.test_start, split.test_end),
    )


def label_horizon_clear(dates: Sequence[date], split: DateSplit) -> bool:
    """[쓰임] 앞 구간 마지막 날 줄의 정답 기간(뒤 ``gap_days`` 거래일)이 다음 구간 첫 날보다 앞에서
    끝나는지. 분할이 정답으로 새지 않는다는 검사다."""
    index = {d: i for i, d in enumerate(dates)}
    for last, next_first in (
        (split.train_end, split.valid_start),
        (split.valid_end, split.test_start),
    ):
        label_last_day = index[last] + split.gap_days
        if label_last_day >= index[next_first]:
            return False
    return True
