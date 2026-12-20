"""기준 모델 둘 — 직전 20 거래일 실현 변동성, EWMA(RiskMetrics, λ = 0.94).

언제 쓰나: 학습이 모델과 같은 시험 줄에서 기준 모델을 평가할 때.
읽고 쓰는 것: 없음.

[이유] 모델이 '그냥 직전 변동성을 쓰는 것' 보다 나은지 보지 않으면 좋아졌는지 알 수 없다. EWMA 는
       GARCH(1,1) 의 특수한 경우로, 업계 표준 기준이다(ADR 0014). 둘 다 그날 종가까지의 값만 쓴다.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Final

from mdp.ml.schema import ANNUALIZATION_DAYS, FEATURE_COLUMNS

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["EWMA_LAMBDA", "ewma_vol", "prior_vol_20d"]

EWMA_LAMBDA: Final = 0.94
"""RiskMetrics 의 일간 감쇠 계수."""


def prior_vol_20d(features: NDArray[np.float64]) -> NDArray[np.float64]:
    """[쓰임] 기준 1 — 직전 20 거래일 실현 변동성을 그대로 예측값으로(``vol_20d`` 열)."""
    return features[:, FEATURE_COLUMNS.index("vol_20d")].copy()


def ewma_vol(
    symbols: NDArray[np.str_],
    returns: NDArray[np.float64],
    decay: float = EWMA_LAMBDA,
) -> NDArray[np.float64]:
    """[쓰임] 기준 2 — 종목마다 ``분산_t = λ · 분산_(t-1) + (1 - λ) · 수익률_t²`` 를 이어 가고
    ``√(분산 × 252)`` 를 연율 변동성으로 돌려준다. ``symbols`` 는 같은 종목이 이어 붙어 있고 날짜
    순이어야 한다.
    [이유] 첫 분산은 첫 수익률의 제곱으로 시작한다(앞 날이 없다). 수익률이 없는 날(정밀도 손실 등)은
           갱신하지 않고 직전 분산을 이어 간다 — 시험 구간에서 첫 줄의 영향은 0.94^n 으로
           사라진다."""
    import numpy as np

    out = np.full(returns.shape[0], np.nan, dtype=np.float64)
    annual = float(ANNUALIZATION_DAYS)
    values = returns.tolist()
    names = symbols.tolist()
    variance = math.nan
    previous: str | None = None
    for i, (name, value) in enumerate(zip(names, values, strict=True)):
        if name != previous:
            variance = math.nan
            previous = name
        if not math.isnan(value):
            squared = value * value
            variance = squared if math.isnan(variance) else decay * variance + (1 - decay) * squared
        if not math.isnan(variance):
            out[i] = math.sqrt(variance * annual)
    return out
