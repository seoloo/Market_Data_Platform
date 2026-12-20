# 조회 API

> 파이프라인이 만든 일봉, 분봉, 실행 기록을 **HTTP 로 읽기만** 내준다. 다른 프로그램이 붙는 정해진 입구(계약)다.
> 코드: [`src/mdp/api/`](../src/mdp/api), 설계: [ADR 0013](adr/0013-fastapi-read-api.md)

이 PC(127.0.0.1)에서만 열린다. **인증이 없다** — 밖으로 열거나 k8s(E-3)에 올리기 전에 인증을 먼저 붙인다.

## 돌려 보기

```bash
pip install -e ".[lake,api]"               # fastapi, uvicorn, 연결 풀 + psycopg, duckdb
docker compose --profile db up -d          # 일봉, 실행 기록은 PostgreSQL 에서 읽는다 (꺼도 분봉은 나온다)
```

읽기 전용 역할 `mdp_reader`는 마이그레이션 `008`이 만든다. `python -m mdp.serve.kr_daily`(또는 Airflow 매일 DAG의 `serve` 단계)가
마이그레이션을 적용할 때 함께 생긴다. 비밀번호는 환경 변수 `MDP_API_PG_PASSWORD`, 없으면 시연용 기본값(`MDP_PG_PASSWORD` 방식과 같다).

```bash
export MDP_LAKE_ROOT=<레이크 폴더>                                          # 기본 <저장소>/data/lake
export MDP_PG_DSN=postgresql://mdp_reader:mdp_reader_local_only@127.0.0.1:56432/mdp
python -m mdp.api                                                           # http://127.0.0.1:58000
```

- 화면에서 바로 써 보기: <http://127.0.0.1:58000/docs> (OpenAPI — 응답 모양 Pydantic 모델에서 자동으로 나온다).
- Docker: `docker compose --profile db --profile api up -d --build` — 같은 주소(`127.0.0.1:58000`). 레이크는 읽기 전용으로 붙는다.
- `MDP_PG_DSN`이 없거나 DB가 꺼져 있어도 앱은 뜬다 — 일봉, 실행 기록 경로만 503이고 분봉 경로는 산다.
- 호스트, 포트는 `--host`, `--port` 또는 `MDP_API_HOST`, `MDP_API_PORT`.

## 경로

모두 `GET`이다. POST, PUT, DELETE는 없다(405). 경로 앞의 `/v1`은 응답 모양을 바꿀 때 `/v2`를 새로 열기 위한 것이다.

| 경로 | 읽는 곳 | 내용 | 입력 |
|---|---|---|---|
| `/health` | PostgreSQL, 레이크 | 무엇이 살아 있나. 하나라도 꺼져 있으면 503(몸통은 같다) | — |
| `/v1/symbols` | `gold_kr_daily` | 조회할 수 있는 종목과 일봉 날짜 범위, 날 수 | — |
| `/v1/daily/{symbol}` | `gold_kr_daily` | 하루 봉 + 분봉 ↔ 일봉 대조 결과, **계보** `gold_version`, `loaded_run_id` | `start`, `end` (선택, `YYYY-MM-DD`, 포함) |
| `/v1/minutes/{symbol}/{date}` | Delta `silver/kr_minute_bars` (DuckDB) | 그날 1분봉 전부, `silver_version` | — |
| `/v1/runs` | `pipeline_runs` | 최근 실행(시작 시각 내림차순). 인자 원문은 싣지 않고 `params_sha256`만 | `job`(선택), `limit`(1 ~ 100, 기본 20) |
| `/v1/predict/vol/{symbol}` | Delta `gold/kr_vol_features`(DuckDB), MLflow 별칭 `champion` | 향후 20 거래일 실현 변동성(연율) 예측, **계보** `model_version`, `mlflow_run_id`, `feature_version` ([ML](ML.md)) | — |

`symbol`은 6 자리(숫자, 영대문자, 예: `005930`).

### 상태 코드

| 코드 | 언제 |
|---|---|
| 200 | 정상. 일봉 기간 안에 날이 없으면 200, 빈 목록(종목은 있다) |
| 404 | 없는 종목(일봉), 그날 분봉 없음(휴장일, 종목 없음), 없는 `job` |
| 422 | 종목 코드, 날짜, `limit`, `job` 모양이 틀림, `start`가 `end`보다 늦음, 기간이 1,100 일 초과, 결과가 1,000 줄 초과(자르지 않고 거절 — 기간을 좁힌다) |
| 503 | PostgreSQL, 레이크를 읽을 수 없음. 예측 경로는 MLflow, 특징 표를 읽을 수 없을 때(이 경로만 503, 나머지는 그대로). `detail`에 종류만 적는다(주소, 비밀번호는 싣지 않는다) |

### 가격은 JSON 문자열이다

`"m_close": "212500.00"` — 숫자가 아니다. JSON 실수는 소수 값을 정확히 담지 못하고(`0.1 + 0.2 = 0.30000000000000004`), 이 저장소는
엔진끼리 '정확히 같음'을 글자 해시로 맞댄다([ADR 0006](adr/0006-decimal.md)). 끝 0도 그대로 남는다(칸이 `numeric(18,2)`).
받는 쪽은 `Decimal`로 읽는다. 수량(`volume` 등)은 정수다.

## 응답 예시 (실제 레이크, 2026-12-20)

`GET /v1/symbols`

```json
{"count": 3, "symbols": [
  {"symbol": "000660", "first_date": "2025-10-16", "last_date": "2026-10-26", "days": 251},
  {"symbol": "005930", "first_date": "2025-10-16", "last_date": "2026-10-26", "days": 251},
  {"symbol": "069500", "first_date": "2025-10-16", "last_date": "2026-10-26", "days": 251}]}
```

`GET /v1/daily/005930?start=2025-10-16&end=2025-10-16` — 일봉이 없는 날은 `raw_*`, `adjusted_*`, `volume_gap`이 `null`(`result`가 `no_daily`).

```json
{"symbol": "005930", "start": "2025-10-16", "end": "2025-10-16", "count": 1,
 "gold_version": 3, "loaded_run_id": "00e76dc3-0d89-4576-a762-badb156eaf4c",
 "bars": [{"trade_date": "2025-10-16",
   "m_open": "95300.00", "m_high": "97700.00", "m_low": "95000.00", "m_close": "97700.00",
   "has_closing_bar": true, "m_volume": 26443680, "m_after_hours_volume": 0,
   "raw_open": "95300.00", "raw_high": "97700.00", "raw_low": "95000.00", "raw_close": "97700.00",
   "raw_volume": 28141060,
   "adjusted_open": "95300.00", "adjusted_high": "97700.00", "adjusted_low": "95000.00",
   "adjusted_close": "97700.00", "adjusted_volume": 28141060,
   "result": "match_raw", "volume_gap": 1697380}]}
```

`loaded_run_id`는 `/v1/runs`의 `run_id`와 같다 — "이 숫자는 어느 실행이 만든 것인가"를 거꾸로 따라간다:
`GET /v1/runs?job=serve.kr_daily&limit=1`로 그 복사 작업의 시각, 걸린 시간, 코드 버전을 본다.

`GET /v1/minutes/005930/2026-10-26` — 하루 621 봉(정규장 380 + 마감 동시호가 1 + 장 후 240). 앞 두 봉만:

```json
{"symbol": "005930", "trade_date": "2026-10-26", "count": 621, "volume_total": 11323573,
 "silver_version": 3, "bars": [
  {"bar_time": "090000", "minute_of_day": 540, "session": "regular", "open": "213500.00",
   "high": "214000.00", "low": "212000.00", "close": "212500.00", "volume": 524667,
   "cum_value": "111982715250"},
  {"bar_time": "090100", "minute_of_day": 541, "session": "regular", "open": "212500.00",
   "high": "214000.00", "low": "212000.00", "close": "213000.00", "volume": 135266,
   "cum_value": "140767309750"}]}
```

`GET /v1/runs?job=serve.kr_daily&limit=1`

```json
{"count": 1, "runs": [{"run_id": "00e76dc3-0d89-4576-a762-badb156eaf4c", "job": "serve.kr_daily",
  "status": "succeeded", "started_at": "2026-12-19T00:40:35.891943Z",
  "finished_at": "2026-12-19T00:40:38.465573Z", "seconds": 2.57363, "code_version": "unknown",
  "params_sha256": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a", "error": null}]}
```

오류: `GET /v1/daily/999999` → 404 `{"detail": "일봉이 없는 종목이다: 999999"}`,
`GET /v1/daily/005930?start=2026-10-27&end=2026-10-23` → 422 `{"detail": "start 가 end 보다 늦다"}`.

## 왜 이렇게 만들었나

- **읽기만** — 접속 역할 `mdp_reader`는 `gold_kr_daily`, `pipeline_runs`만 `SELECT`할 수 있고, 연결마다 읽기 전용 세션도 켠다. API에 버그가 있어도
  데이터를 망가뜨릴 수 없다. 재처리 같은 '실행'은 Airflow의 몫이다.
- **어디서 읽나는 ADR 0003, 0004 그대로** — 작고 자주 보는 일봉, 실행 기록은 PostgreSQL, 큰 분봉은 원본인 Delta를 DuckDB로.
  Spark는 들어오지 않는다. import-linter가 `mdp.api`의 `mdp.spark`, `bronze`, `silver`, `gold` import를(다른 모듈을 거친 것까지) 막는다.
- **읽는 쪽을 주입한다** — 경로는 PostgreSQL, DuckDB를 모르고 약속(`DbReader`, `LakeReader`)만 안다. 시험은 키, DB 없이 가짜를 끼운다.
  일봉 DB와 분봉 레이크를 따로 주입하므로 한쪽이 꺼져도 다른 쪽 경로는 산다.
- **동기 `def` + 연결 풀** — 요청이 적고 psycopg, DuckDB가 동기라 async로 얻는 것이 없다. 풀(`psycopg_pool`)로 연결을 재사용한다.
- **오류를 가른다** — 없음(404), 잘못된 입력(422), 꺼져 있음(503). 상한을 넘는 요청은 조용히 자르지 않고 거절한다.

## 다시 재 보기

```bash
python -m mdp.api &                                        # 막 켠 서버여야 '첫 요청'이 따로 잡힌다
MDP_PG_DSN=<관리자 주소> MDP_LAKE_ROOT=<레이크 폴더> python -m scripts.verify_api
```

[`scripts/verify_api.py`](../scripts/verify_api.py)가 일봉 전 기간 SHA-256을 PostgreSQL 직접 계산과, 분봉 753 일의 봉 수, 거래량 합, 종가 합을
DuckDB 직접 계산과 맞대고 응답 시간을 JSON으로 낸다(어긋나면 종료 코드 1). 2026-12-20 결과는 [ADR 0013 근거](adr/0013-fastapi-read-api.md#근거).

## 한계

- 인증 없음, 127.0.0.1 전용. 속도 제한 없음.
- 일봉은 PostgreSQL 복사본이라 하루 한 번 갱신된다(Airflow `serve` 단계). 응답의 `gold_version`으로 어느 시점인지 안다.
- 분봉은 요청마다 DuckDB가 Delta를 읽는다(호스트 중앙값 약 27 ms). 처음 한 번은 DuckDB delta 확장을 올리느라 더 걸리고, 확장을 처음 받을 때는
  인터넷이 필요하다(그 시간은 **확인 필요**).
- 동시 요청이 많을 때의 처리량은 재지 않았다(**확인 필요**).

## 시험

[`tests/mdp/api/`](../tests/mdp/api) — `test_routes.py`(가짜 읽는 쪽, 경로마다 정상, 404, 422, 503, 글자 가격, 상한, 읽기만, OpenAPI),
`test_readers.py`(손으로 만든 작은 Delta 표, 닿지 않는 DB 주소, `MDP_TEST_PG_DSN`이 있으면 실제 PostgreSQL).
