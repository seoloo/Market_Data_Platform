"""조회 API 의 응답 모양 — Pydantic 모델이 곧 계약이고 ``/docs`` (OpenAPI) 의 원천이다.

언제 쓰나: :mod:`mdp.api.app` 의 경로가 응답 모델로, 읽는 쪽(:mod:`mdp.api.store`)이 돌려줄
          줄의 모양으로.
읽고 쓰는 것: 없음(모양만 정한다).

[이유] 가격은 ``Decimal`` 을 JSON **문자열**로 내보낸다(ADR 0013 규칙 3, ADR 0006).
       JSON 실수로 바꾸면 소수 값이 정확히 담기지 않아 'PostgreSQL, Delta 와 글자까지 같음' 을
       API 에서 깨게 된다.
       ``101.00`` 의 끝 0 도 그대로 남긴다(저장소 칸이 ``numeric(18,2)`` 라 모양이 정해져 있다).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

__all__ = [
    "ComponentHealth",
    "DailyBar",
    "DailyPage",
    "DailyResponse",
    "HealthResponse",
    "MinuteBar",
    "MinutePage",
    "MinutesResponse",
    "PredictResponse",
    "Price",
    "RunItem",
    "RunsResponse",
    "SymbolItem",
    "SymbolsResponse",
]


def _decimal_text(value: Decimal) -> str:
    """[쓰임] ``Decimal`` → 지수 없는 글자 (``Decimal('1E+2')`` 도 ``100`` 으로)."""
    return format(value, "f")


Price = Annotated[Decimal, PlainSerializer(_decimal_text, return_type=str, when_used="json")]
"""가격, 금액 칸 — 안에서는 Decimal, JSON 으로는 글자."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


# ---------------------------------------------------------------- 건강
class ComponentHealth(_Model):
    """[쓰임] 건강 검사 한 칸 — 켜져 있나, 한 줄 설명(주소, 비밀번호는 싣지 않는다)."""

    ok: bool
    detail: str


class HealthResponse(_Model):
    """[쓰임] ``GET /health`` — 무엇이 살아 있고 무엇이 꺼져 있나."""

    status: Literal["ok", "degraded"]
    postgres: ComponentHealth
    lake: ComponentHealth


# ---------------------------------------------------------------- 종목
class SymbolItem(_Model):
    """[쓰임] 조회할 수 있는 종목 하나 — 일봉 날짜 범위와 날 수."""

    symbol: str
    first_date: date
    last_date: date
    days: int


class SymbolsResponse(_Model):
    """[쓰임] ``GET /v1/symbols``."""

    count: int
    symbols: list[SymbolItem]


# ---------------------------------------------------------------- 일봉
class DailyBar(_Model):
    """[쓰임] 하루 봉 — 분봉으로 만든 값(``m_*``), 일봉 원주가(``raw_*``),
    수정주가(``adjusted_*``), 대조 결과."""

    trade_date: date
    m_open: Price
    m_high: Price
    m_low: Price
    m_close: Price
    has_closing_bar: bool
    m_volume: int
    m_after_hours_volume: int
    raw_open: Price | None
    raw_high: Price | None
    raw_low: Price | None
    raw_close: Price | None
    raw_volume: int | None
    adjusted_open: Price | None
    adjusted_high: Price | None
    adjusted_low: Price | None
    adjusted_close: Price | None
    adjusted_volume: int | None
    result: str = Field(
        description="분봉 ↔ 일봉 대조 결과: match_raw, match_adjusted, no_closing_bar, "
        "price_basis_differs, no_daily, other"
    )
    volume_gap: int | None = Field(description="일봉 거래량 − 분봉 거래량 합 (일봉 없는 날은 null)")


class DailyPage(_Model):
    """[쓰임] 읽는 쪽이 돌려주는 일봉 묶음 — 줄들과 그 줄이 어디서 왔나(계보)."""

    bars: list[DailyBar]
    gold_version: int
    loaded_run_id: UUID


class DailyResponse(_Model):
    """[쓰임] ``GET /v1/daily/{symbol}`` — 일봉과 계보."""

    symbol: str
    start: date | None
    end: date | None
    count: int
    gold_version: int = Field(description="복사한 Gold Delta 표 버전 (계보)")
    loaded_run_id: UUID = Field(description="복사한 작업 — /v1/runs 의 run_id 와 같다 (계보)")
    bars: list[DailyBar]


# ---------------------------------------------------------------- 분봉
class MinuteBar(_Model):
    """[쓰임] 1분봉 하나 (Silver ``kr_minute_bars``)."""

    bar_time: str = Field(description="봉 시각 HHMMSS (한국 시각)")
    minute_of_day: int = Field(description="자정부터 지난 분 (09:00 = 540)")
    session: str = Field(description="regular, closing_auction, after_hours")
    open: Price
    high: Price
    low: Price
    close: Price
    volume: int
    cum_value: Price = Field(description="누적 거래대금 (원천이 준 그대로)")


class MinutePage(_Model):
    """[쓰임] 읽는 쪽이 돌려주는 분봉 묶음 — 줄들과 읽은 Silver 표 버전."""

    bars: list[MinuteBar]
    silver_version: int


class MinutesResponse(_Model):
    """[쓰임] ``GET /v1/minutes/{symbol}/{date}``."""

    symbol: str
    trade_date: date
    count: int
    volume_total: int = Field(description="그날 분봉 거래량 합 (장 후 포함)")
    silver_version: int = Field(description="읽은 Silver Delta 표 버전 (계보)")
    bars: list[MinuteBar]


# ---------------------------------------------------------------- 실행 기록
class RunItem(_Model):
    """[쓰임] 작업 실행 한 번 (``pipeline_runs`` 한 줄). 인자(``params``)는 싣지 않는다."""

    run_id: UUID
    job: str
    status: str = Field(description="running, succeeded, failed")
    started_at: datetime
    finished_at: datetime | None
    seconds: float | None = Field(description="걸린 시간(초) — 아직 도는 중이면 null")
    code_version: str
    params_sha256: str
    error: str | None


class RunsResponse(_Model):
    """[쓰임] ``GET /v1/runs``."""

    count: int
    runs: list[RunItem]


# ---------------------------------------------------------------- 예측
class PredictResponse(_Model):
    """[쓰임] ``GET /v1/predict/vol/{symbol}`` — 향후 20 거래일 실현 변동성(연율) 예측과 계보.
    예측값은 추정값이라 JSON 수로 낸다(ADR 0006 대상이 아니다). 방향, 매매 신호가 아니다."""

    symbol: str
    as_of: date = Field(description="예측에 쓴 특징의 날짜 (그날 종가까지의 값)")
    predicted_vol_20d: float = Field(description="향후 20 거래일 실현 변동성 예측 (연율, √252)")
    model_name: str = Field(description="등록 모델 이름")
    model_version: str = Field(description="별칭 champion 이 가리키는 등록 모델 버전 (계보)")
    mlflow_run_id: str = Field(description="그 모델을 학습한 MLflow 실행 번호 (계보)")
    feature_version: int = Field(description="읽은 특징 Delta 표 버전 (계보)")
