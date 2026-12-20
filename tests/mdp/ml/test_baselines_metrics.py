"""기준 모델, 지표 시험 — 손으로 셈한 값과 맞댄다."""

from __future__ import annotations

import math

import numpy as np

from mdp.ml.baselines import EWMA_LAMBDA, ewma_vol, prior_vol_20d
from mdp.ml.metrics import VOL_FLOOR, mae, qlike, rmse
from mdp.ml.schema import FEATURE_COLUMNS


def test_ewma_follows_the_riskmetrics_recursion() -> None:
    symbols = np.asarray(["A", "A", "A", "B"], dtype=np.str_)
    returns = np.asarray([0.01, -0.02, 0.03, 0.05])
    out = ewma_vol(symbols, returns)
    var1 = 0.01**2
    var2 = EWMA_LAMBDA * var1 + (1 - EWMA_LAMBDA) * 0.02**2
    var3 = EWMA_LAMBDA * var2 + (1 - EWMA_LAMBDA) * 0.03**2
    assert out[0] == math.sqrt(var1 * 252)
    assert math.isclose(out[2], math.sqrt(var3 * 252), rel_tol=1e-12)
    assert math.isclose(out[3], math.sqrt(0.05**2 * 252), rel_tol=1e-12)  # 종목이 바뀌면 다시 시작


def test_ewma_skips_missing_returns_without_resetting() -> None:
    symbols = np.asarray(["A"] * 4, dtype=np.str_)
    out = ewma_vol(symbols, np.asarray([np.nan, 0.01, np.nan, 0.01]))
    assert math.isnan(out[0])
    assert out[1] == out[2]  # 수익률이 없는 날은 직전 분산을 이어 간다
    assert math.isfinite(out[3])


def test_prior_vol_is_the_vol_20d_column_unchanged() -> None:
    x = np.arange(12, dtype=np.float64).reshape(2, 6)
    assert (
        prior_vol_20d(x).tolist() == [2.0, 8.0] == x[:, FEATURE_COLUMNS.index("vol_20d")].tolist()
    )


def test_rmse_mae_known_values() -> None:
    truth = np.asarray([0.2, 0.4])
    pred = np.asarray([0.1, 0.5])
    assert math.isclose(rmse(truth, pred), 0.1)
    assert math.isclose(mae(truth, pred), 0.1)


def test_qlike_is_zero_for_a_perfect_forecast_and_positive_otherwise() -> None:
    truth = np.asarray([0.2, 0.4])
    assert qlike(truth, truth) == 0.0
    assert qlike(truth, truth * 2) > 0


def test_qlike_floors_zero_truth_instead_of_breaking() -> None:
    value = qlike(np.asarray([0.0]), np.asarray([0.3]))
    assert math.isfinite(value)
    ratio = (VOL_FLOOR / 0.3) ** 2
    assert math.isclose(value, ratio - math.log(ratio) - 1)
