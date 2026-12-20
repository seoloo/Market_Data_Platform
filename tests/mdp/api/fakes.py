"""조회 API 시험용 가짜 읽는 쪽 — 키 · DB · 레이크 없이 경로를 시험한다."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from mdp.api.schemas import DailyBar, DailyPage, MinuteBar, MinutePage, RunItem, SymbolItem
from mdp.api.store import StoreUnavailableError

RUN_ID = UUID("11111111-2222-3333-4444-555555555555")
GOLD_VERSION = 7
SILVER_VERSION = 3


def make_bar(day: date, close: str = "101.50") -> DailyBar:
    return DailyBar(
        trade_date=day,
        m_open=Decimal("100.00"),
        m_high=Decimal("102.00"),
        m_low=Decimal("99.50"),
        m_close=Decimal(close),
        has_closing_bar=True,
        m_volume=1000,
        m_after_hours_volume=10,
        raw_open=Decimal("100.00"),
        raw_high=None,
        raw_low=None,
        raw_close=Decimal(close),
        raw_volume=1010,
        adjusted_open=None,
        adjusted_high=None,
        adjusted_low=None,
        adjusted_close=None,
        adjusted_volume=None,
        result="match_raw",
        volume_gap=10,
    )


def make_minute(minute: int, close: str = "100.10", volume: int = 5) -> MinuteBar:
    return MinuteBar(
        bar_time=f"{minute // 60:02d}{minute % 60:02d}00",
        minute_of_day=minute,
        session="regular",
        open=Decimal("100.00"),
        high=Decimal("100.20"),
        low=Decimal("99.90"),
        close=Decimal(close),
        volume=volume,
        cum_value=Decimal("123456789012"),
    )


def make_run(job: str = "serve.kr_daily", status: str = "succeeded") -> RunItem:
    started = datetime(2026, 12, 19, 0, 40, 35, tzinfo=UTC)
    return RunItem(
        run_id=RUN_ID,
        job=job,
        status=status,
        started_at=started,
        finished_at=datetime(2026, 12, 19, 0, 40, 38, tzinfo=UTC),
        seconds=2.57,
        code_version="abc1234",
        params_sha256="0" * 64,
        error=None,
    )


class FakeDb:
    """[쓰임] 종목 ``005930`` 의 일봉 3 일(2026-10-23 · 26 · 27)과 실행 기록 둘을 가진 가짜 DB."""

    def __init__(self) -> None:
        self.bars = [
            make_bar(date(2026, 10, 23)),
            make_bar(date(2026, 10, 26)),
            make_bar(date(2026, 10, 27), close="0.10"),
        ]
        self.runs_rows = [make_run(), make_run(job="gold.kr_stocks")]
        self.last_limit: int | None = None

    def ping(self) -> str:
        return "연결됨"

    def symbols(self) -> list[SymbolItem]:
        return [
            SymbolItem(
                symbol="005930",
                first_date=self.bars[0].trade_date,
                last_date=self.bars[-1].trade_date,
                days=len(self.bars),
            )
        ]

    def daily(
        self, symbol: str, start: date | None, end: date | None, limit: int
    ) -> DailyPage | None:
        self.last_limit = limit
        if symbol != "005930":
            return None
        bars = [
            b
            for b in self.bars
            if (start is None or b.trade_date >= start) and (end is None or b.trade_date <= end)
        ]
        return DailyPage(bars=bars[:limit], gold_version=GOLD_VERSION, loaded_run_id=RUN_ID)

    def runs(self, job: str | None, limit: int) -> list[RunItem]:
        return [r for r in self.runs_rows if job is None or r.job == job][:limit]


class FakeLake:
    """[쓰임] 종목 ``005930`` 의 2026-10-26 분봉 3 개를 가진 가짜 레이크."""

    def ping(self) -> str:
        return "silver/kr_minute_bars v3"

    def minutes(self, symbol: str, day: date) -> MinutePage | None:
        if (symbol, day) != ("005930", date(2026, 10, 26)):
            return None
        bars = [make_minute(540, volume=5), make_minute(541, volume=7), make_minute(542, volume=11)]
        return MinutePage(bars=bars, silver_version=SILVER_VERSION)


class DownStore:
    """[쓰임] 꺼진 읽는 쪽 — 무엇을 불러도 StoreUnavailableError (DB · 레이크 둘 다에 쓴다)."""

    def __init__(self, reason: str = "꺼져 있다 (시험)") -> None:
        self.reason = reason

    def ping(self) -> str:
        raise StoreUnavailableError(self.reason)

    def symbols(self) -> list[SymbolItem]:
        raise StoreUnavailableError(self.reason)

    def daily(
        self, symbol: str, start: date | None, end: date | None, limit: int
    ) -> DailyPage | None:
        raise StoreUnavailableError(self.reason)

    def runs(self, job: str | None, limit: int) -> list[RunItem]:
        raise StoreUnavailableError(self.reason)

    def minutes(self, symbol: str, day: date) -> MinutePage | None:
        raise StoreUnavailableError(self.reason)
