"""조회 API 가 데이터를 읽는 쪽의 약속(인터페이스)과, 읽을 수 없을 때의 오류.

언제 쓰나: :mod:`mdp.api.app` 이 경로마다 읽는 쪽을 주입받을 때, 시험이 가짜를 끼울 때.
읽고 쓰는 것: 없음.

[이유] 경로 함수는 PostgreSQL, DuckDB 를 모른다 —
       읽는 쪽 둘(:class:`DbReader`, :class:`LakeReader`)만 안다. 그래서 시험은 키, DB 없이
       가짜를 끼워 경로를 시험하고, E-2 에서 예측을 내줄 읽는 쪽이 늘어도 경로 모양이 흔들리지
       않는다. 일봉 DB 와 분봉 레이크를 **따로** 둔 것도 같은 이유다 —
       한쪽이 꺼져도 다른 쪽 경로는 산다(ADR 0013 규칙 6).
"""

from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from mdp.api.schemas import DailyPage, MinutePage, PredictResponse, RunItem, SymbolItem

__all__ = [
    "Closable",
    "DbReader",
    "LakeReader",
    "PredictReader",
    "StoreUnavailableError",
    "UnavailableStore",
]


class StoreUnavailableError(Exception):
    """[쓰임] 읽는 곳(PostgreSQL, 레이크)이 꺼져 있거나 읽지 못했다 — API 는 503 으로 바꾼다.
    [이유] 메시지는 응답에 그대로 나간다 — 주소, 비밀번호 같은 것을 넣지 않는다(종류만)."""


@runtime_checkable
class Closable(Protocol):
    """[쓰임] 열고 닫을 것이 있는 읽는 쪽(연결 풀 등) — 앱이 켜질 때 ``open``, 꺼질 때 ``close``."""

    def open(self) -> None: ...

    def close(self) -> None: ...


class DbReader(Protocol):
    """[쓰임] PostgreSQL 에서 읽는 것 — 일봉 복사본과 실행 기록. 못 읽으면 StoreUnavailableError."""

    def ping(self) -> str:
        """[쓰임] 살아 있으면 한 줄 설명을, 아니면 StoreUnavailableError."""
        ...

    def symbols(self) -> list[SymbolItem]: ...

    def daily(
        self, symbol: str, start: date | None, end: date | None, limit: int
    ) -> DailyPage | None:
        """[쓰임] 종목의 일봉을 날짜 순으로 ``limit`` 줄까지. 없는 종목이면 None.
        [이유] 상한을 넘었는지 알리려고 호출하는 쪽이 ``상한 + 1`` 을 요청한다."""
        ...

    def runs(self, job: str | None, limit: int) -> list[RunItem]:
        """[쓰임] 최근 실행 기록 — 시작 시각 내림차순."""
        ...


class LakeReader(Protocol):
    """[쓰임] 레이크(Delta)에서 읽는 것 — 하루 분봉. 못 읽으면 StoreUnavailableError."""

    def ping(self) -> str: ...

    def minutes(self, symbol: str, day: date) -> MinutePage | None:
        """[쓰임] 그 종목, 그날 1분봉 전부. 그날 봉이 없으면 None."""
        ...


class PredictReader(Protocol):
    """[쓰임] 예측을 내주는 것 — 특징 표의 최신 행에 champion 모델을 적용(ADR 0014). 못 하면
    StoreUnavailableError.
    [이유] 일봉 DB, 분봉 레이크와 **따로** 둔다 — MLflow 가 꺼져도 다른 경로는 산다(ADR 0013 규칙
    6)."""

    def predict(self, symbol: str) -> PredictResponse | None:
        """[쓰임] 그 종목의 예측. 종목이 특징 표에 없거나 최신 행의 특징이 비면 None."""
        ...


class UnavailableStore:
    """[쓰임] 주소, 경로를 받지 못했을 때 읽는 쪽 자리를 채운다 — 부르면 늘 이유와 함께 503.
    [이유] 환경 변수가 빠졌다고 앱이 못 켜지면, 켜진 쪽 경로까지 죽는다."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def _fail(self) -> StoreUnavailableError:
        return StoreUnavailableError(self._reason)

    def ping(self) -> str:
        raise self._fail()

    def symbols(self) -> list[SymbolItem]:
        raise self._fail()

    def daily(
        self, symbol: str, start: date | None, end: date | None, limit: int
    ) -> DailyPage | None:
        raise self._fail()

    def runs(self, job: str | None, limit: int) -> list[RunItem]:
        raise self._fail()

    def minutes(self, symbol: str, day: date) -> MinutePage | None:
        raise self._fail()

    def predict(self, symbol: str) -> PredictResponse | None:
        raise self._fail()
