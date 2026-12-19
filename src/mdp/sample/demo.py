"""키 없는 샘플 시연 — 명령 하나로 Bronze → Silver → 검산 → Gold (→ Kafka 재생 → 스트림 봉 → 대사).

언제 쓰나: 저장소를 받은 사람이 키 · 실제 자료 없이 파이프라인 전체를 돌려 볼 때, 호스트에서::

    python -m mdp.sample.demo                # 배치만
    python -m mdp.sample.demo --with-stream  # + Kafka 재생 · 스트림 1분봉 · 대사

읽고 쓰는 것: ``data/sample/`` 아래에만 (Bronze · 레이크 · 정답지 · 결과 ``result.json``) ·
              Kafka 샘플 토픽(``--with-stream``).
              진짜 레이크 · 진짜 원문 토픽 · 실행 기록은 건드리지 않는다.

흐름 — 단계마다 **진짜 자료에 쓰는 명령 그대로** 부른다(다른 것은 레이크 위치 · 토픽뿐):
1. 샘플 만들기(:mod:`mdp.sample.generate`) — 가짜 원천 + 진짜 받기 코드 → Bronze, 정답지.
2. Silver · Gold (Spark 컨테이너, ``mdp.silver.kr_stocks`` · ``mdp.gold.kr_stocks``).
3. DuckDB 검산(``mdp.query.check_kr``) — 실패하면 멈춘다.
4. 정답지 확인(:mod:`mdp.sample.verify`).
5. (``--with-stream``) Kafka 켜기 → 재생(:mod:`mdp.sample.replay`) → ``mdp.stream.kis_bars``
   (장 마감 확정 포함) → ``mdp.reconcile.kis_daily`` → 대사 정답 확인.

[이유] 시연기는 순서만 안다(ADR 0011). 시연 전용 계산이 있으면 '시연은 되는데 진짜는 안 되는' 일이
       생긴다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from typing import Any

from mdp.logs import log_json, setup_cli_logging
from mdp.sample.generate import SAMPLE_ROOT, generate
from mdp.sample.verify import Check, verify_batch, verify_stream
from mdp.spark.docker import REPO_ROOT, run_in_spark, spark_command

__all__ = ["main", "run_demo"]


def _point_to_sample() -> None:
    """[쓰임] 이 프로세스와 Docker 단계가 샘플 레이크 · Bronze 를 보게 한다."""
    os.environ["MDP_LAKE_ROOT"] = str(SAMPLE_ROOT / "lake")
    os.environ["MDP_BRONZE_ROOT"] = str(SAMPLE_ROOT / "bronze")
    os.environ.pop("MDP_PG_DSN", None)


def _host(module: str, *args: str) -> None:
    """[쓰임] 호스트에서 우리 명령 하나 (같은 파이썬) — 실패하면 멈춘다."""
    completed = subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    logs = [line for line in completed.stdout.splitlines() if line.startswith("{")]
    log_json(event="step", step=module, returncode=completed.returncode, last_logs=logs[-1:])
    if completed.returncode != 0:
        raise RuntimeError(f"{module} 실패: {completed.stdout[-1500:]}{completed.stderr[-500:]}")


def _spark(module: str, *args: str) -> None:
    run_in_spark(spark_command(module, *args, runlog=False), module)


def _start_kafka() -> None:
    """[쓰임] Kafka 를 켜고 건강해질 때까지 기다린다(최대 2 분)."""
    compose = ["docker", "compose", "--profile", "stream"]
    subprocess.run([*compose, "up", "-d", "kafka"], cwd=REPO_ROOT, check=True, capture_output=True)
    for _ in range(40):
        health = subprocess.run(
            [*compose, "ps", "kafka", "--format", "{{.Health}}"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        if "healthy" in health and "unhealthy" not in health:
            return
        time.sleep(3)
    raise RuntimeError("Kafka 가 2 분 안에 건강해지지 않았다")


def run_demo(with_stream: bool) -> list[Check]:
    """[쓰임] 흐름 1 ~ 5 — 확인 목록을 돌려준다."""
    from mdp.sample.market import build_market
    from mdp.sample.replay import REPLAY_DAY, SAMPLE_TOPIC, expected_statuses

    _point_to_sample()
    expected = generate()  # 1 단계
    _spark("mdp.silver.kr_stocks")  # 2 단계
    _spark("mdp.gold.kr_stocks")
    _host("mdp.query.check_kr")  # 3 단계
    checks = verify_batch(expected)  # 4 단계
    if with_stream:  # 5 단계
        _start_kafka()
        day = REPLAY_DAY.isoformat()
        _spark("mdp.sample.replay")
        _spark(
            "mdp.stream.kis_bars",
            "--topic",
            SAMPLE_TOPIC,
            "--checkpoint-name",
            "sample",
            "--fresh",
            "--finalize-date",
            day,
        )
        _spark("mdp.reconcile.kis_daily", "--date", day)
        checks += verify_stream({"day": day, "statuses": expected_statuses(build_market())})
    return checks


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 모두 맞으면 종료 코드 0."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.sample.demo")
    parser.add_argument("--with-stream", action="store_true", help="Kafka 재생 · 스트림 · 대사까지")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    checks = run_demo(args.with_stream)
    elapsed_s = round(time.perf_counter() - started, 1)
    for check in checks:
        log_json(
            event="check",
            name=check.name,
            ok=check.ok,
            **({} if check.ok else {"expected": check.expected, "actual": check.actual}),
        )
    passed = sum(c.ok for c in checks)
    result: dict[str, Any] = {
        "passed": passed,
        "total": len(checks),
        "elapsed_s": elapsed_s,
        "checks": [{"name": c.name, "ok": c.ok} for c in checks],
    }
    (SAMPLE_ROOT / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log_json(event="summary", passed=f"{passed}/{len(checks)}", elapsed_s=elapsed_s)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
