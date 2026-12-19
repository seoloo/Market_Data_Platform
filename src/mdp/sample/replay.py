"""체결 재생 — 합성 시장의 하루를 한국투자증권 실시간 체결 글자로 만들어 Kafka 샘플 토픽에 보낸다.

언제 쓰나: 시연기(:mod:`mdp.sample.demo`)의 ``--with-stream`` 이 Spark 이미지 안(Kafka 와 같은
           네트워크)에서 부른다::

    docker compose run --rm spark python -m mdp.sample.replay

읽고 쓰는 것: Kafka 토픽 :data:`SAMPLE_TOPIC` (지우고 새로 만든 뒤 쓰기,
              진짜 원문 토픽은 건드리지 않음).

만드는 체결: :data:`REPLAY_DAY` 의 정규장 · 마감 봉마다 — 봉 하나를 체결 넷(:05 시가 · :20 고가 ·
:35 저가 · :50 종가, 거래량은 넷으로 나눔), 마감 봉은 15:30:00 한 건. 칸 모양은 진짜 웹소켓
(``0|H0STCNT0|001|<47 칸>``, :data:`mdp.kis.realtime.TRADE_COLUMNS`),
메시지 시각 = 체결 시각 + 0.15 초.

넣는 결함 (정답은 :func:`expected_statuses`):
- **끊김** — 11:01:00 ~ 11:05:59 모든 종목 체결을 보내지 않는다(PC 잠듦)
  → 그 5 분은 ``stream_missing``.
- **반쪽 분** — ``DEMO01`` 13:30 의 앞 30 초 체결을 보내지 않는다
  → 값이 다르고 앞 분과 누적 거래량이 이어지지 않아 ``missed_trades``.
- **중복** — 50 번째 메시지마다 한 번 더 보낸다 → 스트림이 누적 거래량으로 걸러 결과에 없다.

[이유] 장이 열리지 않는 날에도 스트림 → 대사를 끝까지 돌려 원인 이름이 맞게 붙는지 정답과 맞춘다.
       보내기는 실시간 받기(:mod:`mdp.stream.kis_produce`)와 같은
       :class:`mdp.stream.kafka.KafkaSender`.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final
from zoneinfo import ZoneInfo

from mdp.kis.realtime import FIELD, TRADE_COLUMNS, TRADE_TR
from mdp.logs import log_json, setup_cli_logging
from mdp.sample.market import SYMBOLS, Bar, Market, build_market, closing_minute

__all__ = ["REPLAY_DAY", "SAMPLE_TOPIC", "Trade", "expected_statuses", "main", "messages", "trades"]

SAMPLE_TOPIC: Final = "sample.kis.domestic.ccnl"
REPLAY_DAY: Final = date(2026, 1, 5)
SEOUL: Final = ZoneInfo("Asia/Seoul")
DROP: Final = (11 * 60 + 1, 11 * 60 + 5)
"""끊긴 분 (첫 분, 끝 분) — 모든 종목."""
PARTIAL: Final = ("DEMO01", 13 * 60 + 30, 30)
"""(종목, 분, 초) — 그 분의 이 초 전 체결을 보내지 않는다."""
DUPLICATE_EVERY: Final = 50
LATENCY_MS: Final = 150


@dataclass(frozen=True, slots=True)
class Trade:
    """[쓰임] 체결 한 건."""

    symbol: str
    minute: int
    second: int
    price: int
    volume: int
    cumulative_volume: int
    cumulative_value: int

    @property
    def time_text(self) -> str:
        """[쓰임] 체결 시각 ``HHMMSS``."""
        return f"{self.minute // 60:02d}{self.minute % 60:02d}{self.second:02d}"


def _priced(market: Market, symbol: str, day: date) -> list[Bar]:
    """[쓰임] 실시간 체결이 오는 봉 — 정규장 · 마감 봉(장 후는 다른 TR 이라 오지 않음)."""
    return [b for b in market.true_bars[symbol, day] if b.minute <= closing_minute(day)]


def trades(market: Market, symbol: str, day: date) -> list[Trade]:
    """[쓰임] 한 종목 · 하루 체결 전부 (결함 넣기 전)."""
    out: list[Trade] = []
    cum_volume = cum_value = 0
    for bar in _priced(market, symbol, day):
        if bar.minute == closing_minute(day):
            parts = [(0, bar.close, bar.volume)]
        else:
            share = bar.volume // 4
            parts = [
                (5, bar.open, share),
                (20, bar.high, share),
                (35, bar.low, share),
                (50, bar.close, bar.volume - 3 * share),
            ]
        for second, price, volume in parts:
            cum_volume += volume
            cum_value += price * volume
            out.append(Trade(symbol, bar.minute, second, price, volume, cum_volume, cum_value))
    return out


def _dropped(trade: Trade) -> bool:
    """[쓰임] 보내지 않는 체결 (끊김 · 반쪽 분)."""
    if DROP[0] <= trade.minute <= DROP[1]:
        return True
    who, minute, before = PARTIAL
    return trade.symbol == who and trade.minute == minute and trade.second < before


def _frame(trade: Trade, day: date) -> str:
    """[쓰임] 체결 한 건 → 웹소켓 글자 (47 칸, 모르는 칸은 0)."""
    values = ["0"] * len(TRADE_COLUMNS)
    for name, value in (
        ("MKSC_SHRN_ISCD", trade.symbol),
        ("STCK_CNTG_HOUR", trade.time_text),
        ("STCK_PRPR", str(trade.price)),
        ("CNTG_VOL", str(trade.volume)),
        ("ACML_VOL", str(trade.cumulative_volume)),
        ("ACML_TR_PBMN", str(trade.cumulative_value)),
        ("BSOP_DATE", f"{day:%Y%m%d}"),
        ("CCLD_DVSN", "1"),
        ("NEW_MKOP_CLS_CODE", "20"),
        ("HOUR_CLS_CODE", "0"),
    ):
        values[FIELD[name]] = value
    return f"0|{TRADE_TR}|001|" + "^".join(values)


def _received_ms(trade: Trade, day: date) -> int:
    local = datetime(day.year, day.month, day.day, trade.minute // 60, trade.minute % 60,
                     trade.second, tzinfo=SEOUL)  # fmt: skip
    return int(local.astimezone(UTC).timestamp() * 1000) + LATENCY_MS


def messages(market: Market, day: date = REPLAY_DAY) -> Iterator[tuple[str, str, int]]:
    """[쓰임] 보낼 메시지 (종목, 글자, 받은 시각 ms) — 시각 순, 결함 넣음."""
    every = sorted(
        (t for symbol in SYMBOLS for t in trades(market, symbol, day) if not _dropped(t)),
        key=lambda t: (t.minute, t.second, t.symbol),
    )
    for index, trade in enumerate(every, start=1):
        item = (trade.symbol, _frame(trade, day), _received_ms(trade, day))
        yield item
        if index % DUPLICATE_EVERY == 0:
            yield item


def expected_statuses(market: Market, day: date = REPLAY_DAY) -> dict[str, dict[str, int]]:
    """[쓰임] 대사 정답 — 종목마다 결과별 분 수."""
    out: dict[str, dict[str, int]] = {}
    for symbol in SYMBOLS:
        minutes = [b.minute for b in _priced(market, symbol, day)]
        missing = sum(1 for m in minutes if DROP[0] <= m <= DROP[1])
        missed = 1 if symbol == PARTIAL[0] and PARTIAL[1] in minutes else 0
        counts = {"matched": len(minutes) - missing - missed, "stream_missing": missing}
        if missed:
            counts["missed_trades"] = missed
        out[symbol] = dict(sorted(counts.items()))
    return out


def replay(bootstrap: str, topic: str = SAMPLE_TOPIC) -> dict[str, int]:
    """[쓰임] 샘플 토픽을 새로 만들고 하루치를 보낸다."""
    from mdp.stream.kafka import KafkaSender, ensure_topic

    # 메시지 시각이 지난 날(2026-01-05)이라 보관 기간을 두면 Kafka 가 곧 지운다 — 무기한.
    ensure_topic(bootstrap, topic, fresh=True, retention_ms=-1)
    sender = KafkaSender(bootstrap, topic, source="sample_replay")
    sent = 0
    for symbol, text, received_ms in messages(build_market()):
        sender.send(symbol, text.encode(), received_ms, "trades")
        sent += 1
    sender.close()
    log_json(event="replayed", topic=topic, day=REPLAY_DAY.isoformat(), messages=sent)
    return {"messages": sent}


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 (Spark 이미지 안)."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.sample.replay")
    parser.add_argument("--bootstrap", default=os.environ.get("MDP_KAFKA_BOOTSTRAP", "kafka:9092"))
    parser.add_argument("--topic", default=SAMPLE_TOPIC)
    args = parser.parse_args(argv)
    replay(args.bootstrap, args.topic)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
