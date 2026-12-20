"""평가 지표 — RMSE(승격 판정), MAE, QLIKE(기록용).

언제 쓰나: 학습이 검증, 시험 구간에서 모델과 기준 모델을 비교할 때.
읽고 쓰는 것: 없음.

[이유] 승격은 RMSE 하나로 판정한다(ADR 0014) — 판정 기준이 여럿이면 기준을 바꿔 가며 승격시킬 수
있다.
       QLIKE 는 변동성 예측 평가에서 흔한 손실(분산 비율의 로그)이라 함께 남긴다. 정답이 0 인 줄(20
       일 내내
       가격이 안 움직인 거래정지)은 로그를 못 쓰므로 정답, 예측을 :data:`VOL_FLOOR` 아래로 내려가지
       않게 하고, 그 줄 수를 함께 센다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["VOL_FLOOR", "mae", "qlike", "rmse", "summarize"]

VOL_FLOOR: Final = 0.01
"""QLIKE 에서 변동성(연율)의 아래 한계 — 1 %."""


def rmse(y_true: NDArray[np.float64], y_pred: NDArray[np.float64]) -> float:
    """[쓰임] 평균 제곱근 오차."""
    import numpy as np

    return float(np.sqrt(np.mean((y_true - y_pred) ** 2)))


def mae(y_true: NDArray[np.float64], y_pred: NDArray[np.float64]) -> float:
    """[쓰임] 평균 절대 오차."""
    import numpy as np

    return float(np.mean(np.abs(y_true - y_pred)))


def qlike(
    y_true: NDArray[np.float64], y_pred: NDArray[np.float64], floor: float = VOL_FLOOR
) -> float:
    """[쓰임] QLIKE = 평균( 실제분산 / 예측분산 − ln(실제분산 / 예측분산) − 1 ). 분산 =
    변동성², 둘 다 floor 이상."""
    import numpy as np

    true_var = np.maximum(y_true, floor) ** 2
    pred_var = np.maximum(y_pred, floor) ** 2
    ratio = true_var / pred_var
    return float(np.mean(ratio - np.log(ratio) - 1.0))


def summarize(y_true: NDArray[np.float64], y_pred: NDArray[np.float64]) -> dict[str, float]:
    """[쓰임] 한 모델의 세 지표."""
    return {
        "rmse": rmse(y_true, y_pred),
        "mae": mae(y_true, y_pred),
        "qlike": qlike(y_true, y_pred),
    }
