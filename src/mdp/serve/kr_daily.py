"""Gold 국내 주식 하루 봉 → PostgreSQL 복사와 체크섬 대조.

언제 쓰나: Gold(:mod:`mdp.gold.kr_stocks`)를 만든 뒤, 호스트에서::

    python -m mdp.serve.kr_daily

읽고 쓰는 것: ``<lake>/gold/kr_daily_from_minutes`` (DuckDB 로 읽기) → PostgreSQL ``gold_kr_daily``
              (표 전체를 지우고 다시 넣음) · 실행 기록(작업 ``serve.kr_daily``, 체크섬 · 행 수 ·
              복사한 Delta 버전).

흐름:
1. PostgreSQL 마이그레이션 적용(표가 없으면 만든다).
2. DuckDB 가 PostgreSQL 을 붙여(ATTACH) **한 트랜잭션** 안에서 표를 비우고 Delta 의 최신 버전을
   넣는다 — 중간에 실패하면 지우기까지 되돌아가 반쪽 복사가 남지 않는다.
3. 같은 행을 같은 순서 · 같은 글자 모양으로 이어 붙인 SHA-256 을 **Delta 쪽(DuckDB)** 과
   **PostgreSQL 쪽(자체 SQL)** 에서 따로 계산해 비교한다. 다르면 :class:`DataIntegrityError`.

[이유] 같은 데이터가 두 곳에 있으면 어긋날 수 있다 — 원본은 Delta 하나로 정하고, 복사본은 복사할
       때마다 체크섬으로 같은지 증명한다(ADR 0004). PostgreSQL 은 작은 조회용 표만 받는다 — 이 표는
       753 줄이다. 실수(double) 칸(``close_ratio_to_raw``)은 두 엔진이 글자로 바꾸는 모양이 달라
       복사하지 않는다(다른 칸으로 다시 계산할 수 있다).
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mdp.errors import DataIntegrityError
from mdp.logs import log_json, setup_cli_logging
from mdp.query.duck import connect, delta_source, latest_delta_version
from mdp.runlog.recorder import Artifact, PostgresRecorder, record_run
from mdp.spark.session import table_path

__all__ = ["COLUMNS", "CopyResult", "copy_table", "main", "row_text_sql"]

SOURCE: Final = ("gold", "kr_daily_from_minutes")
TARGET: Final = "gold_kr_daily"
COLUMNS: Final = (
    "symbol",
    "trade_date",
    "m_open",
    "m_high",
    "m_low",
    "m_close",
    "has_closing_bar",
    "m_volume",
    "m_after_hours_volume",
    "raw_open",
    "raw_high",
    "raw_low",
    "raw_close",
    "raw_volume",
    "adjusted_open",
    "adjusted_high",
    "adjusted_low",
    "adjusted_close",
    "adjusted_volume",
    "result",
    "volume_gap",
)
"""복사하고 체크섬에 넣는 칸 (복사 정보 ``gold_version`` · ``loaded_run_id`` 는 빼고 데이터만)."""
ORDER: Final = "symbol, trade_date"


def row_text_sql(text_type: str) -> str:
    """[쓰임] 한 행 → 글자 하나 (칸 사이 ``|``, 빈 값은 ``∅``).
              ``text_type`` 은 DuckDB ``VARCHAR`` · PostgreSQL ``text``.
    [이유] 두 엔진이 numeric(18,2) · bigint · boolean · date 를 글자로 바꾸는 모양이 같다
           (``101.00`` · ``true`` · ``2026-10-26``). 빈 값을 표시해 '빈 칸이 어디였나' 도 해시에
           들어가게 한다(그냥 이어 붙이면 빈 칸이 사라져 다른 행이 같은 글자가 될 수 있다)."""
    parts = ", ".join(f"coalesce(CAST({c} AS {text_type}), '∅')" for c in COLUMNS)
    return f"concat_ws('|', {parts})"


@dataclass(frozen=True, slots=True)
class CopyResult:
    """[쓰임] 복사 결과."""

    rows: int
    gold_version: int
    delta_sha256: str
    postgres_sha256: str


def copy_table(pg_dsn: str, run_id: str, schema: str = "public") -> CopyResult:
    """[쓰임] 흐름 1 ~ 3 — Gold 하루 봉을 PostgreSQL 로 옮기고 체크섬을 맞춘다.
    [이유] ``schema`` 는 시험이 실제 표를 건드리지 않게 따로 만든 스키마에 쓰려고 둔다(DSN 의
           ``search_path`` 와 같게 준다)."""
    import psycopg

    from mdp.runlog.migrate import apply_migrations

    # 1 단계: 표 준비.
    with psycopg.connect(pg_dsn, autocommit=True) as pg:
        apply_migrations(pg)
    version = latest_delta_version(Path(table_path(*SOURCE)))
    source = delta_source(*SOURCE, version)

    # 2 단계: 한 트랜잭션 안에서 비우고 넣기.
    con = connect()
    try:
        con.execute("INSTALL postgres")
        con.execute("LOAD postgres")
        attach_dsn = pg_dsn.replace("'", "''")  # 접속 문자열 안 따옴표가 SQL 을 깨지 않게
        con.execute(f"ATTACH '{attach_dsn}' AS pg (TYPE postgres)")
        columns = ", ".join(COLUMNS)
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(f"DELETE FROM pg.{schema}.{TARGET}")
            con.execute(
                f"""INSERT INTO pg.{schema}.{TARGET} ({columns}, gold_version, loaded_run_id)
                    SELECT {columns}, {version}, '{run_id}'::UUID FROM {source}"""
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        # 3 단계: 양쪽 체크섬.
        delta_row = con.execute(
            f"SELECT count(*), sha256(coalesce(string_agg({row_text_sql('VARCHAR')}, '~'"
            f" ORDER BY {ORDER}), '')) FROM {source}"
        ).fetchone()
    finally:
        con.close()
    with psycopg.connect(pg_dsn) as pg:
        pg_row = pg.execute(
            f"SELECT count(*), encode(sha256(convert_to(coalesce(string_agg("
            f"{row_text_sql('text')}, '~' ORDER BY {ORDER}), ''), 'UTF8')), 'hex')"
            f" FROM {schema}.{TARGET}"
        ).fetchone()
    assert delta_row is not None and pg_row is not None
    result = CopyResult(int(pg_row[0]), version, str(delta_row[1]), str(pg_row[1]))
    if int(delta_row[0]) != result.rows or result.delta_sha256 != result.postgres_sha256:
        raise DataIntegrityError(
            f"복사본이 원본과 다르다: 행 {delta_row[0]} vs {pg_row[0]}, "
            f"체크섬 {result.delta_sha256[:16]} vs {result.postgres_sha256[:16]}"
        )
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 복사하고 결과를 남긴다. PostgreSQL 주소는 꼭 있어야 한다(복사할 곳)."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.serve.kr_daily")
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    args = parser.parse_args(argv)
    if not args.pg_dsn:
        parser.error("복사할 PostgreSQL 주소가 없다 (--pg-dsn 또는 MDP_PG_DSN)")
    with (
        PostgresRecorder(args.pg_dsn) as recorder,
        record_run(recorder, "serve.kr_daily", {}) as run,
    ):
        result = copy_table(args.pg_dsn, str(run.run_id))
        run.add(
            Artifact(
                f"postgres/{TARGET}",
                "gold",
                f"copied_from_v{result.gold_version}",
                sha256=result.postgres_sha256,
                row_count=result.rows,
                table_version=result.gold_version,
            )
        )
        log_json(
            event="copied",
            rows=result.rows,
            gold_version=result.gold_version,
            checksum_equal=result.delta_sha256 == result.postgres_sha256,
            sha256=result.postgres_sha256,
            run_id=str(run.run_id),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
