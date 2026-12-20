"""예측 경로 시험 — 키, MLflow, DB 없이 가짜 champion 출처와 손으로 만든 작은 특징 Delta 표로.

보는 것: 응답 모양과 계보, 별칭이 바뀌면 다시 읽기(간격 안에서는 다시 확인하지 않음), 종목 없음 404,
MLflow 가 꺼지면 예측 경로만 503 이고 다른 경로는 200, 특징 표가 없으면 503, 쓰기 메서드 405.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mdp.api.app import create_app
from mdp.api.predict import ChampionInfo, ChampionPredictor, PredictFn
from mdp.api.store import StoreUnavailableError, UnavailableStore
from mdp.ml.schema import FEATURE_COLUMNS, REGISTERED_MODEL_NAME
from tests.mdp.api.fakes import FakeDb, FakeLake

COLUMNS = ("symbol", "trade_date", *FEATURE_COLUMNS, "label_vol_20d", "silver_version", "run_id")
RUN_ID = "a" * 32


def _write_feature_table(root: Path, rows: list[str], version: int = 0) -> None:
    """[쓰임] 특징 표 모양의 작은 Delta 표 — ``version`` 까지 같은 로그를 둔다."""
    duckdb = pytest.importorskip("duckdb")
    table = root / "gold" / "kr_vol_features"
    (table / "_delta_log").mkdir(parents=True)
    parquet = table / "part-0.parquet"
    con = duckdb.connect()
    con.execute(
        f"COPY (SELECT * FROM (VALUES {', '.join(rows)}) t({', '.join(COLUMNS)}))"
        f" TO '{parquet.as_posix()}' (FORMAT parquet)"
    )
    con.close()
    types = {
        "symbol": "string",
        "trade_date": "date",
        "silver_version": "integer",
        "run_id": "string",
    }
    schema = json.dumps(
        {
            "type": "struct",
            "fields": [
                {"name": c, "type": types.get(c, "double"), "nullable": True, "metadata": {}}
                for c in COLUMNS
            ],
        }
    )
    log = [
        {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}},
        {
            "metaData": {
                "id": str(uuid.uuid4()),
                "format": {"provider": "parquet", "options": {}},
                "schemaString": schema,
                "partitionColumns": [],
                "configuration": {},
            }
        },
        {
            "add": {
                "path": "part-0.parquet",
                "partitionValues": {},
                "size": parquet.stat().st_size,
                "modificationTime": 0,
                "dataChange": True,
            }
        },
    ]
    text = "\n".join(json.dumps(entry) for entry in log)
    for v in range(version + 1):
        (table / "_delta_log" / f"{v:020d}.json").write_text(text, encoding="utf-8")


def _row(symbol: str, day: str, values: Sequence[float | None]) -> str:
    cells = ["NULL" if v is None else f"{v}::DOUBLE" for v in values]
    return f"('{symbol}', DATE '{day}', {', '.join(cells)}, NULL::DOUBLE, 1, 'r')"


GOOD = (0.01, 0.2, 0.25, 0.3, 1.1, 0.28)


class FakeSource:
    """[쓰임] 가짜 champion 출처 — 조회 횟수, 읽기 횟수를 센다. ``down`` 이면 MLflow 가 꺼진 것."""

    def __init__(self) -> None:
        self.info = ChampionInfo(version="4", run_id=RUN_ID)
        self.down = False
        self.current_calls = 0
        self.loads: list[str] = []

    def current(self) -> ChampionInfo:
        self.current_calls += 1
        if self.down:
            raise StoreUnavailableError("MLflow 에서 champion 을 찾지 못했다 (시험)")
        return self.info

    def load(self, info: ChampionInfo) -> PredictFn:
        self.loads.append(info.version)
        offset = float(info.version)

        def predict(rows: Sequence[Sequence[float]]) -> Sequence[float]:
            return [row[FEATURE_COLUMNS.index("vol_20d")] + offset / 100 for row in rows]

        return predict


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def lake(tmp_path: Path) -> Path:
    _write_feature_table(
        tmp_path,
        [
            _row("005930", "2026-08-28", (0.5, 0.5, 0.5, 0.5, 0.5, 0.5)),
            _row("005930", "2026-08-31", GOOD),
            _row("000660", "2026-08-31", (0.02, None, 0.25, 0.3, 1.1, 0.28)),  # 특징이 비었다
        ],
        version=2,
    )
    return tmp_path


@pytest.fixture
def parts(lake: Path) -> tuple[FakeSource, Clock, ChampionPredictor]:
    source, clock = FakeSource(), Clock()
    return source, clock, ChampionPredictor(lake, source, refresh_seconds=60, clock=clock)


def _client(predictor: ChampionPredictor | UnavailableStore) -> TestClient:
    return TestClient(create_app(FakeDb(), FakeLake(), predictor))


def test_predict_returns_value_with_lineage(
    parts: tuple[FakeSource, Clock, ChampionPredictor],
) -> None:
    _, _, predictor = parts
    try:
        with _client(predictor) as client:
            response = client.get("/v1/predict/vol/005930")
            if response.status_code == 503 and "DuckDB" in response.text:
                pytest.skip(f"DuckDB delta 확장을 쓸 수 없다: {response.text}")
            assert response.status_code == 200
            assert response.json() == {
                "symbol": "005930",
                "as_of": "2026-08-31",  # 가장 최근 날
                "predicted_vol_20d": pytest.approx(0.25 + 0.04),
                "model_name": REGISTERED_MODEL_NAME,
                "model_version": "4",
                "mlflow_run_id": RUN_ID,
                "feature_version": 2,
            }
    finally:
        predictor.close()


def test_unknown_symbol_and_incomplete_latest_row_are_404(
    parts: tuple[FakeSource, Clock, ChampionPredictor],
) -> None:
    _, _, predictor = parts
    try:
        with _client(predictor) as client:
            probe = client.get("/v1/predict/vol/005930")
            if probe.status_code == 503:
                pytest.skip(f"DuckDB delta 확장을 쓸 수 없다: {probe.text}")
            assert client.get("/v1/predict/vol/999999").status_code == 404
            assert client.get("/v1/predict/vol/000660").status_code == 404  # 특징 하나가 null
            assert client.get("/v1/predict/vol/bad").status_code == 422
    finally:
        predictor.close()


def test_alias_is_rechecked_only_after_the_interval_and_a_new_version_is_loaded(
    parts: tuple[FakeSource, Clock, ChampionPredictor],
) -> None:
    source, clock, predictor = parts
    try:
        with _client(predictor) as client:
            if client.get("/v1/predict/vol/005930").status_code == 503:
                pytest.skip("DuckDB delta 확장을 쓸 수 없다")
            source.info = ChampionInfo(version="5", run_id="b" * 32)  # 승격
            clock.now += 59
            assert (
                client.get("/v1/predict/vol/005930").json()["model_version"] == "4"
            )  # 아직 간격 안
            assert source.current_calls == 1
            clock.now += 2
            body = client.get("/v1/predict/vol/005930").json()
            assert (body["model_version"], body["mlflow_run_id"]) == ("5", "b" * 32)
            assert body["predicted_vol_20d"] == pytest.approx(0.25 + 0.05)
            assert source.loads == ["4", "5"]
            clock.now += 61  # 별칭이 그대로면 다시 읽지 않는다
            client.get("/v1/predict/vol/005930")
            assert source.loads == ["4", "5"]
    finally:
        predictor.close()


def test_mlflow_down_makes_only_the_predict_route_503(
    parts: tuple[FakeSource, Clock, ChampionPredictor],
) -> None:
    source, clock, predictor = parts
    try:
        with _client(predictor) as client:
            if client.get("/v1/predict/vol/005930").status_code == 503:
                pytest.skip("DuckDB delta 확장을 쓸 수 없다")
            source.down = True
            clock.now += 61
            down = client.get("/v1/predict/vol/005930")
            assert down.status_code == 503  # 지난 모델을 계속 쓰지 않는다
            assert "champion" in down.json()["detail"]
            assert client.get("/v1/symbols").status_code == 200
            assert client.get("/v1/daily/005930").status_code == 200
            assert client.get("/v1/minutes/005930/2026-10-26").status_code == 200
            assert client.get("/v1/runs").status_code == 200
            assert client.get("/health").status_code == 200
    finally:
        predictor.close()


def test_missing_feature_table_is_503(tmp_path: Path) -> None:
    predictor = ChampionPredictor(tmp_path, FakeSource())
    with _client(predictor) as client:
        response = client.get("/v1/predict/vol/005930")
        assert response.status_code == 503
        assert "특징 표가 없다" in response.json()["detail"]
        assert client.get("/v1/symbols").status_code == 200


def test_without_a_predictor_only_the_predict_route_is_503() -> None:
    with TestClient(create_app(FakeDb(), FakeLake())) as client:
        assert client.get("/v1/predict/vol/005930").status_code == 503
        assert client.get("/v1/symbols").status_code == 200


def test_feature_columns_order_is_shared_with_training() -> None:
    """학습과 예측이 같은 열 순서 상수(mdp.ml.schema)를 쓴다 — 한쪽만 바뀌지 않는다."""
    assert FEATURE_COLUMNS == (
        "ret_1d",
        "vol_5d",
        "vol_20d",
        "vol_60d",
        "volume_ratio_20d",
        "market_vol_20d",
    )
