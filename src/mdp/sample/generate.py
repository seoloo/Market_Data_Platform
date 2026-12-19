"""샘플 만들기 — 합성 시장을 진짜 받기 코드로 Bronze 에 쓰고, 정답지를 함께 적는다.

언제 쓰나: 시연기(:mod:`mdp.sample.demo`)가 맨 앞에서 부른다. 따로::

    python -m mdp.sample.generate

읽고 쓰는 것: ``data/sample/`` 아래에만 — ``bronze/`` (Bronze, 진짜와 같은 모양) ·
              ``manifests/kis.csv`` (받은 목록) · ``expected.json`` (정답지). 다시 만들면 지우고
              처음부터(지우기 전에 그 폴더가 ``data/`` 아래이고 정답지가 있는지 본다).

[이유] 정답지는 **결함을 넣은 쪽이 아는 것**으로 적는다 — Silver 규칙을 여기서 다시 짜지 않는다.
       예: '0 원 봉 하나를 넣었다 → 격리 non_positive_price 1 줄 · 그 분은 빈 구간 1 분'.
"""

from __future__ import annotations

import argparse
import json
import shutil
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from mdp.bronze.common import REPO_ROOT
from mdp.bronze.kis import Kind, UnitResult, plan_units, run_units
from mdp.kis.client import Credentials, KisClient, KisEnv, TokenCache
from mdp.logs import log_json, setup_cli_logging
from mdp.runlog.recorder import NullRecorder, record_run
from mdp.sample.market import (
    DEFECTS,
    HALT,
    LATE_OPEN_DAY,
    MONTH,
    NO_TRADES,
    SPLIT_DAY,
    SPLIT_RATIO,
    SYMBOLS,
    TRADING_DAYS,
    Market,
    build_market,
    closing_minute,
)
from mdp.sample.source import SampleKis

__all__ = ["SAMPLE_ROOT", "expected_answers", "generate", "main", "safe_clean"]

SAMPLE_ROOT: Final = REPO_ROOT / "data" / "sample"
RECEIVED_AT: Final = datetime(2026, 1, 31, 12, 0, tzinfo=UTC)
"""받은 시각을 고정해 몇 번 만들어도 Bronze 가 같은 바이트가 되게 한다."""
LOST_KINDS: Final = ("different_duplicate", "zero_price", "ohlc_broken")
"""Silver 가 격리해서 그 분 봉이 없어지는 결함."""
REASON: Final = {
    "different_duplicate": "duplicate_with_different_values",
    "zero_price": "non_positive_price",
    "ohlc_broken": "ohlc_inconsistent",
}
COPIES: Final = {"different_duplicate": 2, "zero_price": 1, "ohlc_broken": 1}


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def safe_clean(root: Path = SAMPLE_ROOT) -> None:
    """[쓰임] 이전 샘플을 지운다 — 저장소 ``data/`` 아래이고 정답지가 있는 폴더만.
    [이유] 환경 변수 실수 등으로 엉뚱한 폴더(진짜 레이크)를 지우지 않게."""
    resolved = root.resolve()
    data_dir = (REPO_ROOT / "data").resolve()
    if data_dir not in resolved.parents:
        raise RuntimeError(f"샘플 폴더가 저장소 data/ 아래가 아니다: {resolved}")
    if resolved.exists():
        if not (resolved / "expected.json").exists():
            raise RuntimeError(f"정답지 없는 폴더는 지우지 않는다(사람이 확인): {resolved}")
        shutil.rmtree(resolved)


def write_bronze(market: Market, root: Path) -> list[UnitResult]:
    """[쓰임] 진짜 받기 코드(:func:`mdp.bronze.kis.run_units`)로 가짜 원천에서 Bronze 를 받는다."""
    source = SampleKis(market)
    client = KisClient(
        Credentials(KisEnv.DEMO, "SAMPLE-KEY", "SAMPLE-SECRET"),
        httpx.Client(transport=httpx.MockTransport(source.handler)),
        token_cache=TokenCache(root / "token.json"),
        sleep=lambda _: None,
    )
    units = (
        plan_units(Kind.HOLIDAY, [], MONTH, MONTH)
        + plan_units(Kind.DAILY, SYMBOLS, MONTH, MONTH)
        + plan_units(Kind.MINUTE, SYMBOLS, TRADING_DAYS[0], TRADING_DAYS[-1])
    )
    with client, record_run(NullRecorder(), "sample.generate", {}) as run:
        return run_units(
            client,
            root / "bronze",
            units,
            root / "manifests" / "kis.csv",
            run,
            now=lambda: RECEIVED_AT,
        )


def expected_answers(market: Market, results: Sequence[UnitResult]) -> dict[str, Any]:
    """[쓰임] 정답지 — 넣은 결함과 시장 규칙에서 바로 나오는 값만."""
    true_bars = market.true_bars
    lost: dict[tuple[str, str], int] = Counter()  # (종목, 날) → 잃은 봉 거래량
    lost_minutes = 0
    for d in DEFECTS:
        if d.kind in (*LOST_KINDS, "closing_bar_dropped"):
            bar = next(b for b in true_bars[d.symbol, d.day] if b.minute == d.minute)
            lost[d.symbol, d.day.isoformat()] += bar.volume
            lost_minutes += 1
    gaps = [
        {
            "symbol": NO_TRADES[0],
            "trade_date": NO_TRADES[1].isoformat(),
            "kind": "intraday",
            "start_time": _hhmm(NO_TRADES[2]),
            "end_time": _hhmm(NO_TRADES[3]),
            "minutes": NO_TRADES[3] - NO_TRADES[2] + 1,
            "market_wide": False,
        }
    ]
    for d in DEFECTS:
        if d.kind in LOST_KINDS:
            gaps.append(
                {
                    "symbol": d.symbol,
                    "trade_date": d.day.isoformat(),
                    "kind": "intraday",
                    "start_time": _hhmm(d.minute),
                    "end_time": _hhmm(d.minute),
                    "minutes": 1,
                    "market_wide": False,
                }
            )
    for symbol in SYMBOLS:
        gaps.append(
            {
                "symbol": symbol,
                "trade_date": LATE_OPEN_DAY.isoformat(),
                "kind": "opening",
                "start_time": "09:00",
                "end_time": "09:59",
                "minutes": 60,
                "market_wide": True,
            }
        )
        gaps.append(
            {
                "symbol": symbol,
                "trade_date": HALT[0].isoformat(),
                "kind": "intraday",
                "start_time": _hhmm(HALT[1]),
                "end_time": _hhmm(HALT[2]),
                "minutes": HALT[2] - HALT[1] + 1,
                "market_wide": True,
            }
        )
    dropped = {(d.symbol, d.day.isoformat()) for d in DEFECTS if d.kind == "closing_bar_dropped"}
    audit = {
        f"{symbol} {day.isoformat()}": {
            "status": "no_closing_bar" if (symbol, day.isoformat()) in dropped else "ok",
            "closing_bar_time": None
            if (symbol, day.isoformat()) in dropped
            else f"{closing_minute(day) // 60:02d}{closing_minute(day) % 60:02d}00",
        }
        for symbol in SYMBOLS
        for day in TRADING_DAYS
    }
    gold = {
        f"{symbol} {day.isoformat()}": {
            "result": "no_closing_bar" if (symbol, day.isoformat()) in dropped else "match_raw",
            "volume_gap": lost.get((symbol, day.isoformat()), 0),
        }
        for symbol in SYMBOLS
        for day in TRADING_DAYS
    }
    quarantine: Counter[str] = Counter()
    for d in DEFECTS:
        if d.kind in LOST_KINDS:
            quarantine[REASON[d.kind]] += COPIES[d.kind]
    bronze: Counter[str] = Counter(f"{r.unit.kind.value}:{r.status.value}" for r in results)
    open_days = [day for day in market.calendar() if market.is_open(day)]
    return {
        "bronze_units": dict(sorted(bronze.items())),
        "calendar": {"days": len(list(market.calendar())), "open_days": len(open_days)},
        "daily_rows": len(market.daily),
        "minute_rows": sum(len(bars) for bars in true_bars.values()) - lost_minutes,
        "quarantine": dict(sorted(quarantine.items())),
        "duplicate_copies": sum(1 for d in DEFECTS if d.kind == "same_duplicate"),
        "after_hours_bars": sum(
            1 for bars in true_bars.values() for b in bars if b.minute > closing_minute(b.day)
        ),
        "gaps": sorted(gaps, key=lambda g: (g["trade_date"], g["symbol"], g["start_time"])),
        "audit": audit,
        "gold": gold,
        "adjustment_events": [
            {"symbol": "DEMO03", "trade_date": SPLIT_DAY.isoformat(), "step": float(SPLIT_RATIO)}
        ],
        "defects": [
            {
                "kind": d.kind,
                "symbol": d.symbol,
                "day": d.day.isoformat(),
                "at": _hhmm(d.minute),
                "expect": d.expect,
            }
            for d in DEFECTS
        ],
    }


def generate(root: Path = SAMPLE_ROOT) -> dict[str, Any]:
    """[쓰임] 지우고 → Bronze 받기 → 정답지 쓰기. 정답지를 돌려준다."""
    safe_clean(root)
    root.mkdir(parents=True)
    (root / "expected.json").write_text("{}", encoding="utf-8")  # 중간에 죽어도 다음에 지울 수 있게
    market = build_market()
    results = write_bronze(market, root)
    expected = expected_answers(market, results)
    (root / "expected.json").write_text(
        json.dumps(expected, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    log_json(
        event="generated",
        root=str(root),
        bronze_units=expected["bronze_units"],
        minute_rows=expected["minute_rows"],
        defects=len(DEFECTS),
    )
    return expected


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 샘플을 새로 만든다."""
    setup_cli_logging()
    argparse.ArgumentParser(prog="python -m mdp.sample.generate").parse_args(argv)
    generate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
