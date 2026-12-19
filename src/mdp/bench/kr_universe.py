"""벤치마크 — 국내 주식 유니버스 생존 편향 셈을 DuckDB 와 Spark 로 해서 답 · 시간을 맞댄다.

언제 쓰나: 유니버스 Silver(:mod:`mdp.silver.kr_universe`)가 있을 때, 호스트에서 (Spark 쪽은 이
           명령이 Docker 로 띄운다)::

    python -m mdp.bench.kr_universe --rounds 3

읽고 쓰는 것: ``silver/kr_universe_prices`` (348 만 줄, 969 종목, 2007 ~ 2026) ·
              ``silver/kr_listings`` (Delta, 읽기만)
              → 보고 ``<lake>/_reports/bench/kr-universe.json``.

과제: Gold ``kr_survivorship_yearly`` 와 같은 셈 — 해마다 연초 종목 수 · 그 해 폐지 수 · 전체 평균
수익률과 생존 종목만의 평균 · 중앙값. Spark 쪽은 Gold 가 실제로 쓰는 함수
(:func:`mdp.gold.kr_universe.survivorship_yearly`)를 그대로, DuckDB 쪽은 같은 정의를 SQL 로 따로
적었다(:data:`SURVIVORSHIP_SQL`).

비교 규칙: 정수 칸은 정확히, 실수 칸은 상대 오차 1e-9 안(두 엔진이 decimal 나눗셈 · 평균을 다른
정밀도로 한다).

시간: 판마다 엔진 안에서 '표 읽기 → 셈 → 결과 가져오기' 만 잰다. Spark 세션을 띄우는 시간과 Docker
컨테이너를 띄우는 시간은 따로 적는다.

[이유] 'Spark 와 DuckDB 를 왜 둘 다 쓰나' 를 말이 아니라 같은 자료 · 같은 답 · 시간으로 보인다
       (ADR 0003).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from mdp.logs import log_json, setup_cli_logging
from mdp.spark.session import lake_root

__all__ = ["INT_COLUMNS", "REAL_COLUMNS", "SURVIVORSHIP_SQL", "compare", "main"]

INT_COLUMNS: Final = (
    "year",
    "members_at_start",
    "delisted_in_year",
    "survivors",
    "no_price_in_year",
    "excluded_tiny_price",
)
REAL_COLUMNS: Final = (
    "mean_return_all",
    "mean_return_survivors",
    "median_return_all",
    "median_return_survivors",
    "survivorship_bias",
)
COLUMNS: Final = INT_COLUMNS + REAL_COLUMNS
REL_TOL: Final = 1e-9
SPARK_OUT: Final = "/lake/_reports/bench/kr-universe-spark.json"

SURVIVORSHIP_SQL: Final = """
WITH dated AS (SELECT *, year(trade_date) AS year FROM prices),
year_end AS (SELECT year, max(trade_date) AS year_end FROM dated GROUP BY year),
last_close AS (
    SELECT symbol, year, max(trade_date) AS trade_date,
           arg_max(close, trade_date) AS last_close,
           arg_max(close_precision_lost, trade_date) AS last_tiny
    FROM dated GROUP BY symbol, year
),
start AS (   -- 앞 해 마지막 거래일에 종가가 있던 종목
    SELECT l.symbol, l.year + 1 AS year, l.last_close AS start_close, l.last_tiny AS start_tiny
    FROM last_close l JOIN year_end e ON l.year = e.year AND l.trade_date = e.year_end
),
members AS (
    SELECT s.year, s.start_close, lc.last_close, li.delisted_on,
           s.start_tiny OR coalesce(lc.last_tiny, FALSE) AS tiny
    FROM start s
    JOIN (SELECT year FROM year_end WHERE month(year_end) = 12) USING (year)
    LEFT JOIN last_close lc ON lc.symbol = s.symbol AND lc.year = s.year
    LEFT JOIN (SELECT symbol, delisted_on FROM listings) li ON li.symbol = s.symbol
),
scored AS (
    SELECT *,
           CASE WHEN NOT tiny THEN CAST(last_close AS DOUBLE) / CAST(start_close AS DOUBLE) - 1
           END AS year_return,
           delisted_on IS NULL OR delisted_on > (SELECT max(trade_date) FROM prices) AS survivor,
           coalesce(year(delisted_on) = year, FALSE) AS delisted_in_year
    FROM members
)
SELECT year,
       count(*) AS members_at_start,
       sum(CAST(delisted_in_year AS INT)) AS delisted_in_year,
       sum(CAST(survivor AS INT)) AS survivors,
       sum(CAST(last_close IS NULL AS INT)) AS no_price_in_year,
       sum(CAST(tiny AS INT)) AS excluded_tiny_price,
       avg(year_return) AS mean_return_all,
       avg(year_return) FILTER (WHERE survivor) AS mean_return_survivors,
       median(year_return) AS median_return_all,
       median(year_return) FILTER (WHERE survivor) AS median_return_survivors,
       avg(year_return) FILTER (WHERE survivor) - avg(year_return) AS survivorship_bias
FROM scored GROUP BY year ORDER BY year
"""


def _rows(records: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """[쓰임] 결과 행 → 칸 이름 붙은 dict (정수는 int, 실수는 float)."""
    out = []
    for record in records:
        row: dict[str, Any] = {}
        for name, value in zip(COLUMNS, record, strict=True):
            if value is None:
                row[name] = None
            else:
                row[name] = int(value) if name in INT_COLUMNS else float(value)
        out.append(row)
    return out


def run_duckdb(rounds: int) -> dict[str, Any]:
    """[쓰임] DuckDB 로 ``rounds`` 판 — 판마다 새 연결로 표를 읽고 셈한다."""
    from mdp.query.duck import connect, delta_source

    seconds: list[float] = []
    rows: list[dict[str, Any]] = []
    for _ in range(rounds):
        started = time.perf_counter()
        con = connect()
        try:
            con.execute(
                "CREATE TEMP VIEW prices AS SELECT * FROM "
                + delta_source("silver", "kr_universe_prices")
            )
            con.execute(
                "CREATE TEMP VIEW listings AS SELECT * FROM "
                + delta_source("silver", "kr_listings")
            )
            records = con.execute(SURVIVORSHIP_SQL).fetchall()
        finally:
            con.close()
        seconds.append(round(time.perf_counter() - started, 3))
        rows = _rows(records)
    return {"engine": "duckdb", "seconds": seconds, "rows": rows}


def run_spark(rounds: int) -> dict[str, Any]:
    """[쓰임] Spark 로 ``rounds`` 판 (Spark 이미지 안) — 판마다 표를 새로 읽는다(캐시 없음).
    [이유] 셈은 Gold 가 쓰는 함수를 그대로 부른다 — 벤치마크용으로 따로 적으면 '실제로 도는 코드'
           를 재는 게 아니다."""
    from mdp.gold.kr_universe import survivorship_yearly
    from mdp.spark.session import spark_session, table_path

    started = time.perf_counter()
    spark = spark_session("bench.kr_universe")
    spark.sparkContext.setLogLevel("ERROR")
    session_s = round(time.perf_counter() - started, 3)
    seconds: list[float] = []
    rows: list[dict[str, Any]] = []
    for _ in range(rounds):
        started = time.perf_counter()
        prices = spark.read.format("delta").load(table_path("silver", "kr_universe_prices"))
        listings = spark.read.format("delta").load(table_path("silver", "kr_listings"))
        result = survivorship_yearly(prices, listings, "bench").select(*COLUMNS).collect()
        seconds.append(round(time.perf_counter() - started, 3))
        rows = _rows([tuple(r) for r in result])
    return {
        "engine": "spark",
        "session_start_s": session_s,
        "cores": os.environ.get("MDP_SPARK_CORES"),
        "driver_memory": os.environ.get("MDP_SPARK_MEMORY"),
        "seconds": seconds,
        "rows": rows,
    }


def compare(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> list[str]:
    """[쓰임] 두 결과를 칸마다 맞댄다 — 다른 곳 설명 목록(비면 같음).
    [이유] 정수는 정확히, 실수는 상대 오차 :data:`REL_TOL` 안. 둘 다 빈 값이면 같다."""
    problems: list[str] = []
    if [r["year"] for r in left] != [r["year"] for r in right]:
        return [f"해 목록이 다르다: {[r['year'] for r in left]} vs {[r['year'] for r in right]}"]
    for a, b in zip(left, right, strict=True):
        for name in COLUMNS:
            x, y = a[name], b[name]
            if x is None or y is None:
                same = x is None and y is None
            elif name in INT_COLUMNS:
                same = x == y
            else:
                same = math.isclose(x, y, rel_tol=REL_TOL, abs_tol=1e-12)
            if not same:
                problems.append(f"{a['year']} {name}: {x} vs {y}")
    return problems


def _host_path(container_path: str) -> Path:
    """[쓰임] 컨테이너의 ``/lake/...`` → 호스트 레이크 경로."""
    return lake_root() / container_path.removeprefix("/lake/")


def bench(rounds: int) -> dict[str, Any]:
    """[쓰임] 호스트에서 — DuckDB 를 돌리고, Spark 를 Docker 로 돌리고, 답을 맞대 보고를 남긴다."""
    from mdp.spark.docker import run_in_spark, spark_command

    duck = run_duckdb(rounds)
    log_json(event="engine", engine="duckdb", seconds=duck["seconds"])
    started = time.perf_counter()
    command = spark_command(
        "mdp.bench.kr_universe", "--engine", "spark", "--rounds", str(rounds), "--out", SPARK_OUT
    )
    run_in_spark(command, "spark")
    spark_command_s = round(time.perf_counter() - started, 1)
    spark = json.loads(_host_path(SPARK_OUT).read_text(encoding="utf-8"))
    log_json(
        event="engine",
        engine="spark",
        seconds=spark["seconds"],
        session_start_s=spark["session_start_s"],
        whole_command_s=spark_command_s,
    )
    problems = compare(duck["rows"], spark["rows"])
    report: dict[str, Any] = {
        "task": "kr_survivorship_yearly",
        "rounds": rounds,
        "years": len(duck["rows"]),
        "same_answer": not problems,
        "problems": problems,
        "duckdb": {k: v for k, v in duck.items() if k != "rows"},
        "spark": {
            **{k: v for k, v in spark.items() if k != "rows"},
            "whole_command_s": spark_command_s,
        },
        "host": {"os": platform.platform(), "cpus": os.cpu_count()},
        "rows": duck["rows"],
    }
    path = lake_root() / "_reports" / "bench" / "kr-universe.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log_json(event="summary", same_answer=not problems, problems=problems[:5], report=str(path))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 기본은 호스트 흐름 전체. ``--engine spark`` 는 Spark 이미지 안에서 한쪽만."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.bench.kr_universe")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--engine", choices=("spark",), help="(안쪽용) Spark 한쪽만 돌린다")
    parser.add_argument("--out", help="(안쪽용) 결과 JSON 경로")
    args = parser.parse_args(argv)
    if args.engine == "spark":
        result = run_spark(args.rounds)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        log_json(event="engine", engine="spark", seconds=result["seconds"])
        return 0
    report = bench(args.rounds)
    return 0 if report["same_answer"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
