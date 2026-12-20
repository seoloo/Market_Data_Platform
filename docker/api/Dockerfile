# 조회 API 실행 이미지 (E-1, ADR 0013). docker-compose.yml 프로필 api 가 만든다.
#
# 가벼운 파이썬 이미지에 읽기에 필요한 것만 — FastAPI · uvicorn · 연결 풀 · psycopg · DuckDB.
# Spark · pyspark 는 넣지 않는다(조회 API 는 쓰는 쪽을 쓰지 않는다 — ADR 0013 규칙 2).
# 우리 코드(/app/src)는 compose 가 읽기 전용으로 연결한다.
# DuckDB delta 확장은 처음 분봉을 읽을 때 DuckDB 공식 저장소에서 한 번 받는다(네트워크 필요).

FROM python:3.12-slim

RUN pip install --no-cache-dir \
    "fastapi==0.168.3" "uvicorn==0.58.0" "psycopg_pool==3.3.4" \
    "psycopg[binary]==3.3.6" "duckdb==2.0.0" "httpx>=0.27"

ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1
WORKDIR /app
CMD ["python", "-m", "mdp.api"]
