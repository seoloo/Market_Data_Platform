# 코드 지도 (2026-12-19)

> 처음 보는 사람이 "무엇이, 어디에, 언제 도는지" 찾는 지도. 본체는 **`src/mdp/` — 국내 주식 데이터
> 파이프라인** 하나다. 옛 연구 코드, 코인 원천은 2026-12-19 사용자 결정으로 뺐다
> (git 이력에만 있다).
>
> 파일을 열면 맨 위에 **언제 실행, 읽고 쓰는 것**, 함수마다 `[쓰임]`(하는 일), `[이유]`(왜 이렇게)가 있다.

## 흐름

```text
한국투자증권 (시세 조회만) ─▶ kis 접속 창구 ─▶ bronze (kis, imported) ─▶ silver ─▶ gold ─▶ serve (PostgreSQL)
                                                                         │         │
                                                       query (DuckDB 검산), bench, reprocess, ui (상태 화면)
실시간 체결 웹소켓 ─▶ stream.kis_produce ─▶ Kafka 원문 토픽 ─▶ stream.kis_bars (스트림 1분봉) ─▶ reconcile.kis_daily
Airflow DAG mdp_kr_daily ─▶ 위 명령을 차례로 (orchestrate 가 날짜, Spark 컨테이너 경로를 정함)
sample ─▶ 키 없는 합성 시장, 가짜 원천으로 위 전체를 한 번에 + 정답지와 맞추기
```

| 폴더 | 하는 일 | 어디서 도나 | 기록 |
|---|---|---|---|
| `kis/` | 접속 창구 — 허용한 시세 조회만, 토큰 캐시, 요청 간격, 다시 시도, 이어 받기 (`client`), 실시간 체결 글자 읽기, 구독 (`realtime`) | 호스트, Airflow | [KIS](KIS.md), [KIS_STREAM](KIS_STREAM.md) |
| `bronze/` | 응답 그대로 받기, 받을 때 SHA-256, 체크섬 목록 (`kis`), 받아 둔 자료 들여오기 (`imported`), 공용 쓰기, 대조 (`common`) | 호스트, Airflow | [KIS](KIS.md) |
| `silver/` | `kr_stocks` — 달력, 일봉, 분봉 정제, 격리, 장 구간, 빈 구간, 날 감사, `kr_universe` — 상장 이력, 폐지 종목 포함 가격 | Spark 컨테이너 | [KR_SILVER_GOLD](KR_SILVER_GOLD.md), [KR_UNIVERSE](KR_UNIVERSE.md) |
| `gold/` | `kr_stocks` — 분봉 ↔ 일봉 대조, 수정주가 사건, `kr_universe` — 생존 편향, 두 출처 대조, `kr_vol_features` — 변동성 예측 특징 표(E-2) | Spark 컨테이너 | 〃 |
| `serve/` | Gold 하루 봉 → PostgreSQL 한 트랜잭션 복사, 양쪽 SHA-256 | 호스트 (DuckDB) | [KR_SILVER_GOLD](KR_SILVER_GOLD.md) |
| `query/` | Delta 표를 Spark 없이 SQL 로 (`duck`, `sql`), 국내 주식 검산 (`check_kr`) | 호스트 (DuckDB) | 〃 |
| `bench/` | 같은 과제(생존 편향)를 DuckDB, Spark 로 | 호스트 + 컨테이너 | [BENCHMARK](BENCHMARK.md) |
| `reprocess/` | 규칙 바꿔 다시 만들기, Delta 버전 비교, 되돌리기 | 호스트 + 컨테이너 | [REPROCESSING](REPROCESSING.md) |
| `stream/` | 웹소켓 → 원문 토픽 (`kis_produce`), 스트림 1분봉, 장 마감 확정 (`kis_bars`), Kafka 도우미 (`kafka`) | 컨테이너 | [KIS_STREAM](KIS_STREAM.md) |
| `reconcile/` | 장 마감 뒤 스트림 봉 ↔ 분봉 조회 대사, 누적 거래량으로 놓친 체결 가르기 (`kis_daily`) | Spark 컨테이너 | 〃 |
| `orchestrate/` | Airflow 가 돌릴 날 (`window`), Spark 컨테이너에 붙일 호스트 경로 (`mounts`) | Airflow | [AIRFLOW](AIRFLOW.md) |
| `sample/` | 합성 시장, 가짜 원천, Bronze 만들기, 체결 재생, 정답 맞추기, 시연기 | 호스트 → 컨테이너 | [SAMPLE](SAMPLE.md) |
| `ui/` | 상태 화면 — 레이크, 실행 기록, 대사를 HTML 한 장으로 (읽기만) | 호스트, Airflow | [STATUS_PAGE](STATUS_PAGE.md) |
| `api/` | 조회 API (E-1) — FastAPI 읽기 전용: 일봉, 분봉, 실행 기록, 변동성 예측 (`app` 경로, `schemas` 응답 모양, `store` 읽는 쪽 약속, `pg` PostgreSQL, `lake` DuckDB+Delta, `predict` 특징 표 + 별칭 champion 모델) | 호스트, 컨테이너(프로필 `api`) | [API](API.md), [ADR 0013](adr/0013-fastapi-read-api.md) |
| `ml/` | 변동성 예측 학습 (E-2) — 특징 표 읽기 `data`, 날짜 분할 `split`, 기준 모델 `baselines`, 지표 `metrics`, 학습, 평가 `fit`, 승격 판정 `promote`, MLflow `tracking`, 명령 `train`, 학습 건너뛰기 `version`, 열 이름 상수 `schema` | 컨테이너(이미지 `mdp-ml`), 호스트 | [ML](ML.md), [ADR 0014](adr/0014-ml-vol-forecast-mlflow.md) |
| `bi/` | Tableau 대시보드 (E-5) — 집계 CSV 내보내기와 정답지 대조 `tableau_export`, 계산 필드 식 `formulas`, 변동성 평가 집계 `vol_eval`, 통합 문서 생성 `workbook`, 업로드용 `.twbx` 묶기 `package` | 호스트(생존 편향, 품질), 컨테이너 `tableau-export`(변동성 평가 포함) | [Tableau](../tableau/README.md), [ADR 0015](adr/0015-tableau-dashboards-aggregates-only.md) |
| `runlog/` | 실행 기록(PostgreSQL), 마이그레이션 SQL (체크섬으로 지킴) | 어디서나 | — |
| `spark/` | Delta 를 켠 로컬 Spark 세션, 표 경로 (`session`), 호스트에서 Spark 명령 돌리기 (`docker`) | 컨테이너, 호스트 | — |

층 경계(import-linter 계약, `pyproject.toml`): 접속 창구 `kis` 는 레이크 층을 import 하지 않는다. 읽는 층
(`query`, `ui`, `serve`)은 Spark 로 쓰는 층(`silver`, `gold`, `stream`, `reconcile`)을 import 하지 않는다.
조회 API `api` 는 더 엄격하다 — `spark`, `bronze`, `silver`, `gold` 를 (다른 모듈을 거쳐서도) import 하지 않고, 학습 `ml` 도
import 하지 않는다(열 이름 상수 `ml.schema` 만 예외). 학습 `ml` 은 `spark`, `bronze`, `silver`, `gold` 를 import 하지 않는다. Tableau `bi` 는 `spark`, `bronze`, `silver`, `gold`, `stream`, `reconcile`, `kis`, `api` 를 import 하지 않는다(Gold 는 DuckDB 로 읽는다).

## 그 밖

| 위치 | 무엇 |
|---|---|
| [`docker-compose.yml`](../docker-compose.yml) | 프로필 `db`(PostgreSQL), `spark`, `stream`(Kafka, 실시간 받기), `airflow`, `api`(조회 API), `ml`(MLflow 서버, 학습, Tableau 내보내기 `tableau-export`) |
| [`docker/spark`](../docker/spark/Dockerfile), [`docker/airflow`](../docker/airflow/Dockerfile), [`docker/api`](../docker/api/Dockerfile), [`docker/ml`](../docker/ml/Dockerfile) | Spark 4.0.1 + Delta 4.0.1 이미지, Airflow 3.1.7 이미지, 조회 API 이미지(Spark 없음), MLflow 서버, 학습 이미지 |
| [`airflow/dags/mdp_kr_daily.py`](../airflow/dags/mdp_kr_daily.py), [`mdp_ml_weekly.py`](../airflow/dags/mdp_ml_weekly.py) | 국내 주식 매일 DAG (평일 20:30), 변동성 예측 주간 학습 DAG (토요일 06:00) |
| [`manifests/bronze/`](../manifests/bronze) | 받은 원천 파일의 체크섬 목록 (데이터 대신 커밋) |
| `tests/mdp/`, `tests/mdp/spark/` | 호스트 시험, Spark 컨테이너 시험 |
| [`scripts/ci_local.sh`](../scripts/ci_local.sh), [`scripts/handoff.py`](../scripts/handoff.py), [`scripts/verify_api.py`](../scripts/verify_api.py), [`verify_vol_features.py`](../scripts/verify_vol_features.py), [`verify_predict.py`](../scripts/verify_predict.py) | CI 와 같은 조건으로 검사, 새 세션 인계 요약, 조회 API, 특징 표, 예측 API 를 실제 데이터로 재 보기 |

왜 이렇게 짰는지는 [설계 결정](adr/README.md).
