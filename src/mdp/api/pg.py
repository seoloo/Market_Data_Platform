"""PostgreSQL 에서 읽는 쪽 — 일봉 복사본 ``gold_kr_daily`` · 실행 기록 ``pipeline_runs`` (읽기만).

언제 쓰나: :func:`mdp.api.app.create_app_from_env` 가 ``MDP_PG_DSN`` 으로 만든다.
읽고 쓰는 것: PostgreSQL 만 읽는다. 연결은 연결 풀(psycopg_pool)로 재사용한다.

[이유] 연결마다 ``default_transaction_read_only=on`` 을 켠다 — 접속 역할이 ``mdp_reader`` (SELECT
       만, 마이그레이션 008)여도, 실수로 관리자 주소를 줘도 이 앱이 쓰지 못하게 하는 두 번째 자물쇠.
       풀은 ``open(wait=False)`` 로 연다 — 켤 때 DB 가 꺼져 있어도 앱은 떠야 분봉 경로가 산다.
       DB 가 없으면 요청이 풀 대기 시간(기본 3 초) 뒤 503 이 된다.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Final

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from mdp.api.schemas import DailyBar, DailyPage, RunItem, SymbolItem
from mdp.api.store import StoreUnavailableError

__all__ = ["PostgresReader"]

POOL_MIN_SIZE: Final = 1
POOL_MAX_SIZE: Final = 4
DEFAULT_POOL_TIMEOUT_S: Final = 3.0
CONNECT_TIMEOUT_S: Final = 3
READ_ONLY_OPTION: Final = "-c default_transaction_read_only=on"
DAILY_COLUMNS: Final = (
    "trade_date, m_open, m_high, m_low, m_close, has_closing_bar, m_volume, m_after_hours_volume,"
    " raw_open, raw_high, raw_low, raw_close, raw_volume,"
    " adjusted_open, adjusted_high, adjusted_low, adjusted_close, adjusted_volume,"
    " result, volume_gap"
)


class PostgresReader:
    """[쓰임] :class:`mdp.api.store.DbReader` 의 PostgreSQL 구현."""

    def __init__(self, dsn: str, pool_timeout_s: float = DEFAULT_POOL_TIMEOUT_S) -> None:
        # [이유] 풀 인자의 options 는 주소 안의 options 를 덮어쓴다 — 주소에 있으면 이어 붙인다.
        given = str(conninfo_to_dict(dsn).get("options") or "")
        options = f"{given} {READ_ONLY_OPTION}".strip()
        self._pool: ConnectionPool[Any] = ConnectionPool(
            dsn,
            min_size=POOL_MIN_SIZE,
            max_size=POOL_MAX_SIZE,
            timeout=pool_timeout_s,
            open=False,
            kwargs={
                "autocommit": True,
                "connect_timeout": CONNECT_TIMEOUT_S,
                "options": options,
            },
        )

    def open(self) -> None:
        """[쓰임] 풀을 연다 — 기다리지 않는다(DB 가 꺼져 있어도 반환)."""
        self._pool.open(wait=False)

    def close(self) -> None:
        self._pool.close()

    def _fetch(self, sql: str, params: dict[str, object] | None = None) -> list[dict[str, Any]]:
        """[쓰임] SELECT 하나 — 연결을 못 얻거나 질의가 실패하면 StoreUnavailableError.
        [이유] 오류 글에는 종류만 싣는다 — psycopg 오류 글에 접속 주소가 들어갈 수 있다."""
        try:
            with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                rows: list[dict[str, Any]] = cur.fetchall()
                return rows
        except (psycopg.Error, OSError) as exc:
            raise StoreUnavailableError(
                f"PostgreSQL 에서 읽지 못했다 ({type(exc).__name__})"
            ) from exc
        except Exception as exc:  # 풀 대기 시간 초과(PoolTimeout) 등 — 종류만 알리고 503
            if type(exc).__module__.startswith("psycopg_pool"):
                raise StoreUnavailableError(
                    f"PostgreSQL 연결을 얻지 못했다 ({type(exc).__name__})"
                ) from exc
            raise

    def ping(self) -> str:
        self._fetch("SELECT 1 AS ok")
        return "연결됨"

    def symbols(self) -> list[SymbolItem]:
        rows = self._fetch(
            "SELECT symbol, min(trade_date) AS first_date, max(trade_date) AS last_date,"
            " count(*)::int AS days FROM gold_kr_daily GROUP BY symbol ORDER BY symbol"
        )
        return [SymbolItem.model_validate(row) for row in rows]

    def daily(
        self, symbol: str, start: date | None, end: date | None, limit: int
    ) -> DailyPage | None:
        conditions = ["symbol = %(symbol)s"]
        params: dict[str, object] = {"symbol": symbol, "limit": limit}
        if start is not None:
            conditions.append("trade_date >= %(start)s")
            params["start"] = start
        if end is not None:
            conditions.append("trade_date <= %(end)s")
            params["end"] = end
        rows = self._fetch(
            f"SELECT {DAILY_COLUMNS}, gold_version, loaded_run_id FROM gold_kr_daily"
            f" WHERE {' AND '.join(conditions)} ORDER BY trade_date LIMIT %(limit)s",
            params,
        )
        if not rows:
            # 기간 안에 날이 없는 것과 종목이 없는 것을 가른다 (앞은 200 · 빈 목록, 뒤는 404).
            lineage = self._fetch(
                "SELECT gold_version, loaded_run_id FROM gold_kr_daily WHERE symbol = %(symbol)s"
                " LIMIT 1",
                {"symbol": symbol},
            )
            if not lineage:
                return None
            return DailyPage(bars=[], **lineage[0])
        lineages = {(row["gold_version"], row["loaded_run_id"]) for row in rows}
        # 복사는 표 전체를 한 트랜잭션에 바꾼다 — 섞여 있으면 복사본이 이상하다
        if len(lineages) != 1:
            raise StoreUnavailableError("복사본의 계보가 섞여 있다 (gold_version · loaded_run_id)")
        gold_version, loaded_run_id = lineages.pop()
        bars = [DailyBar.model_validate(row) for row in rows]
        return DailyPage(bars=bars, gold_version=gold_version, loaded_run_id=loaded_run_id)

    def runs(self, job: str | None, limit: int) -> list[RunItem]:
        where = "WHERE job = %(job)s" if job is not None else ""
        rows = self._fetch(
            "SELECT run_id, job, status, started_at, finished_at,"
            " extract(epoch FROM finished_at - started_at)::float8 AS seconds,"
            f" code_version, params_sha256, error FROM pipeline_runs {where}"
            " ORDER BY started_at DESC LIMIT %(limit)s",
            {"job": job, "limit": limit},
        )
        return [RunItem.model_validate(row) for row in rows]
