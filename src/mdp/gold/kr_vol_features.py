"""변동성 예측 특징 표 ``gold/kr_vol_features`` — 종목, 날마다 한 줄 (E-2, ADR 0014).

언제 쓰나: 유니버스 Silver(:mod:`mdp.silver.kr_universe`)를 만든 뒤, Spark 이미지 안에서::

    docker compose --profile spark run --rm spark python -m mdp.gold.kr_vol_features

읽고 쓰는 것:
- 읽기: ``<lake>/silver/kr_universe_prices`` (Delta 버전을 먼저 알아내 그 버전으로 읽는다)
- 쓰기: ``<lake>/gold/kr_vol_features`` (Delta, 표 전체를 다시 씀), 실행 기록(작업
``gold.kr_vol_features``)

열 (ADR 0014 2 절): ``symbol``, ``trade_date``, ``ret_1d``, ``vol_5d``, ``vol_20d``, ``vol_60d``,
``volume_ratio_20d``, ``market_vol_20d``, ``label_vol_20d``, ``silver_version``, ``run_id``.

[이유] 특징은 **그날 종가까지의 값만** 쓴다(미래 데이터 금지, AGENTS.md §2). 창은 모두 그 종목의 행
       순서(``trade_date`` 오름차순) 기준 ``rowsBetween`` 이다 — 수정주가 종가라 액면분할,
       무상증자가 가짜
       수익률을 만들지 않는다. 정답 ``label_vol_20d`` 만 앞 20 행을 본다(그 때문에 학습에서 분할
       사이에
       20 거래일 간격을 둔다, :mod:`mdp.ml.split`).
       정밀도를 잃은 종가(``close_precision_lost``)가 낀 수익률은 null 이고, 창 안에 null 이
       하나라도
       있으면 그 창의 값도 null 이다(조용히 줄여서 셈하지 않는다 — fail-closed).
       Silver 버전이 지난번과 같으면 쓰지 않는다 — 표 버전이 입력이 바뀔 때만 바뀌어야 Airflow 주간
       DAG 가 학습을 건너뛸 수 있다(``--force`` 로 코드를 바꾼 뒤에는 다시 쓴다).
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from typing import Any, Final

from mdp.logs import log_json, setup_cli_logging
from mdp.runlog.recorder import Artifact, NullRecorder, PostgresRecorder, RunRecorder, record_run
from mdp.silver.kr_stocks import write_table
from mdp.spark.session import spark_session, table_path

__all__ = [
    "ANNUALIZATION_DAYS",
    "FEATURE_TABLE",
    "LABEL_HORIZON_DAYS",
    "build_features",
    "main",
    "run_gold",
]

FEATURE_TABLE: Final = "kr_vol_features"
SOURCE_TABLE: Final = "kr_universe_prices"
ANNUALIZATION_DAYS: Final = 252
"""연율화에 곱하는 거래일 수의 제곱근 — 일간 표준편차 × √252."""
LABEL_HORIZON_DAYS: Final = 20
"""정답이 보는 앞 거래일 수."""
VOL_WINDOWS: Final = (5, 20, 60)
VOLUME_RATIO_DAYS: Final = 20


def _realized_vol(returns: str, window: Any, size: int) -> Any:
    """[쓰임] 창 안 수익률 ``size`` 개의 표준편차(n-1) × √252. 창이 덜 찼거나 null 이 있으면 null.
    [이유] 표준편차는 null 을 건너뛰고 셈하므로, 개수를 따로 세어 ``size`` 와 다르면 null 로
    둔다."""
    from pyspark.sql import functions as F

    return F.when(
        F.count(returns).over(window) == size,
        F.stddev_samp(returns).over(window) * F.sqrt(F.lit(float(ANNUALIZATION_DAYS))),
    )


def build_features(prices: Any, silver_version: int, run_id: str) -> Any:
    """[쓰임] Silver 일봉 → 특징 표 DataFrame.
    [이유] ``ret_1d`` 는 앞 행과 자기 행 종가가 모두 정밀도를 잃지 않았을 때만 있다.
           ``volume_ratio_20d`` 는 **앞** 20 행(오늘 제외) 평균 거래량으로 나눈다 — 오늘 거래량이
           자기 분모에 들어가지 않게. 평균이 0 이면(거래정지 20 일) null.
           ``market_vol_20d`` 는 같은 날 전 종목 ``vol_20d`` 의 평균(null 은 뺀다)이다."""
    from pyspark.sql import Window
    from pyspark.sql import functions as F

    ordered = Window.partitionBy("symbol").orderBy("trade_date")

    def trailing(size: int) -> Any:
        return ordered.rowsBetween(-(size - 1), 0)

    base = prices.select(
        "symbol",
        "trade_date",
        F.col("close").cast("double").alias("close"),
        F.col("volume").cast("double").alias("volume"),
        F.col("close_precision_lost").alias("lost"),
    )
    prev_close = F.lag("close").over(ordered)
    prev_lost = F.lag("lost").over(ordered)
    with_ret = base.withColumn(
        "ret_1d",
        F.when(
            ~F.col("lost") & ~prev_lost & (F.col("close") > 0) & (prev_close > 0),
            F.log(F.col("close") / prev_close),
        ),
    )
    features = with_ret
    for size in VOL_WINDOWS:
        features = features.withColumn(
            f"vol_{size}d", _realized_vol("ret_1d", trailing(size), size)
        )
    previous = ordered.rowsBetween(-VOLUME_RATIO_DAYS, -1)
    previous_mean = F.avg("volume").over(previous)
    features = features.withColumn(
        "volume_ratio_20d",
        F.when(
            (F.count("volume").over(previous) == VOLUME_RATIO_DAYS) & (previous_mean > 0),
            F.col("volume") / previous_mean,
        ),
    ).withColumn(
        "label_vol_20d",
        _realized_vol("ret_1d", ordered.rowsBetween(1, LABEL_HORIZON_DAYS), LABEL_HORIZON_DAYS),
    )
    by_day = Window.partitionBy("trade_date")
    return features.withColumn("market_vol_20d", F.avg("vol_20d").over(by_day)).select(
        "symbol",
        "trade_date",
        "ret_1d",
        "vol_5d",
        "vol_20d",
        "vol_60d",
        "volume_ratio_20d",
        "market_vol_20d",
        "label_vol_20d",
        F.lit(silver_version).alias("silver_version"),
        F.lit(run_id).alias("run_id"),
    )


def _latest_version(spark: Any, path: str) -> int:
    from delta.tables import DeltaTable

    return int(DeltaTable.forPath(spark, path).history(1).collect()[0]["version"])


def _built_from(spark: Any, path: str) -> int | None:
    """[쓰임] 이미 있는 특징 표가 읽은 Silver 버전. 표가 없거나 버전이 여럿이면 None(다시
    만든다)."""
    from delta.tables import DeltaTable

    if not DeltaTable.isDeltaTable(spark, path):
        return None
    versions = spark.read.format("delta").load(path).select("silver_version").distinct().collect()
    return int(versions[0][0]) if len(versions) == 1 else None


def run_gold(recorder: RunRecorder, *, force: bool = False) -> tuple[int, int, bool]:
    """[쓰임] 특징 표를 만들고 실행 기록에 남긴다. (표 버전, 줄 수, 새로 썼나)를 돌려준다."""
    source = table_path("silver", SOURCE_TABLE)
    target = table_path("gold", FEATURE_TABLE)
    with record_run(recorder, "gold.kr_vol_features", {"force": force}) as run:
        spark = spark_session("gold.kr_vol_features")
        spark.sparkContext.setLogLevel("ERROR")
        silver_version = _latest_version(spark, source)
        if not force and _built_from(spark, target) == silver_version:
            version = _latest_version(spark, target)
            rows = int(spark.read.format("delta").load(target).count())
            log_json(
                event="features_up_to_date",
                table=f"gold/{FEATURE_TABLE}",
                version=version,
                silver_version=silver_version,
            )
            written = False
        else:
            prices = spark.read.format("delta").option("versionAsOf", silver_version).load(source)
            frame = build_features(prices, silver_version, str(run.run_id))
            version, rows = write_table(frame, "gold", FEATURE_TABLE)
            log_json(
                event="table",
                table=f"gold/{FEATURE_TABLE}",
                version=version,
                rows=rows,
                silver_version=silver_version,
            )
            written = True
        run.add(
            Artifact(
                f"gold/{FEATURE_TABLE}",
                "gold",
                "rebuilt" if written else "unchanged",
                row_count=rows,
                table_version=version,
            )
        )
        run.add(Artifact(f"silver/{SOURCE_TABLE}", "silver", "read", table_version=silver_version))
    return version, rows, written


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행 (Spark 이미지 안에서)."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.gold.kr_vol_features")
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    parser.add_argument(
        "--force", action="store_true", help="Silver 버전이 같아도 다시 쓴다(특징 코드를 바꾼 뒤)"
    )
    args = parser.parse_args(argv)
    if args.pg_dsn:
        with PostgresRecorder(args.pg_dsn) as recorder:
            run_gold(recorder, force=args.force)
    else:
        log_json(event="runlog_off", reason="MDP_PG_DSN 없음 — 실행 기록 없이")
        run_gold(NullRecorder(), force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
