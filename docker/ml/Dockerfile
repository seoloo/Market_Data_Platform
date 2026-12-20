# 변동성 예측 학습, MLflow 서버 이미지 (E-2, ADR 0014). docker-compose.yml 프로필 ml 이 만든다.
#
# 같은 이미지를 둘이 쓴다: MLflow 서버(`mlflow server`)와 학습(`python -m mdp.ml.train`, Airflow 주간 DAG 의
# DockerOperator). Airflow 이미지에는 scikit-learn, mlflow 를 넣지 않는다(ADR 0008).
# 우리 코드(/app/src)는 compose, DAG 가 읽기 전용으로 연결한다.
# 버전 고정: mlflow 3.18.2 (등록 모델 별칭 set_registered_model_alias 는 2.3 부터, 2026-12-20 이 버전에서 확인),
#            scikit-learn 1.10.0, DuckDB 2.0.0(조회 API 와 같은 버전). 모델 파일은 이 버전의 scikit-learn 으로
#            읽어야 한다 — 조회 API 이미지도 같은 버전을 쓴다.
# DuckDB delta 확장은 이미지를 만들 때 받아 둔다(학습 때 네트워크 없이 Delta 를 읽게).

FROM python:3.12-slim

RUN pip install --no-cache-dir \
    "mlflow==3.18.2" "scikit-learn==1.10.0" "numpy>=2.0" \
    "duckdb==2.0.0" "psycopg[binary]==3.3.6" "psycopg2-binary>=2.9"

RUN python -c "import duckdb; c = duckdb.connect(); c.execute('INSTALL delta')"

ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1 MLFLOW_DISABLE_AGENT_HINT=1 \
    GIT_PYTHON_REFRESH=quiet
WORKDIR /app
CMD ["python", "-m", "mdp.ml.train"]
