"""상태 화면 시험 — 그리기(순수) · Delta 로그 읽기 · 누적 막대 너비 (Spark 없이)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from mdp.ui.data import PageData, Section, collect, delta_tables
from mdp.ui.render import _segment_widths, render

NOW = datetime(2026, 10, 24, 6, 0, tzinfo=UTC)
PG_KEYS = ("jobs", "runs")


def _page(**sections: Section) -> PageData:
    base = {key: Section(rows=[]) for key in PG_KEYS}  # 국내 영역은 없으면 '아직 없음'
    return PageData(NOW, "C:\\repo\\data\\lake", [], base | sections)


def _reconcile_row(symbol: str, matched: int, missing: int) -> dict[str, object]:
    return {
        "symbol": symbol,
        "trade_date": date(2026, 10, 27),
        "minutes": matched + missing,
        "matched": matched,
        "stream_missing": missing,
        "only_stream": 0,
        "missed_trades": 0,
        "values_differ": 0,
        "stream_first": "090000",
        "stream_last": "152000",
        "reconciled_at": NOW,
    }


def test_render_escapes_values_and_uses_forward_slashes() -> None:
    page = _page(
        jobs=Section(
            rows=[
                {
                    "job": "<script>x</script>",
                    "status": "a&b",
                    "started_at": NOW,
                    "seconds": 1.0,
                    "runs": 1,
                    "code_version": "c" * 40,
                }
            ]
        )
    )
    html = render(page)
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html and "a&amp;b" in html
    assert "C:/repo/data/lake" in html  # 역슬래시가 ₩ 로 보이지 않게


def test_render_shows_section_errors_instead_of_failing() -> None:
    page = _page(jobs=Section(error="PostgreSQL 주소가 없다 (MDP_PG_DSN)"))
    html = render(page)
    assert "PostgreSQL 주소가 없다" in html and "작업별 마지막 실행" in html


def test_domestic_sections_come_first_and_missing_tables_say_so() -> None:
    page = _page(
        kr_daily_check=Section(
            rows=[
                {
                    "symbol": "005930",
                    "result": "match_raw",
                    "days": 233,
                    "first_day": date(2025, 10, 16),
                    "last_day": date(2026, 9, 30),
                },
                {
                    "symbol": "005930",
                    "result": "no_closing_bar",
                    "days": 2,
                    "first_day": None,
                    "last_day": None,
                },
            ]
        ),
        kr_survivorship=Section(
            rows=[
                {
                    "year": 2010,
                    "members_at_start": 685,
                    "delisted_in_year": 20,
                    "survivors": 545,
                    "all_pct": 17.44,
                    "survivors_pct": 23.74,
                    "bias_pp": 6.29,
                },
            ]
        ),
    )
    html = render(page)
    assert html.index("국내 주식 — 분봉으로 만든 하루 봉") < html.index("작업별 마지막 실행")
    assert "match_raw" in html and "233" in html and "6.29" in html
    assert "005930 · 원주가와 같음 233일" in html  # 누적 막대 풍선 글은 날 단위
    assert "바이낸스" not in html
    assert html.count("표가 아직 없다") >= 4  # 감사 · 빈 구간 · 사건 · 실시간 대사는 없음


def test_latest_reconcile_tile_shows_matched_share() -> None:
    page = _page(kr_reconcile=Section(rows=[_reconcile_row("005930", 371, 9)]))
    html = render(page)
    assert "97.6%" in html and "005930 2026-10-27 · 같은 분" in html


def test_status_has_icon_and_word_not_color_only() -> None:
    jobs = [
        {
            "job": "silver.kr_stocks",
            "status": "failed",
            "started_at": NOW,
            "seconds": 1.0,
            "runs": 1,
            "code_version": "a" * 40,
        },
    ]
    html = render(_page(jobs=Section(rows=jobs)))
    assert "✕</span>실패" in html
    assert "aaaaaaa<" in html  # 코드 버전은 앞 7 자


def test_tiny_stack_segments_stay_visible_and_widths_add_up() -> None:
    widths = _segment_widths([1434, 0, 6, 0, 0, 0], 562)
    assert widths[2] == pytest.approx(5.0)  # 0.4 % 도 적어도 5px
    assert widths[1] == 0 and sum(widths) == pytest.approx(562)


def test_delta_tables_reads_latest_commit(tmp_path: Path) -> None:
    log = tmp_path / "gold" / "kr_daily_from_minutes" / "_delta_log"
    log.mkdir(parents=True)
    (log / "00000000000000000000.json").write_text(
        json.dumps({"commitInfo": {"timestamp": 1_700_000_000_000, "operation": "WRITE"}}) + "\n",
        encoding="utf-8",
    )
    (log / "00000000000000000001.json").write_text(
        json.dumps({"add": {}})
        + "\n"
        + json.dumps({"commitInfo": {"timestamp": 1_700_000_100_000, "operation": "MERGE"}})
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "gold" / "not_delta").mkdir()
    (table,) = delta_tables(tmp_path)
    assert (table.layer, table.name, table.version, table.operation) == (
        "gold",
        "kr_daily_from_minutes",
        1,
        "MERGE",
    )
    assert table.committed_at == datetime.fromtimestamp(1_700_000_100, UTC)


def test_collect_on_empty_lake_without_postgres(tmp_path: Path) -> None:
    page = collect(None, tmp_path)
    assert page.tables == [] and page.sections["jobs"].error and page.sections["kr_audit"].error
    assert "레이크에 Delta 표가 없다" in render(page)
