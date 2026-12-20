"""학습, 평가 시험 — 같은 입력, 같은 시드면 같은 지표(재현), 시험 구간은 간격 뒤, 기준 모델과
같은 줄."""

from __future__ import annotations

from functools import cache

import numpy as np
import pytest

from mdp.ml.data import FeatureData
from mdp.ml.fit import Evaluation, Predict, TrainConfig, fit_and_evaluate
from mdp.ml.promote import BASELINE_EWMA, BASELINE_PRIOR
from mdp.ml.schema import HORIZON_DAYS
from tests.mdp.ml.synthetic import make_features

pytest.importorskip("sklearn")

CONFIG = TrainConfig(max_iter=40, min_samples_leaf=20)


@cache
def _data() -> FeatureData:
    return make_features(symbols=10, days=640)


def _run(config: TrainConfig = CONFIG, champion: Predict | None = None) -> Evaluation:
    return fit_and_evaluate(_data(), config, champion)


def test_same_data_and_seed_give_the_same_metrics() -> None:
    first, second = _run(), _run()
    assert first.test == second.test
    assert first.valid == second.valid
    assert first.best_iter == second.best_iter
    assert first.split == second.split


def test_metrics_cover_model_and_both_baselines_on_the_same_rows() -> None:
    result = _run()
    assert set(result.test) == {"model", BASELINE_PRIOR, BASELINE_EWMA}
    for values in result.test.values():
        assert set(values) == {"rmse", "mae", "qlike"}
        assert all(np.isfinite(v) for v in values.values())
    assert (
        result.counts["rows_test"] > 0 and result.counts["rows_train"] > result.counts["rows_test"]
    )


def test_split_keeps_label_horizon_between_sections() -> None:
    result = _run()
    split = result.split
    days = np.unique(_data().trade_date)
    index = {d: i for i, d in enumerate(days.astype("datetime64[D]").tolist())}
    assert index[split.valid_start] - index[split.train_end] > HORIZON_DAYS
    assert index[split.test_start] - index[split.valid_end] > HORIZON_DAYS


def test_best_iteration_is_chosen_without_the_test_section() -> None:
    """검증 구간만 보고 횟수를 고른다 — 시험 구간 정답을 바꿔도 횟수, 모델 예측이 같다."""
    data = _data()
    changed_label = data.label.copy()
    test_start = np.datetime64(_run().split.test_start)
    changed_label[data.trade_date >= test_start] += 5.0
    other = fit_and_evaluate(
        type(data)(
            symbols=data.symbols,
            trade_date=data.trade_date,
            features=data.features,
            label=changed_label,
            feature_version=data.feature_version,
            silver_version=data.silver_version,
        ),
        CONFIG,
    )
    base = _run()
    assert other.best_iter == base.best_iter
    assert other.valid == base.valid


def test_the_same_model_as_champion_is_a_tie_and_not_promoted() -> None:
    base = _run()
    tied = _run(champion=base.model.predict)
    assert tied.test["champion"]["rmse"] == tied.test["model"]["rmse"]
    assert not tied.decision.promote
    assert "champion" in tied.decision.reason


def test_a_worse_champion_does_not_block_promotion_by_itself() -> None:
    worse = _run(champion=lambda x: np.full(x.shape[0], 9.0))
    assert worse.test["champion"]["rmse"] > worse.test["model"]["rmse"]
    assert worse.decision.compared["champion"] == worse.test["champion"]["rmse"]
    assert "champion" not in worse.decision.reason
