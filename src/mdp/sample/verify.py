"""샘플 확인 — Spark 가 만든 Silver · Gold(· 대사) 표를 DuckDB 로 직접 읽어 정답지와 맞춘다.

언제 쓰나: 시연기(:mod:`mdp.sample.demo`)가 Silver · Gold 를 돌린 뒤. 레이크는 ``MDP_LAKE_ROOT``
           (시연기가 ``data/sample/lake`` 로 둔다).
읽고 쓰는 것: 샘플 레이크 Delta 표(읽기만) · ``data/sample/expected.json`` (읽기만).

[이유] 만든 엔진(Spark)과 확인하는 엔진(DuckDB)을 다르게 둔다(ADR 0003). 확인 하나하나가 '정답 =
       실제' 를 보여 주고, 하나라도 다르면 시연은 실패로 끝난다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mdp.query.duck import connect, delta_source

if TYPE_CHECKING:
    import duckdb

__all__ = ["Check", "verify_batch", "verify_stream"]


@dataclass(frozen=True, slots=True)
class Check:
    """[쓰임] 확인 하나 — 이름 · 정답 · 실제."""

    name: str
    expected: Any
    actual: Any

    @property
    def ok(self) -> bool:
        """[쓰임] 정답 = 실제."""
        return bool(self.expected == self.actual)


def _rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[Any, ...]]:
    return list(con.execute(sql).fetchall())


def _one(con: duckdb.DuckDBPyConnection, sql: str) -> Any:
    [(value,)] = _rows(con, sql)
    return value


def verify_batch(expected: dict[str, Any]) -> list[Check]:
    """[쓰임] Silver · Gold 확인 — 정답지 칸마다 하나."""
    con = connect()
    try:

        def t(layer: str, name: str) -> str:
            return delta_source(layer, name)

        cal = t("silver", "kr_trading_calendar")
        minutes = t("silver", "kr_minute_bars")
        quarantine = t("silver", "kr_minute_quarantine")
        gaps_table = t("silver", "kr_minute_gaps")
        audit_table = t("silver", "kr_minute_audit_daily")
        gold = t("gold", "kr_daily_from_minutes")
        events = t("gold", "kr_adjustment_events")
        gaps = [
            {
                "symbol": s,
                "trade_date": d.isoformat(),
                "kind": k,
                "start_time": st,
                "end_time": et,
                "minutes": int(m),
                "market_wide": bool(w),
            }
            for s, d, k, st, et, m, w in _rows(
                con,
                f"SELECT symbol, trade_date, kind, start_time, end_time, minutes, market_wide"
                f" FROM {gaps_table} ORDER BY trade_date, symbol, start_time",
            )
        ]
        audit = {
            f"{s} {d.isoformat()}": {"status": st, "closing_bar_time": c}
            for s, d, st, c in _rows(
                con, f"SELECT symbol, trade_date, status, closing_bar_time FROM {audit_table}"
            )
        }
        gold_rows = {
            f"{s} {d.isoformat()}": {"result": r, "volume_gap": int(v)}
            for s, d, r, v in _rows(
                con, f"SELECT symbol, trade_date, result, volume_gap FROM {gold}"
            )
        }
        adjustment = [
            {"symbol": s, "trade_date": d.isoformat(), "step": round(float(step), 6)}
            for s, d, step in _rows(con, f"SELECT symbol, trade_date, step FROM {events}")
        ]
        return [
            Check(
                "달력 (날 · 연 날)",
                expected["calendar"],
                {
                    "days": int(_one(con, f"SELECT count(*) FROM {cal}")),
                    "open_days": int(_one(con, f"SELECT count(*) FROM {cal} WHERE is_open")),
                },
            ),
            Check(
                "일봉 줄 (원주가 · 수정주가)",
                expected["daily_rows"],
                int(_one(con, f"SELECT count(*) FROM {t('silver', 'kr_daily_bars')}")),
            ),
            Check(
                "깨끗한 분봉",
                expected["minute_rows"],
                int(_one(con, f"SELECT count(*) FROM {minutes}")),
            ),
            Check(
                "격리 (이유별 줄)",
                expected["quarantine"],
                dict(
                    _rows(con, f"SELECT reason, count(*) FROM {quarantine} GROUP BY 1 ORDER BY 1")
                ),
            ),
            Check(
                "같은 값 중복 (남긴 줄의 사본 수)",
                expected["duplicate_copies"],
                int(_one(con, f"SELECT sum(duplicate_copies) FROM {minutes}")),
            ),
            Check(
                "장 후 봉",
                expected["after_hours_bars"],
                int(_one(con, f"SELECT count(*) FROM {minutes} WHERE session = 'after_hours'")),
            ),
            Check("빈 구간 (종류 · 시각 · 시장 전체)", expected["gaps"], gaps),
            Check("날 감사 (판정 · 마감 봉 시각)", expected["audit"], audit),
            Check("Gold 하루 봉 (대조 판정 · 거래량 차이)", expected["gold"], gold_rows),
            Check("수정주가 사건 (분할)", expected["adjustment_events"], adjustment),
        ]
    finally:
        con.close()


def verify_stream(expected: dict[str, Any]) -> list[Check]:
    """[쓰임] 대사 확인 — 그 날 종목마다 결과별 분 수."""
    con = connect()
    try:
        rows = _rows(
            con,
            "SELECT symbol, status, count(*) FROM "
            + delta_source("gold", "kr_reconcile_minutes")
            + f" WHERE trade_date = DATE '{expected['day']}' GROUP BY 1, 2 ORDER BY 1, 2",
        )
    finally:
        con.close()
    actual: dict[str, dict[str, int]] = {}
    for symbol, status, count in rows:
        actual.setdefault(symbol, {})[status] = int(count)
    return [Check("대사 (종목마다 결과별 분 수)", expected["statuses"], actual)]
