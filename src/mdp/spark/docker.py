"""호스트에서 Spark 이미지로 우리 명령 하나를 돌린다 (compose 의 ``spark`` 서비스).

언제 쓰나: 호스트 쪽 흐름(재처리 · 벤치마크)이 중간에 Spark 단계를 부를 때.
읽고 쓰는 것: ``docker compose run --rm spark python -m <모듈>`` — 그 모듈이 읽고 쓰는 것.

[이유] Spark 는 Docker 안에서만 돈다(Windows 에 Java · Hadoop 을 깔지 않음). 호스트 흐름은 그 단계의
       종료 코드와 마지막 JSON 로그만 받는다.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Final

from mdp.logs import log_json

__all__ = ["REPO_ROOT", "run_in_spark", "spark_command"]

REPO_ROOT: Final = Path(__file__).resolve().parents[3]
SPARK_RUN: Final = ("docker", "compose", "run", "--rm", "spark", "python", "-m")


def spark_command(module: str, *args: str, runlog: bool = True) -> list[str]:
    """[쓰임] Spark 이미지로 우리 명령 하나를 돌리는 명령줄.
    [이유] ``runlog=False`` 는 컨테이너의 실행 기록 주소를 비운다 — 샘플처럼 진짜 실행 기록에 섞이면
           안 되는 실행에서."""
    if runlog:
        return [*SPARK_RUN, module, *args]
    return [*SPARK_RUN[:4], "-e", "MDP_PG_DSN=", *SPARK_RUN[4:], module, *args]


def run_in_spark(command: list[str], label: str) -> list[str]:
    """[쓰임] 단계 명령 하나를 돌리고 JSON 로그 줄들을 돌려준다. 실패하면 마지막 출력과 함께 멈춘다.
    [이유] Git Bash 가 ``/lake/...`` 를 Windows 경로로 바꾸지 않게 ``MSYS_NO_PATHCONV`` 를 켠다."""
    env = {**os.environ, "MSYS_NO_PATHCONV": "1", "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    logs = [line for line in completed.stdout.splitlines() if line.startswith("{")]
    log_json(event="step", step=label, returncode=completed.returncode, last_logs=logs[-3:])
    if completed.returncode != 0:
        raise RuntimeError(f"{label} 실패: {completed.stderr[-1500:]}")
    return logs
