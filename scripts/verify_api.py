"""조회 API 를 실제 데이터로 재 본다 — ADR 0013 '근거' 의 체크리스트 (정확성 둘 + 응답 시간).

사용 예 (API 를 막 켠 상태에서 — 첫 요청이 따로 잡히도록)::

    python -m mdp.api &                                   # 127.0.0.1:58000
    MDP_PG_DSN=<관리자 주소> MDP_LAKE_ROOT=<레이크> python -m scripts.verify_api

하는 일 (API 는 읽기만 하고, 이 스크립트도 아무것도 쓰지 않는다):

1. ``/v1/daily/{종목}`` 전 기간 응답을 ``gold_kr_daily`` 와 같은 글자 모양으로 이어 붙인 SHA-256 을
   PostgreSQL 이 직접 계산한 값(``mdp.serve.kr_daily.row_text_sql``)과 맞댄다.
2. ``/v1/minutes/{종목}/{날}`` 전 날의 봉 수 · 거래량 합 · 종가 합을 DuckDB 로 Delta 를
   직접 센 값과 맞댄다.
3. 응답 시간 — 켠 뒤 첫 요청, 같은 요청 반복의 중앙값 · 최댓값, 전 날을 훑을 때의 분포.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from decimal import Decimal
from typing import Any

import httpx

from mdp.query.duck import connect, delta_source
from mdp.serve.kr_daily import COLUMNS, ORDER, row_text_sql

REPEATS = 30


def _text(value: object) -> str:
    """[쓰임] 한 칸 → 글자 (두 엔진이 바꾸는 모양과 같게: true · 2026-10-26 · 101.00 · ∅)."""
    if value is None:
        return "∅"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _timed(client: httpx.Client, path: str) -> tuple[float, httpx.Response]:
    start = time.perf_counter()
    response = client.get(path)
    return (time.perf_counter() - start) * 1000, response


def _summary(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return {
        "n": float(len(ordered)),
        "median_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(p95, 2),
        "max_ms": round(ordered[-1], 2),
        "min_ms": round(ordered[0], 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.verify_api")
    parser.add_argument("--base-url", default="http://127.0.0.1:58000")
    args = parser.parse_args()
    dsn = os.environ.get("MDP_PG_DSN")
    if not dsn:
        parser.error("PostgreSQL 주소가 없다 (MDP_PG_DSN) — 직접 계산해 맞댈 곳")
    import psycopg

    out: dict[str, Any] = {}
    ok = True
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        # --- 응답 시간: 켠 뒤 첫 요청 (분봉 · 일봉 각각, 다른 요청이 먼저 끼지 않게 맨 앞에)
        first_daily_ms, response = _timed(client, "/v1/daily/005930")
        assert response.status_code == 200, response.text
        first_minutes_ms, response = _timed(client, "/v1/minutes/005930/2026-10-26")
        assert response.status_code == 200, response.text
        out["first_request_ms"] = {
            "daily": round(first_daily_ms, 2),
            "minutes": round(first_minutes_ms, 2),
        }

        # --- 1. 일봉 체크섬
        symbols = client.get("/v1/symbols").json()["symbols"]
        lines: list[str] = []
        daily_ms: list[float] = []
        for item in symbols:
            elapsed, response = _timed(client, f"/v1/daily/{item['symbol']}")
            daily_ms.append(elapsed)
            body = response.json()
            for bar in body["bars"]:
                row = {"symbol": item["symbol"], **bar}
                lines.append("|".join(_text(row[c]) for c in COLUMNS))
            lineage = (body["gold_version"], body["loaded_run_id"])
        api_sha = hashlib.sha256("~".join(lines).encode("utf-8")).hexdigest()
        with psycopg.connect(dsn) as pg:
            pg_count, pg_sha, pg_version, pg_run = pg.execute(
                "SELECT count(*), encode(sha256(convert_to(coalesce(string_agg("
                f"{row_text_sql('text')}, '~' ORDER BY {ORDER}), ''), 'UTF8')), 'hex'),"
                " min(gold_version), min(loaded_run_id::text) FROM gold_kr_daily"
            ).fetchone() or (0, "", None, None)
        out["daily_checksum"] = {
            "rows_api": len(lines),
            "rows_postgres": pg_count,
            "sha256_api": api_sha,
            "sha256_postgres": pg_sha,
            "equal": api_sha == pg_sha and len(lines) == pg_count,
            "lineage_equal": lineage == (pg_version, pg_run),
        }
        ok &= bool(out["daily_checksum"]["equal"] and out["daily_checksum"]["lineage_equal"])

        # --- 2. 분봉: 전 (종목, 날) 을 DuckDB 로 직접 센 값과 맞댄다
        con = connect()
        try:
            direct = {
                (str(s), str(d)): (int(n), int(v), str(c))
                for s, d, n, v, c in con.execute(
                    "SELECT symbol, trade_date, count(*), sum(volume), sum(close)"
                    f" FROM {delta_source('silver', 'kr_minute_bars')} GROUP BY ALL"
                ).fetchall()
            }
        finally:
            con.close()
        pairs = [
            (str(s), str(d))
            for s, d in psycopg.connect(dsn)
            .execute("SELECT symbol, trade_date FROM gold_kr_daily ORDER BY 1, 2")
            .fetchall()
        ]
        sweep_ms: list[float] = []
        mismatches: list[str] = []
        api_bars = 0
        for symbol, day in pairs:
            elapsed, response = _timed(client, f"/v1/minutes/{symbol}/{day}")
            sweep_ms.append(elapsed)
            if response.status_code != 200:
                mismatches.append(f"{symbol} {day}: HTTP {response.status_code}")
                continue
            body = response.json()
            close_sum = sum((Decimal(b["close"]) for b in body["bars"]), Decimal(0))
            api_bars += body["count"]
            got = (body["count"], body["volume_total"], str(close_sum))
            if got != direct.get((symbol, day)):
                mismatches.append(f"{symbol} {day}: api={got} direct={direct.get((symbol, day))}")
        out["minutes_check"] = {
            "days_checked": len(pairs),
            "bars_total_api": api_bars,
            "bars_total_direct": sum(
                n for (s, d), (n, _, _) in direct.items() if (s, d) in set(pairs)
            ),
            "mismatches": mismatches[:5],
            "equal": not mismatches,
        }
        ok &= not mismatches

        # --- 3. 응답 시간 — 같은 요청을 여러 번 (첫 요청은 위에서 따로)
        repeat_daily = [_timed(client, "/v1/daily/005930")[0] for _ in range(REPEATS)]
        repeat_minutes = [
            _timed(client, "/v1/minutes/005930/2026-10-26")[0] for _ in range(REPEATS)
        ]
        out["latency_repeat_same_request"] = {
            "daily_005930_full": _summary(repeat_daily),
            "minutes_005930_20261026": _summary(repeat_minutes),
        }
        out["latency_sweep"] = {
            "daily_per_symbol_full": _summary(daily_ms),
            "minutes_every_day": _summary(sweep_ms),
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
