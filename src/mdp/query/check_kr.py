"""국내 주식 검산 — Spark 가 만든 Silver 감사, Gold 표를 DuckDB SQL 로 처음부터 다시 계산해 맞댄다.

언제 쓰나: Silver, Gold(:mod:`mdp.silver.kr_stocks`, :mod:`mdp.gold.kr_stocks`)를 만든 뒤,
           호스트에서::

    python -m mdp.query.check_kr                 # 전부
    python -m mdp.query.check_kr --layer silver  # Gold 를 다시 만들기 전 (Gold 를 읽지 않음)
    python -m mdp.query.check_kr --layer gold    # Gold 를 다시 만든 뒤

읽고 쓰는 것: ``silver/kr_minute_bars``, ``silver/kr_minute_gaps``,
              ``silver/kr_minute_audit_daily``, ``silver/kr_trading_calendar``,
              ``silver/kr_daily_bars``, ``gold/kr_daily_from_minutes`` (Delta, 읽기만)
              → 결과 JSON 한 줄씩, 실행 기록(작업 ``query.check_kr``, ``MDP_PG_DSN`` 이 있을 때).

검사 네 묶음 (앞의 셋은 하나라도 어기면 실패):
1. **불변 조건** — 깨끗한 분봉이 늘 지켜야 하는 것: (종목, 날, 분) 중복 없음, 빈 가격 없음,
   고가 ≥ 시가, 종가 ≥ 저가, 거래량 ≥ 0, 장 구간 이름은 셋 중 하나, 하루 안 분 = 봉 시각.
2. **날 감사 재계산** — 종목, 날마다 봉 수(구간별), 첫 봉, 마감 봉, 빈 구간 수와 길이를 분봉과
   빈 구간 표에서 다시 세어 Spark 의 ``kr_minute_audit_daily`` 와 칸마다 같은지 본다.
3. **Gold 재계산** — 분봉으로 만든 하루 시고저종, 거래량, 마감 봉 여부와 일봉 대조 판정
   (``result``)을 SQL 로 다시 만들어 ``kr_daily_from_minutes`` 와 칸마다 같은지 본다.
4. **달력 대조 (참고)** — 휴장일 달력이 '쉬는 날' 인데 분봉이 있는 종목, 날 수.

``--layer silver`` 는 1, 2, 4, ``--layer gold`` 는 3 만 본다.
[이유] 새 날이 Silver 까지만 들어온 때에는 Gold 가 아직 전날까지라 3 이 어긋나는 것이 정상이다.
       매일 DAG 는 Gold 를 만들기 전에 Silver 만, 만든 뒤에 Gold 를 검산한다(docs/AIRFLOW.md).

[이유] 같은 계산을 **다른 엔진**(Spark ↔ DuckDB)으로 한 번 더 하면, 한쪽 엔진, 한쪽 코드의 실수가
       드러난다(ADR 0003). 가격은 decimal 이라 두 엔진의 값이 소수점까지 같아야 한다.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, get_args

from mdp.logs import log_json, setup_cli_logging
from mdp.query.duck import connect, delta_source
from mdp.runlog.recorder import Artifact, NullRecorder, PostgresRecorder, RunRecorder, record_run

if TYPE_CHECKING:
    import duckdb

__all__ = ["CheckResult", "main", "run_checks"]

Scope = Literal["all", "silver", "gold"]
"""검산 범위 — ``silver`` 는 Gold 표를 읽지 않는다."""
SESSIONS: Final = ("regular", "closing_auction", "after_hours")
SILVER_VIEWS: Final = (
    ("silver", "kr_minute_bars", "m"),
    ("silver", "kr_minute_gaps", "g"),
    ("silver", "kr_minute_audit_daily", "a"),
    ("silver", "kr_trading_calendar", "cal"),
    ("silver", "kr_daily_bars", "d"),
)
GOLD_VIEWS: Final = (("gold", "kr_daily_from_minutes", "gd"),)


@dataclass(frozen=True, slots=True)
class CheckResult:
    """[쓰임] 검사 하나의 결과. ``passed`` 가 None 이면 합격 판정 없는 참고 값."""

    name: str
    passed: bool | None
    detail: dict[str, object]


def _views(con: duckdb.DuckDBPyConnection, scope: Scope) -> None:
    """[쓰임] 검산에 쓰는 표를 짧은 이름의 뷰로 (최신 버전).
    [이유] ``silver`` 범위는 Gold 를 건드리지 않는다 — 처음 실행에는 Gold 표가 아직 없다."""
    views = SILVER_VIEWS if scope == "silver" else SILVER_VIEWS + GOLD_VIEWS
    for layer, name, view in views:
        con.execute(f"CREATE OR REPLACE VIEW {view} AS SELECT * FROM {delta_source(layer, name)}")


def _invariants(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """[쓰임] 1 묶음 — 한 번 훑어서 어긴 행 수를 센다(모두 0 이어야 합격)."""
    sessions = ", ".join(f"'{s}'" for s in SESSIONS)
    row = con.execute(
        f"""
        SELECT
            count(*) AS minute_rows,
            count(*) - count(DISTINCT (symbol, trade_date, bar_time)) AS duplicate_keys,
            count(*) FILTER (WHERE open IS NULL OR high IS NULL OR low IS NULL
                                OR close IS NULL OR volume IS NULL) AS null_rows,
            count(*) FILTER (WHERE high < greatest(open, close)
                                OR low > least(open, close)) AS bad_range,
            count(*) FILTER (WHERE volume < 0) AS negative_volume,
            count(*) FILTER (WHERE session IS NULL OR session NOT IN ({sessions})) AS bad_session,
            count(*) FILTER (WHERE minute_of_day <> CAST(substr(bar_time, 1, 2) AS INT) * 60
                                                  + CAST(substr(bar_time, 3, 2) AS INT))
                AS wrong_minute
        FROM m
        """
    ).fetchone()
    assert row is not None
    names = (
        "minute_rows",
        "duplicate_keys",
        "null_rows",
        "bad_range",
        "negative_volume",
        "bad_session",
        "wrong_minute",
    )
    detail: dict[str, object] = dict(zip(names, (int(v) for v in row), strict=True))
    violations = sum(int(v) for v in row[1:])
    return CheckResult("invariants", violations == 0, detail)


AUDIT_COLUMNS: Final = (
    "bars",
    "regular_bars",
    "closing_bars",
    "after_hours_bars",
    "first_bar_time",
    "closing_bar_time",
    "gap_runs",
    "gap_minutes",
    "market_wide_gap_minutes",
)


def _audit_recount(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """[쓰임] 2 묶음 — 날 감사를 분봉, 빈 구간에서 다시 세어 칸마다 맞댄다."""
    differs = ", ".join(
        f"count(*) FILTER (WHERE r.{c} IS DISTINCT FROM a.{c}) AS {c}" for c in AUDIT_COLUMNS
    )
    row = con.execute(
        f"""
        WITH days AS (
            SELECT symbol, trade_date,
                   count(*) AS bars,
                   count(*) FILTER (WHERE session = 'regular') AS regular_bars,
                   count(*) FILTER (WHERE session = 'closing_auction') AS closing_bars,
                   count(*) FILTER (WHERE session = 'after_hours') AS after_hours_bars,
                   min(bar_time) AS first_bar_time,
                   max(bar_time) FILTER (WHERE session = 'closing_auction') AS closing_bar_time
            FROM m GROUP BY ALL
        ),
        gaps AS (
            SELECT symbol, trade_date, count(*) AS gap_runs, sum(minutes) AS gap_minutes,
                   sum(CASE WHEN market_wide THEN minutes ELSE 0 END) AS market_wide_gap_minutes
            FROM g GROUP BY ALL
        ),
        r AS (
            SELECT days.*, coalesce(gap_runs, 0) AS gap_runs,
                   coalesce(gap_minutes, 0) AS gap_minutes,
                   coalesce(market_wide_gap_minutes, 0) AS market_wide_gap_minutes
            FROM days LEFT JOIN gaps USING (symbol, trade_date)
        )
        SELECT (SELECT count(*) FROM r), (SELECT count(*) FROM a),
               (SELECT count(*) FROM r ANTI JOIN a USING (symbol, trade_date)),
               (SELECT count(*) FROM a ANTI JOIN r USING (symbol, trade_date)),
               {differs}
        FROM r JOIN a USING (symbol, trade_date)
        """
    ).fetchone()
    assert row is not None
    recounted, spark_rows, only_recount, only_spark = (int(v) for v in row[:4])
    by_column = {c: int(n) for c, n in zip(AUDIT_COLUMNS, row[4:], strict=True) if n}
    passed = only_recount == only_spark == 0 and not by_column
    detail: dict[str, object] = {
        "days_recounted": recounted,
        "days_in_spark": spark_rows,
        "only_recount": only_recount,
        "only_spark": only_spark,
        "differing_columns": by_column,
    }
    return CheckResult("audit_recount", passed, detail)


GOLD_COLUMNS: Final = (
    "m_open",
    "m_high",
    "m_low",
    "m_close",
    "has_closing_bar",
    "m_volume",
    "m_after_hours_volume",
    "result",
)


def _gold_recount(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """[쓰임] 3 묶음 — 분봉으로 만든 하루 봉과 일봉 대조 판정을 SQL 로 다시 만들어 맞댄다.
    [이유] 시가 = 첫 정규 봉의 시가, 종가 = 마지막 봉(마감 동시호가 봉, 없으면 마지막 정규 봉)의
           종가, 장 후 봉은 가격에서 뺀다 — Spark 쪽과 같은 정의를 SQL 로 따로 적는다."""
    differs = ", ".join(
        f"count(*) FILTER (WHERE r.{c} IS DISTINCT FROM gd.{c}) AS {c}" for c in GOLD_COLUMNS
    )

    def basis(name: str) -> str:
        return (
            f"SELECT symbol, trade_date, open AS {name}_open, high AS {name}_high,"
            f" low AS {name}_low, close AS {name}_close FROM d WHERE price_basis = '{name}'"
        )

    def same(prefix: str, part: str) -> str:
        return f"coalesce(m_{part} = {prefix}_{part}, FALSE)"

    raw = {p: same("raw", p) for p in ("open", "high", "low", "close")}
    adj = {p: same("adjusted", p) for p in ("open", "high", "low", "close")}
    row = con.execute(
        f"""
        WITH day_bars AS (
            SELECT symbol, trade_date,
                   arg_min(open, minute_of_day) AS m_open, max(high) AS m_high,
                   min(low) AS m_low, arg_max(close, minute_of_day) AS m_close,
                   bool_or(session = 'closing_auction') AS has_closing_bar
            FROM m WHERE session IN ('regular', 'closing_auction') GROUP BY ALL
        ),
        volumes AS (
            SELECT symbol, trade_date, sum(volume) AS m_volume,
                   sum(CASE WHEN session = 'after_hours' THEN volume ELSE 0 END)
                       AS m_after_hours_volume
            FROM m GROUP BY ALL
        ),
        joined AS (
            SELECT * FROM day_bars JOIN volumes USING (symbol, trade_date)
            LEFT JOIN ({basis("raw")}) USING (symbol, trade_date)
            LEFT JOIN ({basis("adjusted")}) USING (symbol, trade_date)
        ),
        r AS (
            SELECT *, CASE
                WHEN raw_close IS NULL THEN 'no_daily'
                WHEN {raw["open"]} AND {raw["high"]} AND {raw["low"]} AND {raw["close"]}
                    THEN 'match_raw'
                WHEN {adj["open"]} AND {adj["high"]} AND {adj["low"]} AND {adj["close"]}
                    THEN 'match_adjusted'
                WHEN NOT has_closing_bar AND {raw["open"]} AND {raw["high"]} AND {raw["low"]}
                    THEN 'no_closing_bar'
                WHEN NOT ({raw["open"]} OR {raw["high"]} OR {raw["low"]} OR {raw["close"]})
                    THEN 'price_basis_differs'
                ELSE 'other' END AS result
            FROM joined
        )
        SELECT (SELECT count(*) FROM r), (SELECT count(*) FROM gd),
               (SELECT count(*) FROM r ANTI JOIN gd USING (symbol, trade_date)),
               (SELECT count(*) FROM gd ANTI JOIN r USING (symbol, trade_date)),
               {differs}
        FROM r JOIN gd USING (symbol, trade_date)
        """
    ).fetchone()
    assert row is not None
    recounted, spark_rows, only_recount, only_spark = (int(v) for v in row[:4])
    by_column = {c: int(n) for c, n in zip(GOLD_COLUMNS, row[4:], strict=True) if n}
    passed = only_recount == only_spark == 0 and not by_column
    results = con.execute("SELECT result, count(*) FROM gd GROUP BY 1 ORDER BY 1").fetchall()
    detail: dict[str, object] = {
        "days_recounted": recounted,
        "days_in_spark": spark_rows,
        "only_recount": only_recount,
        "only_spark": only_spark,
        "differing_columns": by_column,
        "results": {str(k): int(v) for k, v in results},
    }
    return CheckResult("gold_recount", passed, detail)


def _calendar(con: duckdb.DuckDBPyConnection) -> CheckResult:
    """[쓰임] 4 묶음 (참고) — 달력이 쉬는 날이라는데 분봉이 있는 종목, 날, 달력이 없는 날."""
    row = con.execute(
        """
        SELECT count(*) FILTER (WHERE cal.is_open = FALSE),
               count(*) FILTER (WHERE cal.trade_date IS NULL)
        FROM (SELECT DISTINCT symbol, trade_date FROM m) days
        LEFT JOIN cal USING (trade_date)
        """
    ).fetchone()
    assert row is not None
    detail: dict[str, object] = {
        "minute_days_on_closed_calendar_days": int(row[0]),
        "minute_days_without_calendar": int(row[1]),
    }
    return CheckResult("calendar", None, detail)


def run_checks(con: duckdb.DuckDBPyConnection, scope: Scope = "all") -> list[CheckResult]:
    """[쓰임] 범위에 든 묶음을 차례로 — 결과 목록."""
    _views(con, scope)
    results: list[CheckResult] = []
    if scope != "gold":
        results += [_invariants(con), _audit_recount(con)]
    if scope != "silver":
        results.append(_gold_recount(con))
    if scope != "gold":
        results.append(_calendar(con))
    return results


def _run(recorder: RunRecorder, scope: Scope) -> bool:
    """[쓰임] 검산을 돌리고 결과를 로그, 실행 기록에 남긴다. 모두 합격이면 True."""
    with record_run(recorder, "query.check_kr", {"layer": scope}) as run:
        started = time.perf_counter()
        con = connect()
        try:
            results = run_checks(con, scope)
        finally:
            con.close()
        for result in results:
            log_json(event="check", name=result.name, passed=result.passed, **result.detail)
        passed = all(r.passed is not False for r in results)
        elapsed_s = round(time.perf_counter() - started, 2)
        checked = "silver" if scope == "silver" else "gold"
        run.add(Artifact("query/check_kr", checked, "passed" if passed else "failed"))
        log_json(event="summary", layer=scope, passed=passed, elapsed_s=elapsed_s)
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 모두 합격이면 종료 코드 0, 하나라도 실패면 1."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.query.check_kr")
    parser.add_argument("--layer", choices=get_args(Scope), default="all", help="검산 범위")
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    args = parser.parse_args(argv)
    if args.pg_dsn:
        with PostgresRecorder(args.pg_dsn) as recorder:
            passed = _run(recorder, args.layer)
    else:
        log_json(event="runlog_off", reason="MDP_PG_DSN 없음 — 실행 기록 없이")
        passed = _run(NullRecorder(), args.layer)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
