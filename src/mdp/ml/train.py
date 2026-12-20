"""``python -m mdp.ml.train`` — 특징 표를 읽어 학습, 평가하고 MLflow 에 기록, 승격 판정까지.

언제 쓰나: Airflow 주간 DAG 의 ``train`` 작업(이미지 ``mdp-ml``) 또는 손으로::

    docker compose --profile db --profile ml run --rm ml-train

읽고 쓰는 것:
- 읽기: ``<레이크>/gold/kr_vol_features`` (Delta 버전을 고정해 DuckDB 로)
- 쓰기: MLflow 서버(실험, 모델 등록, 별칭), 실행 기록(작업 ``ml.train``, PostgreSQL)

[이유] 한 번 돌 때 학습한 모델은 판정과 무관하게 새 버전으로 등록하고, 별칭 ``champion`` 은 기준
모델 둘과
       현재 champion 을 모두 이길 때만 옮긴다(:mod:`mdp.ml.promote`). 실행 기록에는 읽은 특징 표
       버전을 남겨
       다음 주 ``check_version`` 이 같은 버전이면 건너뛰게 한다(:mod:`mdp.ml.version`).
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Sequence
from pathlib import Path

from mdp.logs import log_json, setup_cli_logging
from mdp.ml.data import lake_root, read_features
from mdp.ml.fit import DEFAULT_SEED, TrainConfig, fit_and_evaluate
from mdp.ml.promote import apply_decision
from mdp.ml.tracking import MlflowTracking, tracking_uri
from mdp.ml.version import FEATURE_ARTIFACT, TRAIN_JOB
from mdp.runlog.recorder import (
    Artifact,
    NullRecorder,
    PostgresRecorder,
    RunRecorder,
    code_version,
    peak_memory_bytes,
    record_run,
)

__all__ = ["main", "run_training"]

BYTES_PER_MB = 1024 * 1024


def _git_commit() -> str:
    """[쓰임] 환경 변수 ``MDP_GIT_COMMIT``(컨테이너에는 .git 이 없다) 또는 git 이 알려 주는 커밋."""
    return os.environ.get("MDP_GIT_COMMIT") or code_version()


def run_training(
    recorder: RunRecorder,
    uri: str,
    root: Path,
    config: TrainConfig,
    feature_version: int | None,
) -> bool:
    """[쓰임] 학습 한 번. 별칭 ``champion`` 이 옮겨졌으면 True."""
    params = {**config.as_params(), "feature_version": feature_version, "mlflow_uri": uri}
    with record_run(recorder, TRAIN_JOB, params) as run:
        started = time.monotonic()
        data = read_features(root, feature_version)
        tracking = MlflowTracking(uri)
        previous = tracking.champion_predict()
        evaluation = fit_and_evaluate(
            data, config, champion=None if previous is None else previous[1]
        )
        seconds = time.monotonic() - started
        memory = peak_memory_bytes()
        lineage = {
            "feature_table": FEATURE_ARTIFACT,
            "feature_version": str(data.feature_version),
            "silver_version": str(data.silver_version),
            "git_commit": _git_commit(),
            "mdp_run_id": str(run.run_id),
        }
        mlflow_run_id, version = tracking.log_run(
            evaluation,
            config,
            lineage,
            seconds,
            None if memory is None else memory / BYTES_PER_MB,
            None if previous is None else previous[0],
        )
        promoted = apply_decision(tracking, version, evaluation.decision)
        tracking.mark_applied(mlflow_run_id, promoted, version)
        run.add(
            Artifact(
                FEATURE_ARTIFACT,
                "gold",
                "read",
                row_count=len(data),
                table_version=data.feature_version,
            )
        )
        log_json(
            event="trained",
            mlflow_run_id=mlflow_run_id,
            model_version=version,
            promoted=promoted,
            reason=evaluation.decision.reason,
            test_rmse={k: round(v["rmse"], 6) for k, v in evaluation.test.items()},
            feature_version=data.feature_version,
            silver_version=data.silver_version,
            seconds=round(seconds, 1),
        )
    return promoted


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.ml.train")
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    parser.add_argument("--mlflow-uri", default=tracking_uri())
    parser.add_argument(
        "--feature-version",
        type=int,
        default=None,
        help="읽을 특징 표 Delta 버전(없으면 가장 새 것)",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    config = TrainConfig(seed=args.seed)
    if args.pg_dsn:
        with PostgresRecorder(args.pg_dsn) as recorder:
            run_training(recorder, args.mlflow_uri, lake_root(), config, args.feature_version)
    else:
        log_json(event="runlog_off", reason="MDP_PG_DSN 없음 — 실행 기록 없이")
        run_training(NullRecorder(), args.mlflow_uri, lake_root(), config, args.feature_version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
