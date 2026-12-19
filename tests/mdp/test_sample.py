"""키 없는 샘플 시험 — 합성 시장 · 가짜 원천 · Bronze 만들기 · 재생 메시지 (Spark · Kafka 없이).

Silver · Gold · 스트림까지 정답지와 맞추는 것은 ``python -m mdp.sample.demo --with-stream`` 이 한다.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import pytest

from mdp.kis.realtime import trade_records
from mdp.sample.generate import expected_answers, safe_clean, write_bronze
from mdp.sample.market import DEFECTS, build_market, closing_minute
from mdp.sample.replay import DROP, DUPLICATE_EVERY, PARTIAL, expected_statuses, messages


def test_market_is_the_same_every_time() -> None:
    assert build_market() == build_market()


def test_defect_bars_are_flat_so_losing_them_keeps_day_prices() -> None:
    market = build_market()
    for d in DEFECTS:
        if d.kind == "closing_bar_dropped":
            continue
        bars = market.true_bars[d.symbol, d.day]
        index = next(i for i, b in enumerate(bars) if b.minute == d.minute)
        bar, before = bars[index], bars[index - 1]
        assert bar.open == bar.high == bar.low == bar.close == before.close


def test_closing_bar_differs_from_last_regular_close_inside_day_range() -> None:
    market = build_market()
    for (_, day), bars in market.true_bars.items():
        closing = next(b for b in bars if b.minute == closing_minute(day))
        regular = [b for b in bars if b.minute < closing.minute]
        assert closing.close != regular[-1].close
        assert min(b.low for b in regular) <= closing.close <= max(b.high for b in regular)


def _bronze_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted((root / "bronze").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def test_real_bronze_code_writes_the_sample_and_skips_the_closed_day(tmp_path: Path) -> None:
    market = build_market()
    first = write_bronze(market, tmp_path / "a")
    statuses = Counter(f"{r.unit.kind.value}:{r.status.value}" for r in first)
    assert statuses == {
        "holiday:downloaded": 1,
        "daily:downloaded": 6,
        "minute:downloaded": 12,
        "minute:not_open": 3,  # 2026-01-07 — 원천이 그 전 거래일을 돌려줌
    }
    write_bronze(market, tmp_path / "b")
    assert _bronze_digest(tmp_path / "a") == _bronze_digest(tmp_path / "b")  # 같은 바이트
    expected = expected_answers(market, first)
    assert expected["quarantine"] == {
        "duplicate_with_different_values": 2,
        "non_positive_price": 1,
        "ohlc_inconsistent": 1,
    }
    assert sum(g["market_wide"] for g in expected["gaps"]) == 6


def test_safe_clean_refuses_folders_it_did_not_make(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="data/"):
        safe_clean(tmp_path / "elsewhere")


def test_replay_messages_are_valid_frames_with_defects() -> None:
    market = build_market()
    sent = list(messages(market))
    records = [trade_records(text)[0] for _, text, _ in sent]
    minutes = {int(r["STCK_CNTG_HOUR"][:2]) * 60 + int(r["STCK_CNTG_HOUR"][2:4]) for r in records}
    assert not any(DROP[0] <= m <= DROP[1] for m in minutes)  # 끊긴 5 분은 없다
    who, minute, before = PARTIAL
    partial = [
        r
        for r in records
        if r["MKSC_SHRN_ISCD"] == who
        and r["STCK_CNTG_HOUR"][:4] == f"{minute // 60:02d}{minute % 60:02d}"
    ]
    assert partial and all(int(r["STCK_CNTG_HOUR"][4:]) >= before for r in partial)
    unique = {text for _, text, _ in sent}
    assert len(sent) - len(unique) == len(unique) // DUPLICATE_EVERY  # 50 번째마다 한 번 더
    assert [t for _, _, t in sent] == sorted(t for _, _, t in sent)  # 받은 시각 순


def test_expected_statuses_count_every_priced_minute() -> None:
    expected = expected_statuses(build_market())
    assert expected["DEMO01"] == {"matched": 375, "missed_trades": 1, "stream_missing": 5}
    assert expected["DEMO02"]["stream_missing"] == 5
