"""학습과 평가 — 날짜 분할, 모델과 기준 모델 평가, 승격 판정까지 (MLflow 를 모른다).

언제 쓰나: :mod:`mdp.ml.train` 이 특징 표를 읽은 뒤 :func:`fit_and_evaluate` 한 번. 시험은 MLflow
없이
          작은 가짜 표로 이 함수를 돌린다.
읽고 쓰는 것: 없음(메모리 안에서만).

[이유] MLflow 에 기록하는 일(:mod:`mdp.ml.tracking`)과 계산을 나눈다 — 계산은 키, 서버 없이
시험하고,
       같은 입력, 같은 시드면 같은 지표가 나오는지(재현)도 여기서 본다. 모델은 scikit-learn
       ``HistGradientBoostingRegressor`` 하나를 전 종목에 함께 학습한다(ADR 0014). 반복 횟수는 검증
       구간 RMSE 가 가장 낮은 횟수로 정하고, 그 횟수로 학습 구간만 써서 다시 학습한다 — 시험 구간은
       횟수를 정하는 데 쓰지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from mdp.ml import baselines, metrics
from mdp.ml.data import DataError, FeatureData
from mdp.ml.promote import BASELINE_EWMA, BASELINE_PRIOR, CHAMPION, Decision, decide
from mdp.ml.schema import FEATURE_COLUMNS
from mdp.ml.split import DateSplit, assign, label_horizon_clear, split_dates

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["Evaluation", "Predict", "TrainConfig", "fit_and_evaluate"]

DEFAULT_SEED: Final = 20261220
MODEL_KEY: Final = "model"

Predict = Callable[["NDArray[np.float64]"], "NDArray[np.float64]"]


@dataclass(frozen=True)
class TrainConfig:
    """[쓰임] 하이퍼파라미터와 분할 비율. 값은 MLflow 에 그대로 남긴다."""

    seed: int = DEFAULT_SEED
    max_iter: int = 300
    learning_rate: float = 0.05
    max_leaf_nodes: int = 31
    min_samples_leaf: int = 500
    l2_regularization: float = 1.0
    train_fraction: float = 0.70
    valid_fraction: float = 0.15

    def as_params(self) -> dict[str, str]:
        """[쓰임] MLflow 인자(글자 모양)."""
        return {
            "model": "HistGradientBoostingRegressor",
            "seed": str(self.seed),
            "max_iter_cap": str(self.max_iter),
            "learning_rate": str(self.learning_rate),
            "max_leaf_nodes": str(self.max_leaf_nodes),
            "min_samples_leaf": str(self.min_samples_leaf),
            "l2_regularization": str(self.l2_regularization),
            "train_fraction": str(self.train_fraction),
            "valid_fraction": str(self.valid_fraction),
            "features": ",".join(FEATURE_COLUMNS),
        }


@dataclass(frozen=True)
class Evaluation:
    """[쓰임] 학습 결과 — 모델, 고른 반복 횟수, 분할, 줄 수, 구간별 지표, 승격 판정."""

    model: Any
    best_iter: int
    split: DateSplit
    counts: dict[str, int]
    valid: dict[str, dict[str, float]]
    test: dict[str, dict[str, float]]
    decision: Decision


def _new_model(config: TrainConfig, max_iter: int) -> Any:
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(
        loss="squared_error",
        learning_rate=config.learning_rate,
        max_iter=max_iter,
        max_leaf_nodes=config.max_leaf_nodes,
        min_samples_leaf=config.min_samples_leaf,
        l2_regularization=config.l2_regularization,
        early_stopping=False,  # 횟수는 아래에서 검증 구간으로 직접 고른다
        random_state=config.seed,
    )


def _best_iteration(model: Any, x_valid: NDArray[np.float64], y_valid: NDArray[np.float64]) -> int:
    """[쓰임] 단계별 예측 중 검증 RMSE 가 가장 낮은 단계의 반복 횟수(1 부터)."""
    scores = [metrics.rmse(y_valid, pred) for pred in model.staged_predict(x_valid)]
    return int(min(range(len(scores)), key=scores.__getitem__)) + 1


def fit_and_evaluate(
    data: FeatureData, config: TrainConfig, champion: Predict | None = None
) -> Evaluation:
    """[쓰임] 분할 → 학습 → 검증으로 횟수 고르기 → 시험 구간에서 모델, 기준 모델 둘, (있으면)
    champion 비교 → 판정.
    [이유] 기준 모델과 모델은 **같은 시험 줄**에서 잰다(특징, 정답이 모두 있는 줄). EWMA 는 정밀도
    손실 등으로
           빠진 줄까지 포함한 종목 전체 수익률로 이어 가고, 그 뒤에 시험 줄만 고른다."""
    import numpy as np

    usable = data.complete()
    dates = np.unique(data.trade_date[usable]).astype("datetime64[D]").tolist()
    split = split_dates(dates, config.train_fraction, config.valid_fraction)
    if not label_horizon_clear(dates, split):
        raise DataError("분할 간격이 정답 기간보다 짧다")
    train_part, valid_part, test_part = (m & usable for m in assign(data.trade_date, split))
    x, y = data.features, data.label

    candidate = _new_model(config, config.max_iter)
    candidate.fit(x[train_part], y[train_part])
    best = _best_iteration(candidate, x[valid_part], y[valid_part])
    if best != config.max_iter:
        candidate = _new_model(config, best)
        candidate.fit(x[train_part], y[train_part])

    ewma = baselines.ewma_vol(data.symbols, data.features[:, FEATURE_COLUMNS.index("ret_1d")])
    prior = baselines.prior_vol_20d(data.features)

    def evaluate(part: NDArray[np.bool_], with_champion: bool) -> dict[str, dict[str, float]]:
        truth = y[part]
        predictions = {
            MODEL_KEY: np.asarray(candidate.predict(x[part]), dtype=np.float64),
            BASELINE_PRIOR: prior[part],
            BASELINE_EWMA: ewma[part],
        }
        if with_champion and champion is not None:
            predictions[CHAMPION] = np.asarray(champion(x[part]), dtype=np.float64)
        return {name: metrics.summarize(truth, pred) for name, pred in predictions.items()}

    valid_metrics = evaluate(valid_part, with_champion=False)
    test_metrics = evaluate(test_part, with_champion=True)
    decision = decide(
        test_metrics[MODEL_KEY]["rmse"],
        {
            BASELINE_PRIOR: test_metrics[BASELINE_PRIOR]["rmse"],
            BASELINE_EWMA: test_metrics[BASELINE_EWMA]["rmse"],
        },
        test_metrics[CHAMPION]["rmse"] if CHAMPION in test_metrics else None,
    )
    return Evaluation(
        model=candidate,
        best_iter=best,
        split=split,
        counts={
            "rows_train": int(train_part.sum()),
            "rows_valid": int(valid_part.sum()),
            "rows_test": int(test_part.sum()),
            "symbols": int(np.unique(data.symbols[usable]).shape[0]),
            "trading_days": len(dates),
        },
        valid=valid_metrics,
        test=test_metrics,
        decision=decision,
    )
