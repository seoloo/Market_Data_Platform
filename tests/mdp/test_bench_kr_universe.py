"""벤치마크 시험 — DuckDB 쪽 생존 편향 SQL 을 손으로 셈한 작은 자료로, 답 맞대기 규칙을 따로 본다.

Spark 쪽은 Gold 함수 그대로라 ``tests/mdp/spark`` 에서 이미 시험한다. 실제 자료로 두 엔진이 같은지는
``python -m mdp.bench.kr_universe`` 가 본다.
"""

from __future__ import annotations

import math

import pytest

from mdp.bench.kr_universe import COLUMNS, SURVIVORSHIP_SQL, _rows, compare

PRICES = """
CREATE TABLE prices AS SELECT symbol, CAST(trade_date AS DATE) AS trade_date,
       CAST(close AS DECIMAL(18, 2)) AS close, FALSE AS close_precision_lost
FROM (VALUES
  ('A', '2020-12-30', 100), ('A', '2021-12-30', 110), ('A', '2022-06-30', 120),
  ('B', '2020-12-30', 50),  ('B', '2021-06-29', 25),
  ('C', '2021-03-02', 9),   ('C', '2021-12-30', 10),  ('C', '2022-06-30', 12)
) t(symbol, trade_date, close)
"""
LISTINGS = """
CREATE TABLE listings AS SELECT symbol, CAST(delisted_on AS DATE) AS delisted_on
FROM (VALUES ('A', NULL), ('B', '2021-06-30'), ('C', NULL)) t(symbol, delisted_on)
"""


def test_survivorship_sql_matches_hand_count() -> None:
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect()
    con.execute(PRICES)
    con.execute(LISTINGS)
    [row] = _rows(con.execute(SURVIVORSHIP_SQL).fetchall())
    # 2021 만 셈한다: 2022 는 6 월에 자료가 끝났고, C 는 2020 년 말에 없었다.
    assert (row["year"], row["members_at_start"], row["delisted_in_year"], row["survivors"]) == (
        2021,
        2,
        1,
        1,
    )
    assert math.isclose(row["mean_return_all"], (0.10 - 0.50) / 2)  # A +10 %, B 폐지 전 −50 %
    assert math.isclose(row["mean_return_survivors"], 0.10)
    assert math.isclose(row["survivorship_bias"], 0.30)


def _row(year: int, mean: float | None) -> dict[str, object]:
    row: dict[str, object] = dict.fromkeys(COLUMNS, 0)
    row |= {"year": year, "mean_return_all": mean}
    return row


def test_compare_allows_float_noise_but_not_real_differences() -> None:
    base = [_row(2021, 0.1)]
    assert compare(base, [_row(2021, 0.1 + 1e-15)]) == []
    assert compare(base, [_row(2021, 0.1001)]) == ["2021 mean_return_all: 0.1 vs 0.1001"]
    assert compare(base, [_row(2021, None)]) == ["2021 mean_return_all: 0.1 vs None"]
    assert compare(base, [_row(2022, 0.1)])[0].startswith("해 목록이 다르다")
