# 조회 API 실행 이미지 (E-1, ADR 0013). docker-compose.yml 프로필 api 가 만든다.
#
# 가벼운 파이썬 이미지에 읽기에 필요한 것만 — FastAPI, uvicorn, 연결 풀, psycopg, DuckDB.
# Spark, pyspark 는 넣지 않는다(조회 API 는 쓰는 쪽을 쓰지 않는다 — ADR 0013 규칙 2).
# 우리 코드(/app/src)는 compose 가 읽기 전용으로 연결한다.
# 변동성 예측 경로(E-2, ADR 0014)는 MLflow 에서 모델을 내려받아 적용한다 — 읽기만 하는 mlflow-skinny 와
# 모델을 학습한 것과 같은 버전의 scikit-learn, 모델 읽기가 쓰는 pandas, skops 가 필요하다(docker/ml/Dockerfile 과 맞춘다). 학습 코드는 넣지 않는다.
# DuckDB delta 확장은 처음 분봉을 읽을 때 DuckDB 공식 저장소에서 한 번 받는다(네트워크 필요).

FROM python:3.12-slim

RUN pip install --no-cache-dir \
    "fastapi==0.168.3" "uvicorn==0.58.0" "psycopg_pool==3.3.4" \
    "psycopg[binary]==3.3.6" "duckdb==2.0.0" "httpx>=0.27" \
    "mlflow-skinny==3.18.2" "scikit-learn==1.10.0" "pandas>=2.2" "skops==0.16.0"

ENV MLFLOW_DISABLE_AGENT_HINT=1 GIT_PYTHON_REFRESH=quiet

ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1
WORKDIR /app
CMD ["python", "-m", "mdp.api"]
