"""가짜 한국투자증권 — 합성 시장(:mod:`mdp.sample.market`)을 진짜 원천과 같은 응답 모양으로.

언제 쓰나: 샘플 만들기(:mod:`mdp.sample.generate`)가 진짜 접속 창구
           (:class:`mdp.kis.client.KisClient`)에 ``httpx.MockTransport`` 로 꽂는다
           — 네트워크 · 키 없이 진짜 Bronze 받기 코드가 돈다.
읽고 쓰는 것: 없음 (요청 → 응답 계산).

흉내 내는 동작 (진짜 원천에서 확인한 것):
- 토큰 발급 ``/oauth2/tokenP``.
- 휴장일: 물은 날부터 24 일씩, 위치 키(``ctx_area_nk``)로 이어 받기.
- 일봉: 물은 기간의 날만, 최근 날 먼저.
- 지난 날 분봉: 물은 시각부터 거슬러 최대 120 개(같은 분 두 줄은 한 페이지에 함께).
  장이 안 열린 날을 물으면 **그 전 거래일** 분봉을 돌려준다.

[이유] 샘플 전용 Bronze 쓰기를 따로 두지 않는다 — 진짜 받기 코드가 이 가짜 원천에서 받아
       Bronze 를 쓰므로, 샘플로 증명한 것(완료 표시 · SHA-256 · 장 안 열린 날 거르기)이
       진짜에도 그대로 맞다.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Final

import httpx

from mdp.sample.market import Bar, Market

__all__ = ["SampleKis"]

PAGE_ROWS: Final = 120


def _ok(**body: Any) -> httpx.Response:
    return httpx.Response(200, json={"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "정상", **body})


def _day(text: str) -> date:
    return date(int(text[:4]), int(text[4:6]), int(text[6:8]))


def _minute_row(bar: Bar) -> dict[str, str]:
    """[쓰임] 분봉 한 줄 — 원천 칸 이름 그대로, 값은 글자."""
    return {
        "stck_bsop_date": f"{bar.day:%Y%m%d}",
        "stck_cntg_hour": bar.bar_time,
        "stck_prpr": str(bar.close),
        "stck_oprc": str(bar.open),
        "stck_hgpr": str(bar.high),
        "stck_lwpr": str(bar.low),
        "cntg_vol": str(bar.volume),
        "acml_tr_pbmn": "0",
    }


class SampleKis:
    """[쓰임] 요청 → 응답. :meth:`handler` 를 ``httpx.MockTransport`` 에 준다."""

    def __init__(self, market: Market) -> None:
        self.market = market
        self.requests = 0

    def _previous_open(self, day: date) -> date:
        day -= timedelta(days=1)
        while not self.market.is_open(day):
            day -= timedelta(days=1)
        return day

    def _holiday(self, request: httpx.Request) -> httpx.Response:
        start = _day(request.url.params["BASS_DT"])
        offset = 24 if request.url.params.get("CTX_AREA_NK") else 0
        days = [start + timedelta(days=offset + i) for i in range(24)]
        rows = []
        for d in days:
            flag = "Y" if self.market.is_open(d) else "N"
            rows.append(
                {
                    "bass_dt": f"{d:%Y%m%d}",
                    "wday_dvsn_cd": f"{(d.isoweekday() % 7) + 1:02d}",
                    "bzdy_yn": "Y" if d.weekday() < 5 else "N",
                    "tr_day_yn": flag,
                    "opnd_yn": flag,
                    "sttl_day_yn": flag,
                }
            )
        body = {
            "rt_cd": "0",
            "msg_cd": "KIOK0500",
            "output": rows,
            "ctx_area_fk": "F",
            "ctx_area_nk": "" if offset else "NEXT",
        }
        return httpx.Response(200, json=body, headers={"tr_cont": "M"})

    def _daily(self, request: httpx.Request) -> httpx.Response:
        symbol = request.url.params["FID_INPUT_ISCD"]
        first = _day(request.url.params["FID_INPUT_DATE_1"])
        last = _day(request.url.params["FID_INPUT_DATE_2"])
        basis = "adjusted" if request.url.params["FID_ORG_ADJ_PRC"] == "0" else "raw"
        rows = []
        for (sym, day, kind), (o, h, low, c, v) in sorted(self.market.daily.items(), reverse=True):
            if sym == symbol and kind == basis and first <= day <= last:
                rows.append(
                    {
                        "stck_bsop_date": f"{day:%Y%m%d}",
                        "stck_oprc": str(o),
                        "stck_hgpr": str(h),
                        "stck_lwpr": str(low),
                        "stck_clpr": str(c),
                        "acml_vol": str(v),
                        "mod_yn": "N",
                    }
                )
        return _ok(output1={}, output2=rows)

    def _minute(self, request: httpx.Request) -> httpx.Response:
        symbol = request.url.params["FID_INPUT_ISCD"]
        asked = _day(request.url.params["FID_INPUT_DATE_1"])
        day = asked if self.market.is_open(asked) else self._previous_open(asked)
        cursor = request.url.params["FID_INPUT_HOUR_1"]
        newest_first = sorted(
            self.market.sent_bars.get((symbol, day), []), key=lambda b: b.minute, reverse=True
        )
        page: list[Bar] = []
        for bar in newest_first:
            if bar.bar_time > cursor:
                continue
            if len(page) >= PAGE_ROWS and bar.minute != page[-1].minute:
                break
            page.append(bar)
        return _ok(output1={}, output2=[_minute_row(b) for b in page])

    def handler(self, request: httpx.Request) -> httpx.Response:
        """[쓰임] 경로로 갈라 응답한다. 모르는 경로는 404."""
        self.requests += 1
        path = request.url.path
        if path == "/oauth2/tokenP":
            return httpx.Response(200, json={"access_token": "SAMPLE", "expires_in": 86400})
        if path.endswith("chk-holiday"):
            return self._holiday(request)
        if path.endswith("inquire-daily-itemchartprice"):
            return self._daily(request)
        if path.endswith("inquire-time-dailychartprice"):
            return self._minute(request)
        return httpx.Response(404, content=json.dumps({"rt_cd": "1"}).encode())
