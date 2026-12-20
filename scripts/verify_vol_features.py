"""특징 표 ``gold/kr_vol_features`` 를 Spark 와 다른 엔진(DuckDB)으로 다시 셈해 맞댄다 (ADR 0014).

사용::

    python scripts/verify_vol_features.py            # MDP_LAKE_ROOT 또는 <저장소>/data/lake

무엇을 보나: Silver ``kr_universe_prices`` 에서 DuckDB 창 함수로 수익률, 변동성 셋, 거래량 비율,
시장 평균, 정답을 다시 셈해 특징 표와 줄마다 맞댄다.
열마다 null 위치가 다른 줄 수와 값 차이의 최댓값을 보인다.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import duckdb

LAKE = Path(
    os.environ.get("MDP_LAKE_ROOT") or Path(__file__).resolve().parents[1] / "data" / "lake"
)
COLUMNS = (
    "ret_1d",
    "vol_5d",
    "vol_20d",
    "vol_60d",
    "volume_ratio_20d",
    "market_vol_20d",
    "label_vol_20d",
)


def _vol(rows: str, size: int) -> str:
    return (
        f"CASE WHEN count(ret) OVER ({rows}) = {size}"
        f" THEN stddev_samp(ret) OVER ({rows}) * sqrt(252) END"
    )


def main() -> int:
    silver = (LAKE / "silver" / "kr_universe_prices").as_posix()
    gold = (LAKE / "gold" / "kr_vol_features").as_posix()
    con = duckdb.connect()
    con.execute("INSTALL delta")
    con.execute("LOAD delta")
    part = "PARTITION BY symbol ORDER BY trade_date"
    previous = f"{part} ROWS BETWEEN 20 PRECEDING AND 1 PRECEDING"
    silver_version = con.execute(
        f"SELECT DISTINCT silver_version FROM delta_scan('{gold}')"
    ).fetchall()
    version = silver_version[0][0]
    con.execute(
        f"""
        CREATE TEMP TABLE mine AS
        WITH base AS (
            SELECT symbol, trade_date, close::DOUBLE AS c, volume::DOUBLE AS v,
                   close_precision_lost AS lost
            FROM delta_scan('{silver}', version => {version})
        ), r AS (
            SELECT *, CASE WHEN NOT lost AND NOT lag(lost) OVER w AND c > 0 AND lag(c) OVER w > 0
                           THEN ln(c / lag(c) OVER w) END AS ret
            FROM base WINDOW w AS ({part})
        ), f AS (
            SELECT symbol, trade_date, ret,
                {_vol(part + " ROWS BETWEEN 4 PRECEDING AND CURRENT ROW", 5)} AS vol_5d,
                {_vol(part + " ROWS BETWEEN 19 PRECEDING AND CURRENT ROW", 20)} AS vol_20d,
                {_vol(part + " ROWS BETWEEN 59 PRECEDING AND CURRENT ROW", 60)} AS vol_60d,
                CASE WHEN count(v) OVER ({previous}) = 20 AND avg(v) OVER ({previous}) > 0
                     THEN v / avg(v) OVER ({previous}) END AS volume_ratio_20d,
                {_vol(part + " ROWS BETWEEN 1 FOLLOWING AND 20 FOLLOWING", 20)} AS label_vol_20d
            FROM r
        )
        SELECT *, avg(vol_20d) OVER (PARTITION BY trade_date) AS market_vol_20d FROM f
        """
    )
    total = con.execute(f"SELECT count(*) FROM delta_scan('{gold}')").fetchone()
    print(f"특징 표 {total[0]:,} 줄, Silver 버전 {version}")
    ok = True
    for name in COLUMNS:
        mine = "mine.ret" if name == "ret_1d" else f"mine.{name}"
        row = con.execute(
            f"""
            SELECT count(*) FILTER (WHERE ({mine} IS NULL) <> (g.{name} IS NULL)),
                   max(abs({mine} - g.{name})),
                   count(*) FILTER (WHERE g.{name} IS NULL),
                   count(*)
            FROM delta_scan('{gold}') g JOIN mine USING (symbol, trade_date)
            """
        ).fetchone()
        null_mismatch, max_diff, nulls, joined = row
        print(
            f"{name:18s} null 위치 다른 줄 {null_mismatch}, 값 차이 최댓값 {max_diff},"
            f" null 줄 {nulls:,} / {joined:,}"
        )
        ok = (
            ok
            and null_mismatch == 0
            and (max_diff is None or max_diff < 1e-9)
            and joined == total[0]
        )
    print("일치" if ok else "불일치")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
