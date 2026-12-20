"""변동성 예측 API 를 실제 데이터로 재 본다 — ADR 0014 '근거' 의 계보, 값 대조.

사용 (MLflow 서버와 API 가 켜져 있을 때)::

    python -m mdp.api &                                   # 127.0.0.1:58000, MDP_MLFLOW_URI 필요
    MDP_LAKE_ROOT=<레이크> MDP_MLFLOW_URI=http://127.0.0.1:58050 python -m scripts.verify_predict

하는 일 (읽기만 한다):

1. API 응답의 ``model_version``, ``mlflow_run_id``, ``feature_version`` 이 MLflow 의 별칭
   ``champion`` 과 그 실행의 태그(``feature_version``)와 같은지.
2. 응답의 ``predicted_vol_20d`` 가 API 를 거치지 않고 DuckDB 로 읽은 특징 행에 같은 모델을
   직접 적용한 값과 같은지, ``as_of`` 가 그 종목의 가장 최근 날인지.
3. 응답 시간(첫 요청, 같은 요청 반복의 중앙값, 최댓값).
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time

import duckdb
import httpx
import mlflow.sklearn
from mlflow import MlflowClient

from mdp.ml.data import feature_table_dir, lake_root
from mdp.ml.schema import CHAMPION_ALIAS, FEATURE_COLUMNS, REGISTERED_MODEL_NAME

REPEATS = 30


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.verify_predict")
    parser.add_argument("--api", default="http://127.0.0.1:58000")
    parser.add_argument(
        "--mlflow", default=os.environ.get("MDP_MLFLOW_URI", "http://127.0.0.1:58050")
    )
    parser.add_argument("--symbols", default="005930,000660,035420,000020")
    args = parser.parse_args()

    client = MlflowClient(args.mlflow)
    mlflow.set_tracking_uri(args.mlflow)
    champion = client.get_model_version_by_alias(REGISTERED_MODEL_NAME, CHAMPION_ALIAS)
    run_feature_version = int(client.get_run(champion.run_id).data.tags["feature_version"])
    model = mlflow.sklearn.load_model(f"models:/{REGISTERED_MODEL_NAME}/{champion.version}")
    print(
        f"champion v{champion.version}, 실행 {champion.run_id},"
        f" 학습 때 특징 버전 {run_feature_version}"
    )

    table = feature_table_dir(lake_root()).as_posix()
    con = duckdb.connect()
    con.execute("INSTALL delta")
    con.execute("LOAD delta")
    ok = True
    http = httpx.Client(timeout=30)  # 연결을 재사용한다 — 요청마다 새로 맺는 시간을 재지 않게
    for symbol in args.symbols.split(","):
        started = time.perf_counter()
        response = http.get(f"{args.api}/v1/predict/vol/{symbol}")
        first_ms = (time.perf_counter() - started) * 1000
        row = con.execute(
            f"SELECT trade_date, {', '.join(FEATURE_COLUMNS)} FROM delta_scan('{table}', version =>"
            f" {run_feature_version}) WHERE symbol = ? ORDER BY trade_date DESC LIMIT 1",
            [symbol],
        ).fetchone()
        if response.status_code != 200:
            print(f"{symbol}: HTTP {response.status_code} {response.text}")
            ok = ok and row is not None and any(v is None for v in row[1:])
            continue
        body = response.json()
        direct = float(model.predict([list(row[1:])])[0])
        lineage_ok = (
            body["model_version"] == champion.version
            and body["mlflow_run_id"] == champion.run_id
            and body["feature_version"] == run_feature_version
        )
        value_ok = (
            body["as_of"] == row[0].isoformat() and abs(body["predicted_vol_20d"] - direct) < 1e-12
        )
        timings = []
        for _ in range(REPEATS):
            t0 = time.perf_counter()
            http.get(f"{args.api}/v1/predict/vol/{symbol}")
            timings.append((time.perf_counter() - t0) * 1000)
        print(
            f"{symbol}: as_of {body['as_of']} 예측 {body['predicted_vol_20d']:.6f}"
            f" 직접 {direct:.6f}"
            f" 계보 {'같음' if lineage_ok else '다름'} 값 {'같음' if value_ok else '다름'}"
            f" | 첫 {first_ms:.0f} ms, 중앙값 {statistics.median(timings):.0f} ms,"
            f" 최댓값 {max(timings):.0f} ms"
        )
        ok = ok and lineage_ok and value_ok
    print("일치" if ok else "불일치")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
