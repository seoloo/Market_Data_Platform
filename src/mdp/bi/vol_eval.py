"""변동성 예측 평가 집계 — E-2 시험 구간에서 모델, EWMA, 직전 20일의 오차를 월별, 실현 변동성
분위별로.

언제 쓰나: :mod:`mdp.bi.tableau_export` 가 변동성 평가 CSV 를 만들 때. MLflow
서버(``MDP_MLFLOW_URI``)와
          이미지 ``mdp-ml``(numpy, scikit-learn, mlflow)이 필요하다.
읽고 쓰는 것: 읽기 — MLflow 별칭 ``champion`` 의 모델과 실행 태그, ``<레이크>/gold/kr_vol_features``
          (champion 이 학습한 Delta 버전으로 고정). 쓰기 없음.

[이유] 분할, 기준 모델, 지표는 학습과 같은 코드(:mod:`mdp.ml`)를 그대로 써서 ADR 0014 의 시험
구간과 줄이
       같다. 종목 코드는 집계 앞에서 버린다 — 이 모듈이 돌려주는 값에는 종목도 날짜별 가격도 없고,
       월과 분위별
       오차 제곱 합, 절대 오차 합, 줄 수만 있다(공개 원칙, ADR 0015).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mdp.ml import baselines, metrics
from mdp.ml.data import FeatureData, read_features
from mdp.ml.promote import BASELINE_EWMA, BASELINE_PRIOR
from mdp.ml.schema import CHAMPION_ALIAS, FEATURE_COLUMNS, REGISTERED_MODEL_NAME
from mdp.ml.split import assign, split_dates

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = [
    "ADR_TEST_RMSE",
    "BUCKET_COUNT",
    "MODELS",
    "GroupSums",
    "VolEvaluation",
    "evaluate_champion",
    "group_sums",
    "quantile_buckets",
]

BUCKET_COUNT: Final = 5
"""실현 변동성 분위 수 — 시험 구간 정답(실현 변동성)을 5 등분."""
ADR_TEST_RMSE: Final = {"model": 0.2338, "ewma": 0.2549, "prior_20d": 0.2763}
"""ADR 0014 근거 표의 시험 구간 RMSE(소수 넷). 내보내기가 이 값과 맞는지 대조한다."""
MODELS: Final = ("model", "ewma", "prior_20d")
"""CSV 의 ``model`` 값 — 학습 모델(champion), EWMA, 직전 20일 변동성."""
_TRAIN_KEYS: Final = {"model": "model", "ewma": BASELINE_EWMA, "prior_20d": BASELINE_PRIOR}
TOLERANCE_VS_MLFLOW: Final = 1e-6


class VolEvalError(Exception):
    """[쓰임] 평가를 만들 수 없거나 MLflow 기록과 다르다 — 내보내기를 멈춘다(fail-closed)."""


@dataclass(frozen=True)
class GroupSums:
    """[쓰임] 묶음(월 또는 분위) 하나, 모델 하나의 줄 수, 오차 제곱 합, 절대 오차 합."""

    key: str
    model: str
    n_rows: int
    sum_sq_err: float
    sum_abs_err: float


@dataclass(frozen=True)
class VolEvaluation:
    """[쓰임] 내보낼 집계와 정답지 — 정답지는 집계 없이 줄 전체에서 직접 센 값이다."""

    monthly: list[GroupSums]
    bucketed: list[GroupSums]
    bucket_labels: dict[str, str]
    answer_overall: dict[str, dict[str, float]]
    answer_by_group: dict[tuple[str, str], dict[str, float]]
    mlflow_rmse: dict[str, float]
    meta: dict[str, object]


def quantile_buckets(truth: NDArray[np.float64]) -> tuple[NDArray[np.str_], dict[str, str]]:
    """[쓰임] 정답(실현 변동성)을 5 분위로 나눈 이름 ``Q1`` ~ ``Q5`` 와 이름마다의 화면 글자
    (``Q1 0.00 ~ 0.18``)."""
    import numpy as np

    edges = np.quantile(truth, [i / BUCKET_COUNT for i in range(1, BUCKET_COUNT)])
    index = np.searchsorted(edges, truth, side="right")
    names = np.asarray([f"Q{i + 1}" for i in range(BUCKET_COUNT)], dtype=np.str_)
    bounds = [float(truth.min()), *edges.tolist(), float(truth.max())]
    labels = {
        names[i].item(): f"Q{i + 1} {bounds[i]:.2f} ~ {bounds[i + 1]:.2f}"
        for i in range(BUCKET_COUNT)
    }
    return names[index], labels


def group_sums(
    keys: NDArray[np.str_],
    truth: NDArray[np.float64],
    predictions: dict[str, NDArray[np.float64]],
) -> list[GroupSums]:
    """[쓰임] ``keys`` 값마다, 모델마다 (줄 수, 오차 제곱 합, 절대 오차 합). 값이 NaN 인 줄은
    없다고 본다."""
    import numpy as np

    uniques, inverse = np.unique(keys, return_inverse=True)
    counts = np.bincount(inverse, minlength=len(uniques))
    out: list[GroupSums] = []
    for model, predicted in predictions.items():
        error = predicted - truth
        squared = np.bincount(inverse, weights=error * error, minlength=len(uniques))
        absolute = np.bincount(inverse, weights=np.abs(error), minlength=len(uniques))
        out.extend(
            GroupSums(
                key=str(uniques[i]),
                model=model,
                n_rows=int(counts[i]),
                sum_sq_err=float(squared[i]),
                sum_abs_err=float(absolute[i]),
            )
            for i in range(len(uniques))
        )
    return out


def _direct_by_group(
    keys: NDArray[np.str_],
    truth: NDArray[np.float64],
    predictions: dict[str, NDArray[np.float64]],
) -> dict[tuple[str, str], dict[str, float]]:
    """[쓰임] 정답지 — 묶음마다 줄을 골라 :mod:`mdp.ml.metrics` 로 직접 센 RMSE, MAE (합계를
    거치지 않는다)."""
    import numpy as np

    answer: dict[tuple[str, str], dict[str, float]] = {}
    for key in np.unique(keys).tolist():
        mask = keys == key
        for model, predicted in predictions.items():
            answer[(str(key), model)] = {
                "rmse": metrics.rmse(truth[mask], predicted[mask]),
                "mae": metrics.mae(truth[mask], predicted[mask]),
            }
    return answer


def _champion_run(
    uri: str,
) -> tuple[str, str, dict[str, str], dict[str, str], dict[str, float]]:
    """[쓰임] 별칭 ``champion`` 의 (모델 버전, MLflow 실행 번호, 실행 태그, 실행 인자, 실행
    지표)."""
    from mlflow import MlflowClient

    client = MlflowClient(uri)
    version = client.get_model_version_by_alias(REGISTERED_MODEL_NAME, CHAMPION_ALIAS)
    run = client.get_run(version.run_id)
    return (
        str(version.version),
        str(version.run_id),
        dict(run.data.tags),
        dict(run.data.params),
        dict(run.data.metrics),
    )


def evaluate_champion(root: Path, uri: str) -> VolEvaluation:
    """[쓰임] champion 이 학습한 특징 표 버전으로 시험 구간을 다시 나눠, 모델과 기준 둘의 오차를
    월별,
    분위별로 묶는다. 날짜 경계와 RMSE 가 MLflow 에 남은 값과 다르면 :class:`VolEvalError`.
    [이유] 학습과 같은 분할(:func:`mdp.ml.split.split_dates`)과 같은 줄(특징, 정답이 모두 있는
    줄)이라
           ADR 0014 의 514,364 줄 그대로다. EWMA 는 정밀도 손실 줄까지 이어서 센 뒤 시험 줄만
           고른다(학습과 같음)."""
    import numpy as np

    from mdp.ml.tracking import MlflowTracking

    version, run_id, tags, params, run_metrics = _champion_run(uri)
    feature_version = int(tags["feature_version"])
    data: FeatureData = read_features(root, feature_version)
    usable = data.complete()
    dates = np.unique(data.trade_date[usable]).astype("datetime64[D]").tolist()
    split = split_dates(dates, float(params["train_fraction"]), float(params["valid_fraction"]))
    for name, value in split.as_params().items():
        if params.get(name) != value:
            raise VolEvalError(
                f"분할 경계가 MLflow 와 다르다: {name} {value} != {params.get(name)}"
            )
    test_part = assign(data.trade_date, split)[2] & usable

    loaded = MlflowTracking(uri).champion_predict()
    if loaded is None or loaded[0] != version:
        raise VolEvalError("champion 모델을 읽지 못했거나 버전이 바뀌었다")
    ewma = baselines.ewma_vol(data.symbols, data.features[:, FEATURE_COLUMNS.index("ret_1d")])
    truth = data.label[test_part]
    predictions = {
        "model": np.asarray(loaded[1](data.features[test_part]), dtype=np.float64),
        "ewma": ewma[test_part],
        "prior_20d": baselines.prior_vol_20d(data.features)[test_part],
    }
    if any(not np.isfinite(p).all() for p in predictions.values()):
        raise VolEvalError("시험 줄에 예측값이 비어 있다")

    months = data.trade_date[test_part].astype("datetime64[M]").astype(str).astype(np.str_)
    buckets, labels = quantile_buckets(truth)
    answer_overall = {m: metrics.summarize(truth, p) for m, p in predictions.items()}
    mlflow_rmse = {m: float(run_metrics[f"test_rmse_{_TRAIN_KEYS[m]}"]) for m in MODELS}
    for model in MODELS:
        if abs(answer_overall[model]["rmse"] - mlflow_rmse[model]) > TOLERANCE_VS_MLFLOW:
            raise VolEvalError(
                f"{model} RMSE {answer_overall[model]['rmse']:.9f} 이(가) MLflow "
                f"{mlflow_rmse[model]:.9f} 와 다르다"
            )
    first: date = split.test_start
    last: date = split.test_end
    return VolEvaluation(
        monthly=group_sums(months, truth, predictions),
        bucketed=group_sums(buckets, truth, predictions),
        bucket_labels=labels,
        answer_overall=answer_overall,
        answer_by_group={
            **_direct_by_group(months, truth, predictions),
            **_direct_by_group(buckets, truth, predictions),
        },
        mlflow_rmse=mlflow_rmse,
        meta={
            "model_version": version,
            "mlflow_run_id": run_id,
            "feature_version": feature_version,
            "silver_version": data.silver_version,
            "test_start": first.isoformat(),
            "test_end": last.isoformat(),
            "test_rows": int(test_part.sum()),
            "git_commit": tags.get("git_commit", ""),
        },
    )
