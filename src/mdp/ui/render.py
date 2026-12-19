"""상태 화면 그리기 — :class:`~mdp.ui.data.PageData` → HTML 한 장.

글자 · 표 · SVG 그래프만, 외부 파일 없음.

언제 쓰나: :mod:`mdp.ui.report` 가 부른다. 순수 함수 — 파일 · 네트워크 · 시계를 만지지 않는다.
읽고 쓰는 것: 없음.

그리는 것 (위에서 아래로):
1. 한눈에 — 마지막 실행 · 표 수 · 행 수 · 대사 일치율
2. 작업별 마지막 실행 (상태는 아이콘 + 글자, 색만으로 말하지 않는다)
3. Delta 표 — 버전 · 행 수 · 마지막 커밋
4. Silver 품질 — 날 대조 · 격리 · 빈 곳
5. Gold = 공식 1분봉 — 날마다 칸마다 같은 분 비율 (막대)
6. 매일 대사 — 날마다 분 구성 (100% 누적 막대 + 범례 + 표)
7. 최근 실행 기록

[이유] 값 · 이름은 모두 이스케이프한다(표 이름 · 오류 문구가 HTML 로 해석되지 않게).
       색은 역할 토큰으로만 쓰고 밝은 · 어두운 화면 값을 따로 둔다. 범주 색은 정해진 순서로만
       붙이고(돌려 쓰지 않음), 상태 색은 상태에만 쓴다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal
from html import escape
from typing import Any, Final

from mdp.ui.data import PageData, Section

__all__ = ["render"]

KR_DAILY_PARTS: Final = (
    ("match_raw", "원주가와 같음"),
    ("match_adjusted", "수정주가와 같음"),
    ("no_closing_bar", "마감 봉 없음"),
    ("price_basis_differs", "가격 기준 다름(ETF)"),
    ("other", "그 밖"),
)
"""국내 주식 분봉 ↔ 일봉 대조 결과 — 이 순서대로 범주 색 1 ~ 5 번 (``no_daily`` 는 셈에서 뺀다)."""

MISSING: Final = Section(error="표가 아직 없다 (그 단계를 돌리지 않음)")

FOLD_AFTER: Final = 12
"""이보다 긴 표는 '표 보기' 로 접는다."""

STATUS: Final = {
    "succeeded": ("good", "✓", "성공"),
    "failed": ("critical", "✕", "실패"),
    "running": ("warning", "●", "도는 중"),
    "normal_day": ("good", "✓", "정상"),
    "suspect_day": ("serious", "⚠", "의심"),
}

CSS: Final = """
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface-1: #fcfcfb; --text-primary: #0b0b0b; --text-secondary: #52514e;
  --text-muted: #898781; --grid: #e1e0d9; --axis: #c3c2b7; --border: rgba(11,11,11,0.10);
  --series-1: #2a78d6; --series-2: #eb6834; --series-3: #1baf7a; --series-4: #eda100;
  --series-5: #e87ba4; --series-6: #008300;
  --good: #0ca30c; --warning: #fab219; --serious: #ec835a; --critical: #d03b3b;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --page: #0d0d0d; --surface-1: #1a1a19; --text-primary: #f0efec; --text-secondary: #c3c2b7;
    --text-muted: #898781; --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
    --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70; --series-4: #c98500;
    --series-5: #d55181; --series-6: #008300;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0d0d0d; --surface-1: #1a1a19; --text-primary: #f0efec; --text-secondary: #c3c2b7;
  --text-muted: #898781; --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
  --series-1: #3987e5; --series-2: #d95926; --series-3: #199e70; --series-4: #c98500;
  --series-5: #d55181; --series-6: #008300;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--text-primary);
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1120px; margin: 0 auto; padding: 24px 16px 48px; }
header h1 { font-size: 22px; margin: 0 0 4px; }
header p { margin: 0; color: var(--text-secondary); }
section { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px;
  padding: 16px 18px; margin-top: 16px; }
section h2 { font-size: 16px; margin: 0 0 4px; }
h2.part { font-size: 18px; margin: 32px 0 8px; color: var(--text-muted); }
section > p.note { margin: 0 0 12px; color: var(--text-secondary); }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px;
  margin-top: 16px; }
.tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 10px;
  padding: 12px 14px; }
.tile .label { color: var(--text-secondary); font-size: 12px; }
.tile .value { font-size: 24px; font-weight: 600; margin-top: 2px; }
.tile .sub { color: var(--text-muted); font-size: 12px; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { text-align: left; padding: 6px 10px 6px 0; border-bottom: 1px solid var(--grid);
  white-space: nowrap; }
th { color: var(--text-secondary); font-weight: 600; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.badge { display: inline-flex; align-items: center; gap: 4px; }
.badge .dot { font-weight: 700; }
.badge.good .dot { color: var(--good); } .badge.critical .dot { color: var(--critical); }
.badge.warning .dot { color: var(--warning); } .badge.serious .dot { color: var(--serious); }
.empty { color: var(--text-muted); font-style: italic; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 16px; margin: 4px 0 10px;
  color: var(--text-secondary); font-size: 12px; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 3px;
  margin-right: 6px; vertical-align: -1px; }
svg { display: block; width: 100%; height: auto; }
svg text { fill: var(--text-muted); font-size: 11px; }
svg .mark { transition: opacity .1s; }
svg .mark:hover { opacity: .75; }
code { font-size: 12px; }
details > summary { cursor: pointer; color: var(--text-secondary); margin: 6px 0; }
footer { margin-top: 20px; color: var(--text-muted); font-size: 12px; }
"""


def _fmt(value: Any) -> str:
    """[쓰임] 칸 값 하나를 글자로 (없음은 '—', 시각은 UTC 분까지, 큰 수는 쉼표)."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M UTC")
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, (float, Decimal)):
        return f"{float(value):,.4g}" if abs(float(value)) < 1000 else f"{float(value):,.0f}"
    return str(value)


def _cell(key: str, value: Any) -> str:
    """[쓰임] 칸 이름에 맞춘 글자 — 걸린 초는 소수 한 자리, 코드 버전은 커밋 앞 7 자."""
    if value is None:
        return "—"
    if key == "seconds":
        return f"{float(value):,.1f}"
    if key == "code_version":
        text = str(value)
        return text[:7] + ("-dirty" if text.endswith("-dirty") else "") if len(text) >= 40 else text
    return _fmt(value)


def _badge(status: str) -> str:
    role, icon, word = STATUS.get(status, ("serious", "?", status))
    dot = f'<span class="dot" aria-hidden="true">{icon}</span>'
    return f'<span class="badge {role}">{dot}{escape(word)}</span>'


def _table(
    rows: Sequence[dict[str, Any]],
    columns: Sequence[tuple[str, str]],
    *,
    numeric: Iterable[str] = (),
) -> str:
    """[쓰임] 줄 목록 → 표. ``columns`` 는 (칸 이름, 머리글)."""
    if not rows:
        return '<p class="empty">아직 기록이 없다.</p>'
    nums = set(numeric)
    head = "".join(
        f'<th class="num">{escape(h)}</th>' if k in nums else f"<th>{escape(h)}</th>"
        for k, h in columns
    )
    body = []
    for row in rows:
        cells = []
        for key, _ in columns:
            value = row.get(key)
            if key == "status":
                cells.append(f"<td>{_badge(str(value))}</td>")
            elif key == "suspect":
                cells.append(f"<td>{_badge('suspect_day' if value else 'normal_day')}</td>")
            else:
                cls = ' class="num"' if key in nums else ""
                cells.append(f"<td{cls}>{escape(_cell(key, value))}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    table = f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    wrapped = f'<div class="scroll">{table}</div>'
    if len(rows) > FOLD_AFTER:  # 긴 표는 접어 둔다 — 그래프가 요약이고 표는 확인용
        return f"<details><summary>표 보기 ({len(rows):,} 줄)</summary>{wrapped}</details>"
    return wrapped


def _section(title: str, note: str, inner: str) -> str:
    return f'<section><h2>{escape(title)}</h2><p class="note">{escape(note)}</p>{inner}</section>'


def _or_error(section: Section, draw: str) -> str:
    return f'<p class="empty">{escape(section.error)}</p>' if section.error else draw


def _segment_widths(values: Sequence[float], width: float, min_w: float = 5.0) -> list[float]:
    """[쓰임] 누적 막대 칸 너비 — 0 이 아닌 칸은 적어도 ``min_w`` px (작은 원인이 사라지지 않게).
    [이유] 1,440 분 중 6 분(0.4%)은 비례로 그리면 3px 도 안 돼 보이지 않는다. 작은 칸을 늘린 만큼
           큰 칸에서 비례로 줄인다. 정확한 값은 풍선 글 · 표에 있다."""
    total = sum(values) or 1.0
    raw = [width * v / total for v in values]
    small = [v > 0 and r < min_w for v, r in zip(values, raw, strict=True)]
    taken = min_w * sum(small)
    big_total = sum(r for r, s in zip(raw, small, strict=True) if not s) or 1.0
    scale = (width - taken) / big_total
    return [min_w if s else r * scale for r, s in zip(raw, small, strict=True)]


def _stacked_rows(
    rows: Sequence[tuple[str, Sequence[tuple[int, str, float]]]], unit: str = "분"
) -> str:
    """[쓰임] 가로 100% 누적 막대 — 줄마다 (이름, [(색 번호, 이름, 값)]). 칸 사이 2px 틈."""
    if not rows:
        return ""
    width, label_w, row_h, gap = 720, 150, 22, 10
    height = len(rows) * (row_h + gap)
    plot_w = width - label_w - 8
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="누적 막대 그래프">']
    for r, (label, segments) in enumerate(rows):
        y = r * (row_h + gap)
        parts.append(f'<text x="0" y="{y + row_h / 2 + 4:.1f}">{escape(label)}</text>')
        total = sum(v for _, _, v in segments) or 1
        x = float(label_w)
        widths = _segment_widths([v for _, _, v in segments], plot_w)
        for (slot, name, value), w in zip(segments, widths, strict=True):
            if value <= 0:
                continue
            seg_w = max(w - 2, 1)  # 2px 틈
            parts.append(
                f'<rect class="mark" x="{x:.1f}" y="{y}" width="{seg_w:.1f}" height="{row_h}"'
                f' rx="3" fill="var(--series-{slot})"><title>{escape(label)} · {escape(name)}'
                f" {value:,.0f}{unit} ({100 * value / total:.1f}%)</title></rect>"
            )
            x += w
    parts.append("</svg>")
    return "".join(parts)


def _legend(items: Sequence[tuple[int, str]]) -> str:
    return (
        '<div class="legend">'
        + "".join(
            f'<span><i style="background: var(--series-{slot})"></i>{escape(name)}</span>'
            for slot, name in items
        )
        + "</div>"
    )


def _tiles(data: PageData) -> str:
    jobs = data.sections["jobs"].rows
    last = max(jobs, key=lambda r: r["started_at"]) if jobs else None
    rows_by_table = {f"{t.layer}/{t.name}": t.rows for t in data.tables}
    reconcile = data.sections.get("kr_reconcile", MISSING).rows
    latest = max(reconcile, key=lambda r: r["reconciled_at"]) if reconcile else None
    tiles = [
        (
            "마지막 실행",
            _badge(last["status"]) if last else "—",
            escape(f"{last['job']} · {_fmt(last['started_at'])}") if last else "실행 기록 없음",
        ),
        ("Delta 표", escape(_fmt(len(data.tables))), "Silver · Gold"),
        (
            "국내 분봉",
            escape(_fmt(rows_by_table.get("silver/kr_minute_bars"))),
            "한국투자증권 · 봉",
        ),
        (
            "국내 유니버스",
            escape(_fmt(rows_by_table.get("silver/kr_universe_prices"))),
            "상장폐지 포함 · 가격 줄",
        ),
        (
            "실시간 대사 (최근)",
            escape(f"{100 * int(latest['matched']) / int(latest['minutes']):.1f}%")
            if latest and latest["minutes"]
            else "—",
            escape(f"{latest['symbol']} {latest['trade_date']} · 같은 분")
            if latest
            else "대사 기록 없음",
        ),
    ]
    return (
        '<div class="tiles">'
        + "".join(
            f'<div class="tile"><div class="label">{escape(label)}</div>'
            f'<div class="value">{value}</div><div class="sub">{sub}</div></div>'
            for label, value, sub in tiles
        )
        + "</div>"
    )


def _kr_sections(s: dict[str, Section]) -> list[str]:
    """[쓰임] 국내 주식(주 원천) 영역들 — 분봉 = 일봉 대조 · 날 감사 · 시장 전체 빈 구간 · 수정주가
    사건 · 생존 편향 · 실시간 대사. 표가 없는 영역은 '아직 없음'."""
    check = s.get("kr_daily_check", MISSING)
    by_symbol: dict[str, dict[str, int]] = {}
    for r in check.rows:
        by_symbol.setdefault(str(r["symbol"]), {})[str(r["result"])] = int(r["days"])
    stacked = _stacked_rows(
        [
            (
                symbol,
                [
                    (i + 1, name, float(counts.get(key, 0)))
                    for i, (key, name) in enumerate(KR_DAILY_PARTS)
                ],
            )
            for symbol, counts in sorted(by_symbol.items())
        ],
        unit="일",
    )
    legend = _legend([(i + 1, name) for i, (_, name) in enumerate(KR_DAILY_PARTS)])
    audit, halts = s.get("kr_audit", MISSING), s.get("kr_halts", MISSING)
    events, survivorship = s.get("kr_events", MISSING), s.get("kr_survivorship", MISSING)
    reconcile = s.get("kr_reconcile", MISSING)
    return [
        _section(
            "국내 주식 — 분봉으로 만든 하루 봉 = 일봉?",
            "같은 원천(한국투자증권)의 분봉과 일봉을 날마다 맞댐. 시가 = 첫 정규 봉,"
            " 종가 = 마감 동시호가 봉. 일봉을 아직 안 받은 날은 뺀다.",
            _or_error(
                check,
                (legend + stacked if by_symbol else "")
                + _table(
                    check.rows,
                    [
                        ("symbol", "종목"),
                        ("result", "결과"),
                        ("days", "날"),
                        ("first_day", "처음"),
                        ("last_day", "마지막"),
                    ],
                    numeric=("days",),
                ),
            ),
        ),
        _section(
            "국내 주식 — 분봉 날 감사",
            "종목마다 받은 날 · 마감 봉 없는 날 · 달력은 쉬는 날인데 분봉이 있는 날 · 장 후 봉 수.",
            _or_error(
                audit,
                _table(
                    audit.rows,
                    [
                        ("symbol", "종목"),
                        ("days", "날"),
                        ("ok_days", "온전"),
                        ("no_closing_bar", "마감 봉 없음"),
                        ("not_open_in_calendar", "달력은 휴장"),
                        ("bars", "봉"),
                        ("after_hours_bars", "장 후 봉"),
                        ("first_day", "처음"),
                        ("last_day", "마지막"),
                    ],
                    numeric=(
                        "days",
                        "ok_days",
                        "no_closing_bar",
                        "not_open_in_calendar",
                        "bars",
                        "after_hours_bars",
                    ),
                ),
            ),
        ),
        _section(
            "국내 주식 — 시장 전체 빈 구간",
            "모든 종목이 같은 때 10 분 넘게 봉이 빈 구간 — 늦게 연 날(opening)과 장 중 정지로"
            " 보이는 구간(intraday, 원인 확인 필요).",
            _or_error(
                halts,
                _table(
                    halts.rows,
                    [
                        ("trade_date", "날짜"),
                        ("kind", "종류"),
                        ("start_time", "시작"),
                        ("end_time", "끝"),
                        ("minutes", "분"),
                        ("symbols", "종목"),
                    ],
                    numeric=("minutes", "symbols"),
                ),
            ),
        ),
        _section(
            "국내 주식 — 수정주가 사건",
            "원주가 ÷ 수정주가 비율이 앞 거래일보다 0.2% 넘게 바뀐 날 (분할 · 분배락)."
            " 가장 큰 배수 = 분할 비율.",
            _or_error(
                events,
                _table(
                    events.rows,
                    [
                        ("symbol", "종목"),
                        ("events", "사건"),
                        ("first_day", "처음"),
                        ("last_day", "마지막"),
                        ("max_step", "가장 큰 배수"),
                    ],
                    numeric=("events", "max_step"),
                ),
            ),
        ),
        _section(
            "국내 주식 — 생존 편향",
            "해마다 연초 종목 전체의 평균 수익률 vs 지금도 상장된 종목만의 평균 (상장폐지 종목 포함"
            " 유니버스, 수정주가 종가 · 단순 평균). 차이 = 생존 편향(%p, 아래쪽 어림).",
            _or_error(
                survivorship,
                _table(
                    survivorship.rows,
                    [
                        ("year", "해"),
                        ("members_at_start", "연초 종목"),
                        ("delisted_in_year", "그 해 폐지"),
                        ("survivors", "생존"),
                        ("all_pct", "전체 평균 %"),
                        ("survivors_pct", "생존만 %"),
                        ("bias_pp", "차이 %p"),
                    ],
                    numeric=(
                        "members_at_start",
                        "delisted_in_year",
                        "survivors",
                        "all_pct",
                        "survivors_pct",
                        "bias_pp",
                    ),
                ),
            ),
        ),
        _section(
            "국내 주식 — 실시간 대사",
            "장 마감 뒤 스트림 1분봉 ↔ 분봉 조회 (정규장 · 마감 봉). 놓친 체결은 누적 거래량이"
            " 끊긴 것으로 가른다.",
            _or_error(
                reconcile,
                _table(
                    reconcile.rows,
                    [
                        ("symbol", "종목"),
                        ("trade_date", "날짜"),
                        ("minutes", "분"),
                        ("matched", "같음"),
                        ("stream_missing", "못 받음"),
                        ("missed_trades", "체결 놓침"),
                        ("values_differ", "값 다름"),
                        ("only_stream", "스트림만"),
                        ("stream_first", "첫 봉"),
                        ("stream_last", "끝 봉"),
                    ],
                    numeric=(
                        "minutes",
                        "matched",
                        "stream_missing",
                        "missed_trades",
                        "values_differ",
                        "only_stream",
                    ),
                ),
            ),
        ),
    ]


def render(data: PageData) -> str:
    """[쓰임] 화면 HTML 한 장."""
    s = data.sections
    lake = data.lake.replace("\\", "/")  # Windows 경로의 역슬래시가 한글 글꼴에서 ₩ 로 보이지 않게
    tables_html = (
        _table(
            [
                {
                    "table": f"{t.layer}/{t.name}",
                    "version": t.version,
                    "rows": t.rows,
                    "op": t.operation,
                    "at": t.committed_at,
                }
                for t in data.tables
            ],
            [
                ("table", "표"),
                ("version", "버전"),
                ("rows", "행"),
                ("op", "마지막 작업"),
                ("at", "마지막 커밋"),
            ],
            numeric=("version", "rows"),
        )
        if data.tables
        else '<p class="empty">레이크에 Delta 표가 없다.</p>'
    )
    body = [
        "<header><h1>Market Data Platform — 파이프라인 상태</h1>"
        "<p>원천: 국내 주식(한국투자증권 Open API, 시세 조회만)</p>"
        f"<p>{escape(_fmt(data.generated_at))} 기준 · 레이크 <code>{escape(lake)}</code></p>"
        "</header>",
        _tiles(data),
        *_kr_sections(s),
        '<h2 class="part">운영</h2>',
        _section(
            "작업별 마지막 실행",
            "실행 기록(PostgreSQL pipeline_runs) — 작업마다 가장 최근 한 번.",
            _or_error(
                s["jobs"],
                _table(
                    s["jobs"].rows,
                    [
                        ("job", "작업"),
                        ("status", "상태"),
                        ("started_at", "시작"),
                        ("seconds", "걸린 초"),
                        ("runs", "실행 수"),
                        ("code_version", "코드 버전"),
                    ],
                    numeric=("seconds", "runs"),
                ),
            ),
        ),
        _section(
            "Delta 표",
            "Silver · Gold 표의 최신 버전과 행 수 (DuckDB 로 읽음, Spark 없이).",
            tables_html,
        ),
        _section(
            "최근 실행 기록",
            "최근 25 번 — 실패하면 오류 첫 줄.",
            _or_error(
                s["runs"],
                _table(
                    s["runs"].rows,
                    [
                        ("started_at", "시작"),
                        ("job", "작업"),
                        ("symbol", "종목"),
                        ("status", "상태"),
                        ("seconds", "걸린 초"),
                        ("error", "오류"),
                    ],
                    numeric=("seconds",),
                ),
            ),
        ),
        "<footer>만든 곳: <code>python -m mdp.ui.report</code> — 읽기만 한다."
        " 주문 · 계좌 기능은 없다.</footer>",
    ]
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>파이프라인 상태</title><style>{CSS}</style></head><body><main>"
        + "".join(body)
        + "</main></body></html>"
    )
