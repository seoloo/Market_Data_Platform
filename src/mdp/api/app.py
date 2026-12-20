"""조회 API 앱 — 경로 여섯 개(조회 다섯, 예측 하나), 읽기만(GET).

언제 쓰나: ``python -m mdp.api`` (:mod:`mdp.api.__main__`) 가 :func:`create_app_from_env` 로, 시험이
          :func:`create_app` 에 가짜 읽는 쪽을 끼워서.
읽고 쓰는 것: 읽는 쪽(:mod:`mdp.api.store`)이 읽는다 — PostgreSQL ``gold_kr_daily``,
              ``pipeline_runs``, Delta ``silver/kr_minute_bars``. 이 앱은 아무것도 쓰지 않는다.

[이유] 오류를 셋으로 가른다(ADR 0013 규칙 6): 없는 종목, 날 = 404,
       잘못된 입력, 너무 큰 요청 = 422, DB, 레이크가 꺼짐 = 503. 일봉 DB 가 꺼져도 분봉 경로는
       산다(읽는 쪽을 따로 주입한다).
       경로 함수는 동기 ``def`` — 요청이 적고 psycopg, DuckDB 가 동기라 async 로 얻는 것이 없다
       (FastAPI 가 동기 함수를 스레드 풀에서 돌린다).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Final

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse

from mdp.api.schemas import (
    ComponentHealth,
    DailyResponse,
    HealthResponse,
    MinutesResponse,
    PredictResponse,
    RunsResponse,
    SymbolsResponse,
)
from mdp.api.store import (
    Closable,
    DbReader,
    LakeReader,
    PredictReader,
    StoreUnavailableError,
    UnavailableStore,
)
from mdp.logs import log_json

__all__ = [
    "MAX_DAILY_ROWS",
    "MAX_DAILY_SPAN_DAYS",
    "MAX_RUNS_LIMIT",
    "create_app",
    "create_app_from_env",
]

API_VERSION: Final = "0.1.0"
MAX_DAILY_ROWS: Final = 1000
"""일봉 한 번에 돌려주는 줄 상한 (거래일 약 4 년치 — 거래일 수는 연 250 일 안팎)."""
MAX_DAILY_SPAN_DAYS: Final = 1100
"""``start`` ~ ``end`` 사이 상한(달력 일수, 약 3 년)."""
DEFAULT_RUNS_LIMIT: Final = 20
MAX_RUNS_LIMIT: Final = 100
SYMBOL_PATTERN: Final = r"^[0-9A-Z]{6}$"
"""종목 코드 — 6 자리 숫자, 영대문자 (신형 영숫자 코드 포함)."""
JOB_PATTERN: Final = r"^[a-z0-9_.]{1,64}$"

SymbolPath = Annotated[
    str, Path(pattern=SYMBOL_PATTERN, description="종목 코드 6 자리 (예: 005930)")
]


def get_db(request: Request) -> DbReader:
    """[쓰임] 이 앱에 끼운 PostgreSQL 읽는 쪽 — 경로가 의존성으로 받는다 (시험은 가짜를 끼운다)."""
    db: DbReader = request.app.state.db
    return db


def get_lake(request: Request) -> LakeReader:
    """[쓰임] 이 앱에 끼운 레이크 읽는 쪽."""
    lake: LakeReader = request.app.state.lake
    return lake


def get_predictor(request: Request) -> PredictReader:
    """[쓰임] 이 앱에 끼운 예측 읽는 쪽."""
    predictor: PredictReader = request.app.state.predictor
    return predictor


Db = Annotated[DbReader, Depends(get_db)]
Lake = Annotated[LakeReader, Depends(get_lake)]
Predictor = Annotated[PredictReader, Depends(get_predictor)]


def create_app(db: DbReader, lake: LakeReader, predictor: PredictReader | None = None) -> FastAPI:
    """[쓰임] 읽는 쪽(일봉 DB, 분봉 레이크, 예측)을 끼운 앱을 만든다. 읽는 쪽에 ``open``,
    ``close`` 가 있으면
    앱이 켜지고 꺼질 때 부른다. 예측 쪽을 주지 않으면 예측 경로만 503 이다."""
    predict_reader: PredictReader = (
        predictor
        if predictor is not None
        else UnavailableStore("예측 모델이 연결되지 않았다 (MDP_MLFLOW_URI)")
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        closables = [r for r in (db, lake, predict_reader) if isinstance(r, Closable)]
        for reader in closables:
            reader.open()
        try:
            yield
        finally:
            for reader in closables:
                reader.close()

    app = FastAPI(
        title="Market Data Platform 조회 API",
        version=API_VERSION,
        description="읽기 전용. 일봉, 실행 기록은 PostgreSQL, 분봉은 Delta(DuckDB). "
        "가격은 JSON 문자열로 내보낸다. 이 PC(127.0.0.1)에서만 연다 — 인증 없음(ADR 0013).",
        lifespan=lifespan,
    )
    app.state.db = db
    app.state.lake = lake
    app.state.predictor = predict_reader

    @app.exception_handler(StoreUnavailableError)
    def _unavailable(request: Request, exc: StoreUnavailableError) -> JSONResponse:
        log_json(event="store_unavailable", path=request.url.path, reason=str(exc))
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.get("/health", response_model=HealthResponse, responses={503: {"model": HealthResponse}})
    def health(db: Db, lake: Lake) -> JSONResponse:
        """살아 있나, 무엇이 꺼져 있나. 하나라도 꺼져 있으면 503 (몸통은 같은 모양)."""
        postgres = _component(db.ping)
        lake_health = _component(lake.ping)
        ok = postgres.ok and lake_health.ok
        body = HealthResponse(
            status="ok" if ok else "degraded", postgres=postgres, lake=lake_health
        )
        return JSONResponse(status_code=200 if ok else 503, content=body.model_dump(mode="json"))

    @app.get("/v1/symbols", response_model=SymbolsResponse)
    def symbols(db: Db) -> SymbolsResponse:
        """조회할 수 있는 종목과 일봉 날짜 범위 (PostgreSQL ``gold_kr_daily``)."""
        items = db.symbols()
        return SymbolsResponse(count=len(items), symbols=items)

    @app.get("/v1/daily/{symbol}", response_model=DailyResponse)
    def daily(
        symbol: SymbolPath,
        db: Db,
        start: Annotated[date | None, Query(description="첫 날 (포함). 없으면 처음부터")] = None,
        end: Annotated[date | None, Query(description="마지막 날 (포함). 없으면 끝까지")] = None,
    ) -> DailyResponse:
        """하루 봉 + 분봉 ↔ 일봉 대조 결과. 응답에 계보(``gold_version``, ``loaded_run_id``)."""
        if start is not None and end is not None:
            if start > end:
                raise HTTPException(422, "start 가 end 보다 늦다")
            if (end - start).days > MAX_DAILY_SPAN_DAYS:
                raise HTTPException(422, f"기간이 너무 길다 (최대 {MAX_DAILY_SPAN_DAYS} 일)")
        page = db.daily(symbol, start, end, MAX_DAILY_ROWS + 1)
        if page is None:
            raise HTTPException(404, f"일봉이 없는 종목이다: {symbol}")
        if len(page.bars) > MAX_DAILY_ROWS:
            raise HTTPException(
                422, f"결과가 상한({MAX_DAILY_ROWS} 줄)을 넘는다 — start, end 로 기간을 좁혀라"
            )
        return DailyResponse(
            symbol=symbol,
            start=start,
            end=end,
            count=len(page.bars),
            gold_version=page.gold_version,
            loaded_run_id=page.loaded_run_id,
            bars=page.bars,
        )

    @app.get("/v1/minutes/{symbol}/{day}", response_model=MinutesResponse)
    def minutes(
        symbol: SymbolPath,
        day: Annotated[date, Path(description="거래일 YYYY-MM-DD")],
        lake: Lake,
    ) -> MinutesResponse:
        """그 종목, 그날 1분봉 (Delta ``silver/kr_minute_bars`` 를 DuckDB 로 읽음)."""
        page = lake.minutes(symbol, day)
        if page is None:
            raise HTTPException(404, f"그날 분봉이 없다: {symbol} {day.isoformat()}")
        return MinutesResponse(
            symbol=symbol,
            trade_date=day,
            count=len(page.bars),
            volume_total=sum(bar.volume for bar in page.bars),
            silver_version=page.silver_version,
            bars=page.bars,
        )

    @app.get("/v1/runs", response_model=RunsResponse)
    def runs(
        db: Db,
        job: Annotated[
            str | None, Query(pattern=JOB_PATTERN, description="작업 이름 (예: serve.kr_daily)")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_RUNS_LIMIT)] = DEFAULT_RUNS_LIMIT,
    ) -> RunsResponse:
        """최근 실행 기록 (PostgreSQL ``pipeline_runs``) — 시작 시각 내림차순."""
        items = db.runs(job, limit)
        if job is not None and not items:
            raise HTTPException(404, f"그 작업의 실행 기록이 없다: {job}")
        return RunsResponse(count=len(items), runs=items)

    @app.get(
        "/v1/predict/vol/{symbol}",
        response_model=PredictResponse,
        responses={404: {"description": "특징 표에 없거나 최신 행의 특징이 빈 종목"}},
    )
    def predict_vol(symbol: SymbolPath, predictor: Predictor) -> PredictResponse:
        """종목의 향후 20 거래일 실현 변동성(연율) 예측 — 특징 표 최신 행에 별칭 champion
        모델을 적용.
        응답에 계보(``model_version``, ``mlflow_run_id``, ``feature_version``). 방향, 매매 신호가
        아니다."""
        result = predictor.predict(symbol)
        if result is None:
            raise HTTPException(404, f"예측할 특징이 없는 종목이다: {symbol}")
        return result

    return app


def _component(ping: Callable[[], str]) -> ComponentHealth:
    """[쓰임] 건강 검사 한 칸 — 읽는 쪽 ``ping`` 이 오류를 내면 꺼진 것으로."""
    try:
        return ComponentHealth(ok=True, detail=ping())
    except StoreUnavailableError as exc:
        return ComponentHealth(ok=False, detail=str(exc))


def create_app_from_env() -> FastAPI:
    """[쓰임] 환경 변수로 읽는 쪽을 만든 앱 — ``MDP_PG_DSN`` (PostgreSQL),
              ``MDP_LAKE_ROOT`` (레이크), ``MDP_MLFLOW_URI`` (예측 모델).
    [이유] ``MDP_PG_DSN`` 이 없으면 DB 쪽만 '주소가 없다' 로 503 이고 분봉 경로는 산다. 예측도
    같다."""
    import os

    from mdp.api.lake import DuckLakeReader, lake_root

    dsn = os.environ.get("MDP_PG_DSN")
    db: DbReader
    if dsn:
        from mdp.api.pg import PostgresReader

        db = PostgresReader(dsn)
    else:
        db = UnavailableStore("PostgreSQL 주소가 없다 (MDP_PG_DSN)")
    predictor: PredictReader
    mlflow_uri = os.environ.get("MDP_MLFLOW_URI")
    if mlflow_uri:
        from mdp.api.predict import ChampionPredictor, MlflowChampionSource

        predictor = ChampionPredictor(
            lake_root(),
            MlflowChampionSource(mlflow_uri),
            refresh_seconds=float(os.environ.get("MDP_PREDICT_REFRESH_S", "60")),
        )
    else:
        predictor = UnavailableStore("MLflow 주소가 없다 (MDP_MLFLOW_URI)")
    return create_app(db, DuckLakeReader(lake_root()), predictor)
