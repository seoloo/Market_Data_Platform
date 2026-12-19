"""국내 주식 검산 시험 — 작은 표로 '같으면 합격 · 한 칸이라도 다르면 실패' 를 본다 (Delta 없이)."""

from __future__ import annotations

from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb")

from mdp.query.check_kr import _audit_recount, _gold_recount, _invariants  # noqa: E402

MINUTES = """
CREATE TABLE m AS SELECT * FROM (VALUES
  ('005930', DATE '2026-10-26', '090000', 540, 100.00, 102.00, 99.00, 101.00, 10, 'regular'),
  ('005930', DATE '2026-10-26', '090100', 541, 101.00, 103.00, 100.00, 102.00, 20, 'regular'),
  ('005930', DATE '2026-10-26', '153000', 930, 102.00, 102.00, 102.00, 102.00, 30,
   'closing_auction'),
  ('005930', DATE '2026-10-26', '160000', 960, 102.00, 102.00, 102.00, 102.00, 5, 'after_hours')
) t(symbol, trade_date, bar_time, minute_of_day, open, high, low, close, volume, session)
"""
GAPS = """
CREATE TABLE g AS SELECT * FROM (VALUES
  ('005930', DATE '2026-10-26', 'intraday', 542, 929, 388, FALSE)
) t(symbol, trade_date, kind, start_minute, end_minute, minutes, market_wide)
"""
AUDIT = """
CREATE TABLE a AS SELECT * FROM (VALUES
  ('005930', DATE '2026-10-26', 4, 2, 1, 1, '090000', '153000', 1, 388, 0)
) t(symbol, trade_date, bars, regular_bars, closing_bars, after_hours_bars, first_bar_time,
    closing_bar_time, gap_runs, gap_minutes, market_wide_gap_minutes)
"""
DAILY = """
CREATE TABLE d AS SELECT * FROM (VALUES
  ('005930', DATE '2026-10-26', 'raw', 100.00, 103.00, 99.00, 102.00),
  ('005930', DATE '2026-10-26', 'adjusted', 100.00, 103.00, 99.00, 102.00)
) t(symbol, trade_date, price_basis, open, high, low, close)
"""
GOLD = """
CREATE TABLE gd AS SELECT * FROM (VALUES
  ('005930', DATE '2026-10-26', 100.00, 103.00, 99.00, 102.00, TRUE, 65, 5, 'match_raw')
) t(symbol, trade_date, m_open, m_high, m_low, m_close, has_closing_bar, m_volume,
    m_after_hours_volume, result)
"""


def _con() -> Any:
    con = duckdb.connect()
    for sql in (MINUTES, GAPS, AUDIT, DAILY, GOLD):
        con.execute(sql)
    return con


def test_consistent_tables_pass_every_check() -> None:
    con = _con()
    invariants = _invariants(con)
    assert invariants.passed and invariants.detail["minute_rows"] == 4
    assert _audit_recount(con).passed
    gold = _gold_recount(con)
    assert gold.passed and gold.detail["results"] == {"match_raw": 1}


def test_one_differing_audit_cell_fails_and_names_the_column() -> None:
    con = _con()
    con.execute("UPDATE a SET closing_bars = 0")
    result = _audit_recount(con)
    assert result.passed is False and result.detail["differing_columns"] == {"closing_bars": 1}


def test_after_hours_volume_is_kept_out_of_gold_prices_but_in_volume() -> None:
    con = _con()
    con.execute("UPDATE gd SET m_volume = 60")  # 장 후 5 주를 빼먹은 값
    result = _gold_recount(con)
    assert result.passed is False and result.detail["differing_columns"] == {"m_volume": 1}


def test_broken_bar_and_duplicate_key_are_counted() -> None:
    con = _con()
    con.execute("UPDATE m SET high = 98.00 WHERE bar_time = '090000'")
    con.execute("INSERT INTO m SELECT * FROM m WHERE bar_time = '090100'")
    result = _invariants(con)
    assert result.passed is False
    assert (result.detail["bad_range"], result.detail["duplicate_keys"]) == (1, 1)
