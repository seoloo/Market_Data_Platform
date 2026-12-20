"""MDP 변동성 예측 주간 학습 — 특징 표 갱신, 버전 확인, 학습 (E-2, ADR 0014).

언제 도나:
- 예약: 토요일 06:00 (한국 시각). 처음에는 꺼져 있다.
- 수동: ``airflow dags trigger mdp_ml_weekly``.
  특징 코드를 바꾼 뒤에는 ``-c '{"force_features": true}'``.

작업 (계산은 모두 컨테이너의 명령이 한다 — ADR 0008):

| 작업 | 어디서 | 내용 |
|---|---|---|
| ``build_features`` | Spark 컨테이너(``spark_task``) | 특징 표 갱신(Silver 버전이 같으면 안 씀) |
| ``check_version`` | Airflow 안(ShortCircuit) | 특징 버전이 지난 학습과 같으면 건너뜀 |
| ``train`` | 학습 컨테이너(이미지 ``mdp-ml``) | 학습, 평가, MLflow 기록, 승격 판정 |

[이유] 받아 둔 유가증권시장 전 종목 일봉(2026-08-31 까지)은 갱신 경로가 없어(ADR 0014 치르는 값)
       특징 표 버전이 바뀌지 않는다 — 그 주에는 학습을 건너뛰는 것이 정상이다.
       지난 학습이 읽은 버전은 MLflow 가 아니라 실행 기록(PostgreSQL ``run_artifacts``)에서 찾는다:
       Airflow 이미지에 MLflow 가 없다.
       MLflow 서버(Compose 프로필 ``ml``)가 꺼져 있으면 ``train`` 이 실패하고 다시 시도한다.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pendulum
from airflow.providers.standard.operators.python import ShortCircuitOperator
from airflow.sdk import DAG, Param
from mdp_dag_common import ml_task, spark_task

from mdp.ml.version import should_train

FORCE = "{% if params.force_features %} --force{% endif %}"


def _features_changed() -> bool:
    """[쓰임] 특징 표의 지금 버전이 지난 학습의 버전과 다르면 True — 같으면 학습을 건너뛴다."""
    return should_train(Path(os.environ["MDP_LAKE_ROOT"]), os.environ["MDP_PG_DSN"])


with DAG(
    dag_id="mdp_ml_weekly",
    description="변동성 예측 주간 학습: 특징 표 → 버전 확인 → 학습, MLflow 등록, 승격 판정",
    schedule="0 6 * * 6",
    start_date=datetime(2026, 12, 26, tzinfo=pendulum.timezone("Asia/Seoul")),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 1, "retry_delay": timedelta(minutes=10)},
    params={
        "force_features": Param(
            False, type="boolean", description="Silver 버전이 같아도 특징 표를 다시 쓴다"
        ),
    },
    tags=["mdp", "ml"],
) as dag:
    build_features = spark_task("build_features", f"python -m mdp.gold.kr_vol_features{FORCE}")
    check_version: ShortCircuitOperator[Any] = ShortCircuitOperator(
        task_id="check_version", python_callable=_features_changed
    )
    train = ml_task("train", "python -m mdp.ml.train")

    build_features >> check_version >> train
