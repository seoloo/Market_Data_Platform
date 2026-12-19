"""Gold → PostgreSQL 복사 시험.

- 행을 글자로 바꾸는 모양은 늘 본다(DuckDB).
- 실제 복사 · 체크섬은 PostgreSQL(``MDP_TEST_PG_DSN``)과 실제 Gold 표가 모두 있을 때만 돈다.
  시험마다 새 스키마에 써서 실제 조회용 표를 건드리지 않는다.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from mdp.serve.kr_daily import COLUMNS, row_text_sql


def test_row_text_marks_nulls_and_keeps_decimal_scale() -> None:
    duckdb = pytest.importorskip("duckdb")
    values = dict.fromkeys(COLUMNS, "NULL")
    values |= {
        "symbol": "'005930'",
        "trade_date": "DATE '2026-10-26'",
        "m_open": "CAST(101 AS DECIMAL(18, 2))",
        "has_closing_bar": "TRUE",
        "m_volume": "CAST(65 AS BIGINT)",
    }
    select = ", ".join(f"{v} AS {c}" for c, v in values.items())
    query = f"SELECT {row_text_sql('VARCHAR')} FROM (SELECT {select})"
    (row,) = duckdb.connect().execute(query).fetchall()
    parts = row[0].split("|")
    assert parts[:3] == ["005930", "2026-10-26", "101.00"]
    assert parts[COLUMNS.index("has_closing_bar")] == "true"
    assert parts[COLUMNS.index("raw_close")] == "∅"  # 빈 칸도 자리를 지킨다
    assert len(parts) == len(COLUMNS)


GOLD = Path(__file__).resolve().parents[2] / "data" / "lake" / "gold" / "kr_daily_from_minutes"
BASE_DSN = os.environ.get("MDP_TEST_PG_DSN")


@pytest.mark.postgres
@pytest.mark.skipif(
    not BASE_DSN or not (GOLD / "_delta_log").is_dir(), reason="PostgreSQL 또는 실제 Gold 없음"
)
def test_copy_is_idempotent_and_checksums_match() -> None:
    psycopg = pytest.importorskip("psycopg")
    pytest.importorskip("duckdb")
    from psycopg.conninfo import make_conninfo

    from mdp.serve.kr_daily import copy_table

    assert BASE_DSN is not None
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(BASE_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
        try:
            dsn = make_conninfo(BASE_DSN, options=f"-c search_path={schema}")
            first = copy_table(dsn, str(uuid.uuid4()), schema)
            second = copy_table(dsn, str(uuid.uuid4()), schema)
            assert first.rows > 0 and first.delta_sha256 == first.postgres_sha256
            assert (second.rows, second.postgres_sha256) == (first.rows, first.postgres_sha256)
            count = admin.execute(f'SELECT count(*) FROM "{schema}".gold_kr_daily').fetchone()
            assert count is not None and count[0] == first.rows  # 두 번 넣어도 한 벌
        finally:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
