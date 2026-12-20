"""MLflow 쪽 — 실험 기록, 모델 등록, 별칭 ``champion`` 옮기기.

언제 쓰나: :mod:`mdp.ml.train` 이 학습을 기록할 때. 서버는 Compose 프로필 ``ml``(127.0.0.1:58050).
읽고 쓰는 것: MLflow 서버(HTTP). 모델 파일은 서버가 레이크 옆 로컬 폴더에 둔다(Git 밖).

[이유] mlflow 는 이 모듈에서만 import 한다(무거워서, 그리고 Airflow 이미지에 없다).
계산(:mod:`mdp.ml.fit`)과
       섞지 않는다. 모델은 판정과 무관하게 새 버전으로 **등록**하고, 별칭만 판정이 옮긴다(ADR 0014 4
       절).
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any, Final

from mdp.ml.fit import Evaluation, Predict, TrainConfig
from mdp.ml.schema import CHAMPION_ALIAS, FEATURE_COLUMNS, REGISTERED_MODEL_NAME

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["DEFAULT_TRACKING_URI", "EXPERIMENT_NAME", "MlflowTracking", "tracking_uri"]

DEFAULT_TRACKING_URI: Final = "http://127.0.0.1:58050"
EXPERIMENT_NAME: Final = "kr_vol_20d"
MODEL_ARTIFACT: Final = "model"
SKOPS_TRUSTED: Final = ["sklearn.ensemble._hist_gradient_boosting.predictor.TreePredictor"]
"""MLflow 는 모델을 skops 형식(안전하게 읽는 형식)으로 저장한다. HistGradientBoosting 의 트리 노드
(``TreePredictor``)는 기본 허용 목록에 없어, 우리가 학습한 모델이라 믿을 수 있는 이 형식 하나만
명시한다."""


def tracking_uri() -> str:
    """[쓰임] ``MDP_MLFLOW_URI`` 또는 기본 주소(이 PC 의 127.0.0.1:58050)."""
    return os.environ.get("MDP_MLFLOW_URI", DEFAULT_TRACKING_URI)


class MlflowTracking:
    """[쓰임] MLflow 서버 하나에 붙는 창구 — :class:`mdp.ml.promote.ModelRegistry` 를 만족한다."""

    def __init__(self, uri: str) -> None:
        import mlflow
        from mlflow import MlflowClient

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(EXPERIMENT_NAME)
        self._client: Any = MlflowClient(uri)

    # ------------------------------------------------------------ champion
    def champion_version(self) -> str | None:
        """[쓰임] 별칭 ``champion`` 이 가리키는 버전. 별칭이 없으면 None."""
        from mlflow.exceptions import MlflowException

        try:
            version = self._client.get_model_version_by_alias(REGISTERED_MODEL_NAME, CHAMPION_ALIAS)
        except MlflowException as exc:
            if getattr(exc, "error_code", "") == "RESOURCE_DOES_NOT_EXIST":
                return None
            raise
        return str(version.version)

    def champion_predict(self) -> tuple[str, Predict] | None:
        """[쓰임] 현재 champion 의 (버전, 예측 함수). 없으면 None — 첫 학습."""
        import mlflow.sklearn
        import numpy as np

        version = self.champion_version()
        if version is None:
            return None
        model: Any = mlflow.sklearn.load_model(f"models:/{REGISTERED_MODEL_NAME}/{version}")

        def predict(x: NDArray[np.float64]) -> NDArray[np.float64]:
            return np.asarray(model.predict(x), dtype=np.float64)

        return version, predict

    def set_champion(self, version: str) -> None:
        """[쓰임] 별칭 ``champion`` 을 ``version`` 으로 옮긴다."""
        self._client.set_registered_model_alias(REGISTERED_MODEL_NAME, CHAMPION_ALIAS, version)

    # ------------------------------------------------------------ 기록
    def log_run(
        self,
        evaluation: Evaluation,
        config: TrainConfig,
        lineage: dict[str, str],
        seconds: float,
        peak_memory_mb: float | None,
        champion_version: str | None,
    ) -> tuple[str, str]:
        """[쓰임] 실행 하나를 남기고 모델을 등록한다. (MLflow 실행 번호, 등록 모델 버전)을 돌려준다.
        [이유] 인자, 지표, 계보 태그(특징 표 버전, Silver 버전, git 커밋), 분할 날짜 경계, 승격
        판정과
               비교한 값을 실행에 모두 남겨, 모델 파일을 잃어도 같은 조건으로 다시 학습할 수
               있다."""
        import mlflow
        import mlflow.sklearn

        decision = evaluation.decision
        with mlflow.start_run(run_name=f"features_v{lineage['feature_version']}") as run:
            mlflow.log_params({**config.as_params(), **evaluation.split.as_params()})
            mlflow.log_param("best_iter", evaluation.best_iter)
            mlflow.log_params(dict(evaluation.counts))
            for scope, table in (("valid", evaluation.valid), ("test", evaluation.test)):
                for model_name, values in table.items():
                    for metric, value in values.items():
                        mlflow.log_metric(f"{scope}_{metric}_{model_name}", value)
            mlflow.log_metric("train_seconds", seconds)
            if peak_memory_mb is not None:
                mlflow.log_metric("peak_memory_mb", peak_memory_mb)
            info = mlflow.sklearn.log_model(
                evaluation.model,
                name=MODEL_ARTIFACT,
                registered_model_name=REGISTERED_MODEL_NAME,
                skops_trusted_types=SKOPS_TRUSTED,
            )
            version = str(info.registered_model_version)
            mlflow.set_tags(
                {
                    **lineage,
                    "feature_columns": ",".join(FEATURE_COLUMNS),
                    "promotion.decision": "promote" if decision.promote else "reject",
                    "promotion.reason": decision.reason,
                    "promotion.compared_rmse": json.dumps(dict(decision.compared), sort_keys=True),
                    "promotion.previous_champion": champion_version or "none",
                    "registered_model_version": version,
                }
            )
            return str(run.info.run_id), version

    def mark_applied(self, run_id: str, promoted: bool, version: str) -> None:
        """[쓰임] 별칭을 실제로 옮긴 뒤(또는 옮기지 않기로 한 뒤) 실행에 결과 태그를 더한다."""
        self._client.set_tag(run_id, "promotion.applied", "yes" if promoted else "no")
        self._client.set_model_version_tag(
            REGISTERED_MODEL_NAME, version, "promotion", "champion" if promoted else "rejected"
        )
