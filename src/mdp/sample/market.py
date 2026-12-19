"""합성 국내 주식 시장 — 3 종목 · 2026-01 첫 주, 진짜 시세가 아니라 늘 같은 씨앗으로 만든 값.

언제 쓰나: 샘플 만들기(:mod:`mdp.sample.generate`)와 가짜 원천(:mod:`mdp.sample.source`) ·
           체결 재생(:mod:`mdp.stream.kis_replay`)이 부른다.
읽고 쓰는 것: 없음 (순수 계산).

시장:
- 종목 ``DEMO01`` (5 만 원대, 호가 100) · ``DEMO02`` (1 만 원대, 호가 10) · ``DEMO03`` (2 만 원대 →
  2026-01-08 에 2:1 분할, 호가 10).
- 2026-01-05 (월) ~ 09 (금). 7 일(수)은 **휴장**(합성 시장의 임시 휴일) — 분봉 조회는 그 전 거래일을
  돌려준다(진짜 원천에서 본 동작).
- 보통 날: 정규장 09:00 ~ 15:19 매분 · 마감 동시호가 10 분(봉 없음) · 15:30 마감 봉 · 16:01 ~ 16:10
  장 후 봉.
- 8 일(목)은 **늦게 연 날** — 한 시간씩 밀려 10:00 ~ 16:19 · 16:30 마감 봉 · 17:01 ~ 17:10.
- 9 일(금) 10:30 ~ 10:59 **시장 전체 정지** — 모든 종목에 봉이 없다.
- ``DEMO02`` 5 일 13:10 ~ 13:14 체결 없음(한 종목만).

일봉(원천의 '정답'): 분봉(결함 넣기 전)으로 만든다 — 시가 = 첫 정규 봉 시가, 종가 = 마감 봉 종가,
거래량 = 모든 봉 합. 수정주가는 ``DEMO03`` 분할 전 날만 원주가 ÷ 2.

결함(분봉 원천에만, :data:`DEFECTS`): 원천이 보낸 분봉에 넣는다. 결함 자리의 진짜 봉은 앞 봉 종가로
평평하게 만들어, 그 봉을 잃어도 하루 시고저종이 바뀌지 않게 한다(잃은 것은 거래량에만 보인다).
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

__all__ = [
    "CLOSED_DAYS",
    "DEFECTS",
    "MONTH",
    "SYMBOLS",
    "TRADING_DAYS",
    "Bar",
    "Defect",
    "Market",
    "build_market",
]

SEED: Final = 20260105
MONTH: Final = date(2026, 1, 1)
SYMBOLS: Final = ("DEMO01", "DEMO02", "DEMO03")
TICK: Final = {"DEMO01": 100, "DEMO02": 10, "DEMO03": 10}
START_PRICE: Final = {"DEMO01": 50_000, "DEMO02": 12_000, "DEMO03": 10_000}
"""``DEMO03`` 은 분할 뒤(수정주가) 값 — 분할 전 원주가는 이 2 배."""
SPLIT_DAY: Final = date(2026, 1, 8)
SPLIT_RATIO: Final = 2
CLOSED_DAYS: Final = frozenset({date(2026, 1, 1), date(2026, 1, 7)})
"""그 달 평일 중 쉬는 날 — 1 일(신정) · 7 일(합성 시장의 임시 휴일)."""
MINUTE_DAYS: Final = (date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 8), date(2026, 1, 9))
TRADING_DAYS: Final = MINUTE_DAYS
"""분봉 · 일봉을 만드는 거래일 (7 일은 휴장)."""
LATE_OPEN_DAY: Final = date(2026, 1, 8)
HALT: Final = (date(2026, 1, 9), 10 * 60 + 30, 10 * 60 + 59)
NO_TRADES: Final = ("DEMO02", date(2026, 1, 5), 13 * 60 + 10, 13 * 60 + 14)


@dataclass(frozen=True, slots=True)
class Bar:
    """[쓰임] 분봉 하나 (원주가, 원)."""

    symbol: str
    day: date
    minute: int
    """하루 안 분 (09:00 = 540)."""
    open: int
    high: int
    low: int
    close: int
    volume: int

    @property
    def bar_time(self) -> str:
        """[쓰임] 원천의 봉 시각 ``HHMMSS``."""
        return f"{self.minute // 60:02d}{self.minute % 60:02d}00"


@dataclass(frozen=True, slots=True)
class Defect:
    """[쓰임] 원천 분봉에 넣는 결함 하나 — 어디에 · 무엇을 · Silver 가 어떻게 해야 하나."""

    kind: str
    symbol: str
    day: date
    minute: int
    expect: str


DEFECTS: Final = (
    Defect("same_duplicate", "DEMO01", date(2026, 1, 6), 10 * 60, "하나만 남김"),
    Defect(
        "different_duplicate",
        "DEMO02",
        date(2026, 1, 6),
        11 * 60,
        "두 줄 다 격리 duplicate_with_different_values · 그 분은 빈 구간",
    ),
    Defect("zero_price", "DEMO03", date(2026, 1, 8), 13 * 60, "격리 non_positive_price"),
    Defect("ohlc_broken", "DEMO01", date(2026, 1, 8), 14 * 60, "격리 ohlc_inconsistent"),
    Defect(
        "closing_bar_dropped",
        "DEMO03",
        date(2026, 1, 6),
        15 * 60 + 30,
        "마감 봉 없음 → 감사 no_closing_bar · Gold no_closing_bar",
    ),
)


def _shift(day: date) -> int:
    """[쓰임] 그 날의 장 시각 밀림(분) — 늦게 연 날 60."""
    return 60 if day == LATE_OPEN_DAY else 0


def regular_minutes(day: date) -> list[int]:
    """[쓰임] 그 날 정규장 봉이 있을 수 있는 분 (정지 · 체결 없음은 빼기 전)."""
    shift = _shift(day)
    return list(range(9 * 60 + shift, 15 * 60 + 20 + shift))


def closing_minute(day: date) -> int:
    """[쓰임] 마감 봉 분 — 보통 15:30, 늦게 연 날 16:30."""
    return 15 * 60 + 30 + _shift(day)


def _absent(symbol: str, day: date, minute: int) -> bool:
    """[쓰임] 진짜로 체결이 없던 분 — 시장 전체 정지 · 한 종목 체결 없음."""
    halt_day, halt_from, halt_to = HALT
    if day == halt_day and halt_from <= minute <= halt_to:
        return True
    who, quiet_day, quiet_from, quiet_to = NO_TRADES
    return symbol == who and day == quiet_day and quiet_from <= minute <= quiet_to


def _flat_minutes() -> set[tuple[str, date, int]]:
    """[쓰임] 앞 봉 종가로 평평하게 만들 자리 — 마감 봉을 뺀 결함 자리."""
    return {(d.symbol, d.day, d.minute) for d in DEFECTS if d.kind != "closing_bar_dropped"}


@dataclass(frozen=True, slots=True)
class Market:
    """[쓰임] 만든 시장 — 진짜 분봉 · 원천이 보낸 분봉 · 일봉 · 달력."""

    true_bars: dict[tuple[str, date], list[Bar]]
    """(종목, 날) → 결함 넣기 전 분봉 (시각 순)."""
    sent_bars: dict[tuple[str, date], list[Bar]]
    """(종목, 날) → 원천이 보내는 분봉 (결함 넣음, 시각 순)."""
    daily: dict[tuple[str, date, str], tuple[Decimal, Decimal, Decimal, Decimal, int]]
    """(종목, 날, raw · adjusted) → (시가, 고가, 저가, 종가, 거래량)."""

    def is_open(self, day: date) -> bool:
        """[쓰임] 그 날 장이 열렸나 (합성 달력)."""
        return day.weekday() < 5 and day not in CLOSED_DAYS

    def calendar(self) -> Iterator[date]:
        """[쓰임] 그 달 모든 날."""
        day = MONTH
        while day.month == MONTH.month:
            yield day
            day += timedelta(days=1)


def _day_bars(
    rng: random.Random, symbol: str, day: date, price: int, scale: int
) -> tuple[list[Bar], int]:
    """[쓰임] 한 종목 · 하루 진짜 분봉과 다음 날 시작 가격. ``scale`` 은 원주가 배수(분할 전 2)."""
    tick = TICK[symbol]
    flat = _flat_minutes()
    bars: list[Bar] = []
    for minute in regular_minutes(day):
        if _absent(symbol, day, minute):
            continue
        open_ = price
        if (symbol, day, minute) in flat:
            bars.append(Bar(symbol, day, minute, *(open_ * scale,) * 4, rng.randint(100, 3000)))
            continue
        close = max(tick, open_ + rng.choice((-1, 0, 1)) * tick)
        high = max(open_, close) + rng.randint(0, 2) * tick
        low = max(tick, min(open_, close) - rng.randint(0, 2) * tick)
        volume = rng.randint(100, 3000)
        o, h, lo, c = (p * scale for p in (open_, high, low, close))
        bars.append(Bar(symbol, day, minute, o, h, lo, c, volume))
        price = close
    # 마감 봉: 마지막 정규 봉 종가 ± 1 호가, 하루 범위 안 — 마감 봉이 빠지면 종가만 달라지게.
    day_high = max(b.high for b in bars) // scale
    day_low = min(b.low for b in bars) // scale
    closing = price + tick if price + tick <= day_high else price - tick
    if not day_low <= closing <= day_high or closing == price:
        raise ValueError(f"마감 가격을 범위 안에 못 놓는다: {symbol} {day}")
    bars.append(
        Bar(symbol, day, closing_minute(day), *(closing * scale,) * 4, rng.randint(20_000, 50_000))
    )
    after_start = closing_minute(day) + 31
    for minute in range(after_start, after_start + 10):
        bars.append(Bar(symbol, day, minute, *(closing * scale,) * 4, rng.randint(1, 50)))
    return bars, closing


def _sent(bars: list[Bar], symbol: str, day: date) -> list[Bar]:
    """[쓰임] 원천이 보내는 분봉 — 그 종목 · 날의 결함을 넣는다."""
    out: list[Bar] = []
    defects = {(d.minute, d.kind) for d in DEFECTS if d.symbol == symbol and d.day == day}
    kinds = dict(defects)
    for bar in bars:
        kind = kinds.get(bar.minute)
        if kind == "same_duplicate":
            out += [bar, bar]
        elif kind == "different_duplicate":
            out += [bar, replace(bar, close=bar.close + TICK[symbol], high=bar.high + TICK[symbol])]
        elif kind == "zero_price":
            out.append(replace(bar, open=0, high=0, low=0, close=0))
        elif kind == "ohlc_broken":
            out.append(replace(bar, high=bar.low - TICK[symbol]))
        elif kind == "closing_bar_dropped":
            continue
        else:
            out.append(bar)
    return out


def _daily(bars: list[Bar]) -> tuple[Decimal, Decimal, Decimal, Decimal, int]:
    """[쓰임] 진짜 분봉 → 일봉.
    시가 = 첫 봉, 종가 = 마감 봉, 고저는 정규 · 마감 봉, 거래량은 전부."""
    closing = closing_minute(bars[0].day)
    priced = [b for b in bars if b.minute <= closing]
    close = next(b.close for b in bars if b.minute == closing)
    return (
        Decimal(priced[0].open),
        Decimal(max(b.high for b in priced)),
        Decimal(min(b.low for b in priced)),
        Decimal(close),
        sum(b.volume for b in bars),
    )


def build_market() -> Market:
    """[쓰임] 늘 같은 씨앗으로 시장을 만든다 — 몇 번 불러도 같은 값."""
    rng = random.Random(SEED)
    true_bars: dict[tuple[str, date], list[Bar]] = {}
    sent_bars: dict[tuple[str, date], list[Bar]] = {}
    daily: dict[tuple[str, date, str], tuple[Decimal, Decimal, Decimal, Decimal, int]] = {}
    for symbol in SYMBOLS:
        price = START_PRICE[symbol]
        for day in TRADING_DAYS:
            scale = SPLIT_RATIO if symbol == "DEMO03" and day < SPLIT_DAY else 1
            bars, price = _day_bars(rng, symbol, day, price, scale)
            true_bars[symbol, day] = bars
            sent_bars[symbol, day] = _sent(bars, symbol, day)
            raw = _daily(bars)
            daily[symbol, day, "raw"] = raw
            o, h, low, c, v = raw
            daily[symbol, day, "adjusted"] = (
                o / scale,
                h / scale,
                low / scale,
                c / scale,
                v * scale,
            )
    return Market(true_bars, sent_bars, daily)
