"""조회 API 의 진짜 읽는 쪽 시험 — 레이크(손으로 만든 작은 Delta 표) · 꺼진 PostgreSQL ·
(있으면) 실제 DB.

- 레이크: 작은 Delta 표를 임시 폴더에 만들어 읽는다(DuckDB delta 확장이 없으면 건너뜀).
- PostgreSQL: 닿지 않는 주소로 503 이 되는지는 늘 본다. 실제 DB 시험은 ``MDP_TEST_PG_DSN`` 이
  있을 때만.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mdp.api.app import create_app
from mdp.api.lake import DuckLakeReader
from mdp.api.pg import PostgresReader
from mdp.api.store import StoreUnavailableError, UnavailableStore
from tests.mdp.api.fakes import FakeDb

BASE_DSN = os.environ.get("MDP_TEST_PG_DSN")
SCHEMA_STRING = json.dumps(
    {
        "type": "struct",
        "fields": [
            {"name": n, "type": t, "nullable": True, "metadata": {}}
            for n, t in [
                ("symbol", "string"),
                ("trade_date", "date"),
                ("bar_time", "string"),
                ("open", "decimal(18,2)"),
                ("high", "decimal(18,2)"),
                ("low", "decimal(18,2)"),
                ("close", "decimal(18,2)"),
                ("volume", "long"),
                ("cum_value", "decimal(28,0)"),
                ("minute_of_day", "integer"),
                ("session", "string"),
            ]
        ],
    }
)


def _write_minute_table(root: Path) -> None:
    """[쓰임] 종목 005930 의 2026-10-26 분봉 2 개 · 000660 의 1 개를 담은 Delta 표 (버전 0 하나)."""
    duckdb = pytest.importorskip("duckdb")
    table = root / "silver" / "kr_minute_bars"
    (table / "_delta_log").mkdir(parents=True)
    parquet = table / "part-0.parquet"
    con = duckdb.connect()
    con.execute(
        "COPY (SELECT * FROM (VALUES"
        " ('005930', DATE '2026-10-26', '090100', 101.10::DECIMAL(18,2), 102.00::DECIMAL(18,2),"
        "  100.00::DECIMAL(18,2), 101.50::DECIMAL(18,2), 7::BIGINT, 1000::DECIMAL(28,0), 541,"
        "  'regular'),"
        " ('005930', DATE '2026-10-26', '090000', 100.00::DECIMAL(18,2), 101.00::DECIMAL(18,2),"
        "  99.90::DECIMAL(18,2), 101.10::DECIMAL(18,2), 5::BIGINT, 500::DECIMAL(28,0), 540,"
        "  'regular'),"
        " ('000660', DATE '2026-10-26', '090000', 1.00::DECIMAL(18,2), 1.00::DECIMAL(18,2),"
        "  1.00::DECIMAL(18,2), 1.00::DECIMAL(18,2), 1::BIGINT, 1::DECIMAL(28,0), 540,"
        "  'regular'))"
        " t(symbol, trade_date, bar_time, open, high, low, close, volume, cum_value,"
        f" minute_of_day, session)) TO '{parquet.as_posix()}' (FORMAT parquet)"
    )
    con.close()
    log = [
        {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}},
        {
            "metaData": {
                "id": str(uuid.uuid4()),
                "format": {"provider": "parquet", "options": {}},
                "schemaString": SCHEMA_STRING,
                "partitionColumns": [],
                "configuration": {},
            }
        },
        {
            "add": {
                "path": "part-0.parquet",
                "partitionValues": {},
                "size": parquet.stat().st_size,
                "modificationTime": 0,
                "dataChange": True,
            }
        },
    ]
    (table / "_delta_log" / "00000000000000000000.json").write_text(
        "\n".join(json.dumps(entry) for entry in log), encoding="utf-8"
    )


def test_lake_reader_reads_small_delta_table(tmp_path: Path) -> None:
    _write_minute_table(tmp_path)
    reader = DuckLakeReader(tmp_path)
    try:
        try:
            page = reader.minutes("005930", date(2026, 10, 26))
        except StoreUnavailableError as exc:
            pytest.skip(f"DuckDB delta 확장을 쓸 수 없다: {exc}")
        assert page is not None
        assert page.silver_version == 0
        assert [b.bar_time for b in page.bars] == ["090000", "090100"]  # 분 순서로
        assert str(page.bars[0].close) == "101.10"
        assert sum(b.volume for b in page.bars) == 12
        assert reader.minutes("005930", date(2026, 10, 27)) is None
        assert reader.minutes("999999", date(2026, 10, 26)) is None
        assert reader.ping() == "silver/kr_minute_bars v0"
    finally:
        reader.close()


def test_lake_reader_503_when_table_missing(tmp_path: Path) -> None:
    reader = DuckLakeReader(tmp_path)  # 표가 없는 빈 레이크
    with pytest.raises(StoreUnavailableError, match="레이크 표가 없다"):
        reader.minutes("005930", date(2026, 10, 26))
    with pytest.raises(StoreUnavailableError):
        reader.ping()


def test_unreachable_postgres_is_503_not_500() -> None:
    """닿지 않는 DB 주소 — 연결 풀이 시간 안에 못 얻으면 503 (비밀번호 · 주소는 싣지 않는다)."""
    reader = PostgresReader("postgresql://nobody:secret-pw@127.0.0.1:1/none", pool_timeout_s=0.5)
    with TestClient(create_app(reader, FakeLakeForHealth())) as client:
        response = client.get("/v1/daily/005930")
        health = client.get("/health")
    assert response.status_code == 503
    assert "secret-pw" not in response.text and "127.0.0.1" not in response.text
    assert health.status_code == 503
    assert health.json()["postgres"]["ok"] is False


class FakeLakeForHealth:
    def ping(self) -> str:
        return "ok"

    def minutes(self, symbol: str, day: date) -> None:
        return None


def test_missing_dsn_gives_unavailable_store() -> None:
    store = UnavailableStore("PostgreSQL 주소가 없다 (MDP_PG_DSN)")
    with TestClient(create_app(store, FakeLakeForHealth())) as client:
        response = client.get("/v1/symbols")
    assert response.status_code == 503
    assert "MDP_PG_DSN" in response.json()["detail"]


def test_fake_db_still_satisfies_protocol() -> None:
    """[이유] 가짜가 약속(DbReader)에서 벗어나면 mypy 가 잡지만, 시험도 한 번 부른다."""
    assert FakeDb().ping() == "연결됨"


# ---------------------------------------------------------------- 실제 PostgreSQL (있을 때만)
@pytest.mark.postgres
@pytest.mark.skipif(not BASE_DSN, reason="MDP_TEST_PG_DSN 없음")
def test_postgres_reader_against_real_tables() -> None:
    psycopg = pytest.importorskip("psycopg")
    from psycopg.conninfo import make_conninfo

    from mdp.runlog.migrate import apply_migrations

    assert BASE_DSN is not None
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(BASE_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
        try:
            dsn = make_conninfo(BASE_DSN, options=f"-c search_path={schema}")
            with psycopg.connect(dsn, autocommit=True) as pg:
                apply_migrations(pg)
                run_id = uuid.uuid4()
                pg.execute(
                    "INSERT INTO pipeline_runs (run_id, job, status, started_at, finished_at,"
                    " code_version, params, params_sha256, host)"
                    " VALUES (%s, 'serve.kr_daily', 'succeeded', now() - interval '3 seconds',"
                    " now(), 'abc', '{}', %s, 'h')",
                    (run_id, "0" * 64),
                )
                pg.execute(
                    "INSERT INTO gold_kr_daily (symbol, trade_date, m_open, m_high, m_low, m_close,"
                    " has_closing_bar, m_volume, m_after_hours_volume, result, gold_version,"
                    " loaded_run_id) VALUES ('005930', '2026-10-26', 100, 102, 99, 101.5, true,"
                    " 10, 0, 'match_raw', 4, %s)",
                    (run_id,),
                )
            reader = PostgresReader(dsn)
            reader.open()
            try:
                assert reader.ping() == "연결됨"
                (item,) = reader.symbols()
                assert (item.symbol, item.days) == ("005930", 1)
                page = reader.daily("005930", None, None, 10)
                assert page is not None and page.gold_version == 4
                assert str(page.bars[0].m_close) == "101.50"  # numeric(18,2) 의 끝 0 이 남는다
                assert reader.daily("999999", None, None, 10) is None
                (run,) = reader.runs("serve.kr_daily", 5)
                assert run.run_id == run_id and run.seconds is not None
                # 이 앱의 연결은 읽기 전용 세션이다 — 관리자 주소를 줘도 쓰지 못한다
                with pytest.raises(StoreUnavailableError):
                    reader._fetch("DELETE FROM gold_kr_daily")
            finally:
                reader.close()
        finally:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
