"""예측 읽는 쪽 — 특징 표의 종목 최신 행에 별칭 ``champion`` 모델을 적용한다 (E-2, ADR 0014 6 절).

언제 쓰나: :func:`mdp.api.app.create_app_from_env` 가 만든다(``MDP_MLFLOW_URI`` 가 있을 때).
읽고 쓰는 것: Delta ``gold/kr_vol_features``(DuckDB, 읽기만), MLflow 서버(별칭 조회, 모델 내려받기,
읽기만).
              학습, 승격은 하지 않는다.

[이유] 모델은 별칭 ``champion`` 으로 찾고, 정해진 간격(``refresh_seconds``)마다 별칭이 가리키는
버전을 다시
       확인해 바뀌면 새 모델을 읽는다 — 승격 때 API 를 다시 배포하지 않는다. 별칭을 확인하지
       못하면(MLflow
       꺼짐) 지난번 모델을 계속 쓰지 않고 503 이다: 지금 champion 이 무엇인지 모르는 채 예측을
       내주지 않는다.
       특징 표는 최신 Delta 버전을 먼저 알아내 **그 버전으로** 읽고 응답에 ``feature_version`` 으로
       싣는다.
       학습 코드(:mod:`mdp.ml` 의 나머지)는 import 하지 않는다 — 열 이름
       상수(:mod:`mdp.ml.schema`)만(import-linter).
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from mdp.api.schemas import PredictResponse
from mdp.api.store import StoreUnavailableError
from mdp.ml.schema import (
    CHAMPION_ALIAS,
    FEATURE_COLUMNS,
    FEATURE_TABLE_PARTS,
    REGISTERED_MODEL_NAME,
)

if TYPE_CHECKING:
    import duckdb

__all__ = [
    "ChampionInfo",
    "ChampionPredictor",
    "ChampionSource",
    "MlflowChampionSource",
    "PredictFn",
]

DEFAULT_REFRESH_SECONDS: Final = 60.0
MLFLOW_TIMEOUT_SECONDS: Final = "5"
DUCKDB_THREADS: Final = 4
DUCKDB_MEMORY: Final = "2GB"

PredictFn = Callable[[Sequence[Sequence[float]]], Sequence[float]]


@dataclass(frozen=True)
class ChampionInfo:
    """[쓰임] 별칭 ``champion`` 이 지금 가리키는 모델 버전과 그것을 만든 MLflow 실행."""

    version: str
    run_id: str


class ChampionSource(Protocol):
    """[쓰임] 모델을 찾는 쪽의 약속 — 시험은 가짜를 끼운다. 못 하면 StoreUnavailableError."""

    def current(self) -> ChampionInfo: ...

    def load(self, info: ChampionInfo) -> PredictFn: ...


class MlflowChampionSource:
    """[쓰임] MLflow 서버에서 별칭 ``champion`` 을 찾고 그 모델을 내려받는다 (읽기만)."""

    def __init__(self, tracking_uri: str) -> None:
        # [이유] 서버가 꺼졌을 때 기본값(다시 시도 7 번, 지수 대기)은 요청 하나가 몇 분씩 매달린다.
        os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "0")
        os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", MLFLOW_TIMEOUT_SECONDS)
        self._uri = tracking_uri

    def current(self) -> ChampionInfo:
        from mlflow import MlflowClient
        from mlflow.exceptions import MlflowException

        try:
            version = MlflowClient(self._uri).get_model_version_by_alias(
                REGISTERED_MODEL_NAME, CHAMPION_ALIAS
            )
        except (MlflowException, OSError) as exc:
            raise StoreUnavailableError(
                f"MLflow 에서 champion 을 찾지 못했다 ({type(exc).__name__})"
            ) from exc
        if not version.run_id:
            raise StoreUnavailableError("champion 모델에 MLflow 실행 번호가 없다")
        return ChampionInfo(version=str(version.version), run_id=str(version.run_id))

    def load(self, info: ChampionInfo) -> PredictFn:
        import mlflow
        import mlflow.sklearn
        from mlflow.exceptions import MlflowException

        mlflow.set_tracking_uri(self._uri)
        try:
            model: Any = mlflow.sklearn.load_model(
                f"models:/{REGISTERED_MODEL_NAME}/{info.version}"
            )
        except (MlflowException, OSError) as exc:
            raise StoreUnavailableError(
                f"champion 모델을 읽지 못했다 ({type(exc).__name__})"
            ) from exc

        def predict(rows: Sequence[Sequence[float]]) -> Sequence[float]:
            return [float(v) for v in model.predict(rows)]

        return predict


def _latest_version(table_dir: Path) -> int:
    log = table_dir / "_delta_log"
    versions = [int(p.stem) for p in log.glob("*.json") if re.fullmatch(r"\d+", p.stem)]
    if not versions:
        raise StoreUnavailableError("특징 표가 없다 (gold/kr_vol_features)")
    return max(versions)


class ChampionPredictor:
    """[쓰임] :class:`mdp.api.store.PredictReader` 의 구현 — 종목 하나의 최신 특징 행에
    champion 을 적용."""

    def __init__(
        self,
        lake: Path,
        source: ChampionSource,
        refresh_seconds: float = DEFAULT_REFRESH_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._table_dir = lake.joinpath(*FEATURE_TABLE_PARTS)
        self._source = source
        self._refresh = refresh_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._con: duckdb.DuckDBPyConnection | None = None
        self._checked_at: float | None = None
        self._info: ChampionInfo | None = None
        self._fn: PredictFn | None = None

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    # ------------------------------------------------------------ champion
    def _champion(self) -> tuple[ChampionInfo, PredictFn]:
        """[쓰임] 지금 쓸 (정보, 예측 함수). 간격이 지났으면 별칭을 다시 확인하고, 바뀌었으면
        다시 읽는다."""
        with self._lock:
            now = self._clock()
            info, fn = self._info, self._fn
            due = self._checked_at is None or now - self._checked_at >= self._refresh
            if due or info is None or fn is None:
                latest = (
                    self._source.current()
                )  # 실패하면 StoreUnavailableError — 지난 모델을 쓰지 않는다
                if info is None or fn is None or latest != info:
                    fn = self._source.load(latest)
                    self._info, self._fn = latest, fn
                info = latest
                self._checked_at = now
            return info, fn

    # ------------------------------------------------------------ 특징
    def _cursor(self) -> duckdb.DuckDBPyConnection:
        import duckdb

        with self._lock:
            if self._con is None:
                try:
                    con = duckdb.connect()
                    con.execute("INSTALL delta")
                    con.execute("LOAD delta")
                    con.execute(f"SET threads = {DUCKDB_THREADS}")
                    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY}'")
                except duckdb.Error as exc:
                    raise StoreUnavailableError(
                        f"DuckDB 를 켜지 못했다 ({type(exc).__name__})"
                    ) from exc
                self._con = con
            return self._con.cursor()

    def _latest_row(self, symbol: str) -> tuple[int, Any, list[float | None]] | None:
        import duckdb

        version = _latest_version(self._table_dir)
        path = self._table_dir.as_posix().replace("'", "''")
        columns = ", ".join(FEATURE_COLUMNS)
        sql = (
            f"SELECT trade_date, {columns} FROM delta_scan('{path}', version => {version})"
            " WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1"
        )
        try:
            cursor = self._cursor()
            try:
                rows = cursor.execute(sql, [symbol]).fetchall()
            finally:
                cursor.close()
        except duckdb.Error as exc:
            raise StoreUnavailableError(f"특징 표에서 읽지 못했다 ({type(exc).__name__})") from exc
        if not rows:
            return None
        return version, rows[0][0], list(rows[0][1:])

    # ------------------------------------------------------------ 약속
    def ping(self) -> str:
        return f"{'/'.join(FEATURE_TABLE_PARTS)} v{_latest_version(self._table_dir)}"

    def predict(self, symbol: str) -> PredictResponse | None:
        """[쓰임] 그 종목의 가장 최근 날 특징으로 향후 20 거래일 변동성을 예측한다. 종목이
        없거나 그 행의 특징이
        모두 채워지지 않았으면 None(404)."""
        info, fn = self._champion()
        found = self._latest_row(symbol)
        if found is None:
            return None
        feature_version, as_of, values = found
        if any(v is None or v != v for v in values):  # None 이거나 NaN
            return None
        [predicted] = fn([[float(v) for v in values if v is not None]])
        return PredictResponse(
            symbol=symbol,
            as_of=as_of,
            predicted_vol_20d=float(predicted),
            model_name=REGISTERED_MODEL_NAME,
            model_version=info.version,
            mlflow_run_id=info.run_id,
            feature_version=feature_version,
        )
