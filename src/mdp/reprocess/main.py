"""재처리 실행 — 규칙 값을 바꿔 Silver → Gold 를 다시 돌리고 바뀐 것을 보고한다.

언제 쓰나: 호스트에서 (Spark 단계는 이 명령이 Docker 로 띄운다)::

    python -m mdp.reprocess.main --market-wide-min-minutes 30

읽고 쓰는 것: 국내 주식 Silver · Gold Delta 표(다시 씀, 이전 버전은 이력에 남음) ·
              보고 ``<lake>/_reports/reprocess/kr-<시각>.json`` · 실행 기록(작업 ``reprocess``,
              ``MDP_PG_DSN`` 이 있을 때).

바꿔 보는 규칙: **시장 전체 빈 구간 기준(분)** — 모든 종목이 함께 몇 분 넘게 비어야 '시장 전체' 로
볼지(기본 10). 이 값은 빈 구간 표의 ``market_wide`` 와 날 감사의 ``market_wide_gap_minutes`` 만
바꿔야 하고, 가격 · 거래량 · 장 구간 · Gold 표는 그대로여야 한다 — 보고가 그것을 숫자로 보인다.

흐름:
1. 표마다 지금 버전을 적는다(``before``) — 되돌릴 곳.
2. Silver(바꾼 규칙) → Gold 를 차례로 다시 돌린다(같은 Bronze, 평소와 같은 명령).
3. 표마다 새 버전(``after``)을 적고, ``before`` ↔ ``after`` 를 행 단위로 비교한다
   (:mod:`mdp.reprocess.diff`).
4. 보고를 남긴다 — 되돌리려면 :mod:`mdp.reprocess.restore`.

[이유] 단계마다 기존 명령을 그대로 부른다 — 재처리 전용 코드가 따로 있으면 '평소 결과' 와 '재처리
       결과' 가 다른 코드에서 나올 수 있다.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from mdp.logs import log_json, setup_cli_logging
from mdp.reprocess.diff import current_versions, diff_all, log_diffs
from mdp.runlog.recorder import NullRecorder, PostgresRecorder, RunRecorder, record_run
from mdp.spark.docker import run_in_spark, spark_command
from mdp.spark.session import lake_root

__all__ = ["main", "reprocess"]


def reprocess(market_wide_min_minutes: int, recorder: RunRecorder) -> dict[str, Any]:
    """[쓰임] 흐름 1 ~ 4 — 바꾼 규칙으로 다시 만들고 표마다 바뀐 것을 보고로 남긴다."""
    rule = {"market_wide_min_minutes": market_wide_min_minutes}
    with record_run(recorder, "reprocess", {"rule": rule}) as run:
        before = current_versions()  # 1 단계: 되돌릴 곳.
        log_json(event="before", versions=before)
        rule_arg = ["--market-wide-min-minutes", str(market_wide_min_minutes)]
        run_in_spark(spark_command("mdp.silver.kr_stocks", *rule_arg), "silver")  # 2 단계
        run_in_spark(spark_command("mdp.gold.kr_stocks"), "gold")
        after = current_versions()  # 3 단계: 바뀐 것.
        diffs = diff_all(before, after)
        log_diffs(diffs)
        report: dict[str, Any] = {  # 4 단계: 보고.
            "rule": rule,
            "before": before,
            "after": after,
            "diffs": [{**asdict(d), "identical": d.identical} for d in diffs],
            "run_id": str(run.run_id),
            "restore": "docker compose run --rm spark python -m mdp.reprocess.restore"
            " --report <이 파일>",
        }
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = lake_root() / "_reports" / "reprocess" / f"kr-{stamp}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        log_json(event="report", path=str(path))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행 (호스트에서)."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.reprocess.main")
    parser.add_argument(
        "--market-wide-min-minutes",
        required=True,
        type=int,
        help="시장 전체 빈 구간 기준(분) — 바꿔 볼 규칙 값 (평소 10)",
    )
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    args = parser.parse_args(argv)
    if args.pg_dsn:
        with PostgresRecorder(args.pg_dsn) as recorder:
            reprocess(args.market_wide_min_minutes, recorder)
    else:
        log_json(event="runlog_off", reason="MDP_PG_DSN 없음 — 실행 기록 없이")
        reprocess(args.market_wide_min_minutes, NullRecorder())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
