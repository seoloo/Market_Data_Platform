"""학습을 건너뛸지 정하기 — 특징 표 Delta 버전이 지난 학습과 같으면 건너뛴다.

언제 쓰나: Airflow 주간 DAG 의 ``check_version`` 작업(ShortCircuit)이 :func:`should_train` 을
부른다.
읽고 쓰는 것: ``<레이크>/gold/kr_vol_features/_delta_log`` 파일 이름(읽기만), PostgreSQL
              ``pipeline_runs``, ``run_artifacts``(읽기만).

[이유] Airflow 이미지에는 scikit-learn, MLflow 가 없다(ADR 0008) — 그래서 지난 학습이 읽은 특징
버전은
       MLflow 가 아니라 실행 기록(``ml.train`` 작업이 남긴 산출물)에서 찾는다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from mdp.ml.data import feature_table_dir, latest_version

__all__ = ["FEATURE_ARTIFACT", "TRAIN_JOB", "last_trained_version", "should_train"]

TRAIN_JOB: Final = "ml.train"
FEATURE_ARTIFACT: Final = "gold/kr_vol_features"


def last_trained_version(dsn: str) -> int | None:
    """[쓰임] 성공한 마지막 ``ml.train`` 이 읽은 특징 표 버전. 한 번도 없으면 None."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as connection:
        row = connection.execute(
            "SELECT a.table_version FROM run_artifacts a JOIN pipeline_runs r USING (run_id)"
            " WHERE r.job = %s AND r.status = 'succeeded' AND a.artifact_path = %s"
            " AND a.table_version IS NOT NULL ORDER BY r.started_at DESC LIMIT 1",
            (TRAIN_JOB, FEATURE_ARTIFACT),
        ).fetchone()
    return None if row is None else int(row[0])


def should_train(lake: Path, dsn: str) -> bool:
    """[쓰임] 특징 표의 지금 버전이 지난 학습의 버전과 다르면(또는 학습한 적이 없으면) True."""
    current = latest_version(feature_table_dir(lake))
    return last_trained_version(dsn) != current
