# 0013 — 조회 API는 FastAPI, 읽기 전용 · 계보를 싣는다

- 상태: 채택 · 2026-12-20
- 관련: [로드맵 E-1](../ROADMAP.md#de-확장-2026-12-20-계획) · [ADR 0003](0003-spark-writes-duckdb-reads.md) ·
  [ADR 0004](0004-postgres-small-tables.md) · [ADR 0006](0006-decimal.md) · [상태 화면](../STATUS_PAGE.md) ·
  [API 사용법](../API.md)

## 맥락

파이프라인이 만든 데이터를 꺼내 보는 길이 지금은 둘이다.

- 사람이 보는 **상태 화면**(HTML 한 장). 정해진 그림만 보여 준다.
- SQL을 아는 사람이 붙는 **PostgreSQL `gold_kr_daily`**(753 줄 복사본).

다른 프로그램이 "삼성전자 2026-03 일봉을 달라", "어제 파이프라인이 성공했나" 같은 것을 물을 **정해진 입구(계약)** 가
없다. 실무에서 데이터 엔지니어가 만든 데이터는 보통 API로 다른 팀 · 서비스에 나간다. 다음 단계(E-2)에서 ML 모델의
예측을 내줄 자리도 필요하다.

## 결정

**FastAPI로 읽기 전용 HTTP API `mdp.api`를 만든다.** 이 PC(127.0.0.1)에서만 연다.

### 내주는 것 (첫 판)

| 경로 | 읽는 곳 | 내용 |
|---|---|---|
| `GET /health` | PostgreSQL 연결 · 레이크 경로 | 살아 있나 · 무엇이 꺼져 있나 |
| `GET /v1/symbols` | `gold_kr_daily` | 조회할 수 있는 종목과 날짜 범위 |
| `GET /v1/daily/{symbol}?start=&end=` | PostgreSQL `gold_kr_daily` | 하루 봉 + 분봉 ↔ 일봉 대조 결과 |
| `GET /v1/minutes/{symbol}/{date}` | Delta `silver/kr_minute_bars` (DuckDB로 읽기) | 그날 1분봉 |
| `GET /v1/runs?job=&limit=` | PostgreSQL `pipeline_runs` | 작업별 최근 실행 · 상태 · 걸린 시간 |

E-2에서 `GET /v1/predict/...`를 더한다. 경로 앞에 `/v1`을 붙여, 응답 모양을 바꿀 때는 `/v2`를 새로 연다.

### 지키는 규칙

1. **읽기만 한다.** POST · PUT · DELETE가 없다. DB에도 SELECT만 되는 역할(`mdp_reader`)로 붙는다. API에 버그가
   있어도 데이터를 망가뜨릴 수 없게 하기 위해서다. 재처리 같은 '실행'은 Airflow의 몫이다(ADR 0008).
2. **어디서 읽나는 ADR 0003 · 0004를 그대로 따른다.** 작고 자주 보는 일봉과 실행 기록은 PostgreSQL에서 읽는다.
   큰 분봉은 원본인 Delta를 DuckDB로 읽는다. Spark는 API에 들어오지 않는다. import-linter에 "`mdp.api`는 쓰는
   쪽(`mdp.spark` · `bronze` · `silver` · `gold`)을 import하지 않는다" 규칙을 더해 CI가 지킨다.
3. **가격은 글자(문자열)로 내보낸다.** `Decimal`을 JSON 실수(이진 부동소수)로 바꾸면 소수 값이 정확히 담기지 않는다
   (예: `0.1 + 0.2`가 `0.30000000000000004`). ADR 0006에서 "정확히 같음"으로 맞대려고 decimal을 골랐으니, API에서도 깨지 않는다.
4. **응답에 계보를 싣는다.** 일봉 응답에 `gold_version`(복사한 Delta 버전)과 `loaded_run_id`(복사한 작업)를 넣는다.
   "이 숫자는 어느 실행이 만든 것인가"를 API만 보고 거꾸로 따라갈 수 있다.
5. **한 번에 돌려주는 양을 제한한다.** 일봉은 기간 상한을 두고, 분봉은 한 종목 · 하루로 묶는다(실제 하루 621 봉 —
   정규장 380 + 마감 동시호가 1 + 장 후 240, 아래 근거).
6. **부분 실패를 구분한다.** 없는 종목은 404, 잘못된 입력은 422, DB나 레이크가 꺼져 있으면 503을 돌려준다.
   상태 화면과 같은 생각으로, 일봉 DB가 꺼져도 분봉 경로는 산다.
7. **응답 모양은 Pydantic 모델로 정한다.** 그 모델에서 OpenAPI 문서(`/docs`)가 자동으로 나온다. 문서가 코드와 따로
   놀지 않는다.

### 돌리는 방법

- 선택 설치 묶음 `api`(fastapi · uvicorn · psycopg_pool)로 나눈다. 시험에 필요한 만큼(fastapi · psycopg_pool)만
  `dev`에 넣는다.
- 실행: 호스트에서 `python -m mdp.api` 또는 Compose 프로필 `api`(`127.0.0.1:58000`).
- DB 연결은 연결 풀(psycopg_pool)로 재사용한다. 경로 함수는 동기(`def`)로 둔다. 요청이 적고 psycopg가 동기라
  async로 바꿔 얻는 것이 없다. FastAPI는 동기 함수를 스레드 풀에서 돌린다.

## 다른 안

| 안 | 버린 이유 |
|---|---|
| 상태 화면 `--serve`(표준 라이브러리 `http.server`)에 JSON 경로를 덧붙이기 | 입력 검증 · 응답 모양 · 문서를 손으로 만들어야 한다. 다른 프로그램과 맺는 계약이 없다 |
| Flask | 검증 · OpenAPI 문서를 따로 붙여야 한다. FastAPI는 타입 표기 하나로 셋이 함께 나오고, 이 저장소는 이미 mypy로 타입을 검사한다 |
| PostgreSQL 없이 전부 Delta를 DuckDB로 | 일봉은 이미 조회용 복사본을 만들어 체크섬으로 증명하고 있다(ADR 0004). 작은 표의 키 조회는 PostgreSQL이 맞다 |
| 분봉도 PostgreSQL로 복사 | 원본이 둘이 된다. 전 종목으로 늘면 행 저장소가 크게 분다(ADR 0004에서 버린 안) |
| GraphQL | 경로가 다섯 개뿐이라 과하다 |
| 쓰기 API(재처리 실행 · 표 고치기) | 실행은 Airflow, 데이터 고치기는 재처리로 한다. API가 쓰기를 하면 Bronze 불변 원칙(ADR 0001)을 지키기 어렵다 |

## 치르는 값

- 의존성과 서비스가 하나씩 는다. 선택 설치 묶음과 Compose 프로필로 필요할 때만 켠다.
- 인증이 없다. 127.0.0.1에서만 열기 때문에 지금은 괜찮지만, k8s(E-3)나 밖으로 열 때는 인증을 먼저 붙여야 한다.
- 분봉은 요청마다 DuckDB가 Delta를 연다. 첫 요청이 느릴 수 있다. 잰 값은 아래 근거 — 호스트 첫 요청 0.2 초, 이후 약 0.03 초라 지금은
  캐시를 두지 않는다. 느려지면 그때 정한다. 미리 만들지 않는다.
- PostgreSQL 복사본은 하루 한 번 갱신된다(Airflow `serve` 단계). 일봉 API는 그 사이 최신이 아니다. 응답의
  `gold_version`으로 어느 시점 데이터인지 알 수 있다.

## 근거

2026-12-20, 이 PC에서 실제 데이터로 잰 값이다(PostgreSQL 17 Docker · 레이크 `silver/kr_minute_bars` 버전 3 ·
`gold_kr_daily` 753 줄 · 종목 3 개 × 251 일). API는 `mdp_reader` 역할로 붙었다. 다시 재는 법은 [API 사용법](../API.md#다시-재-보기).

- [x] **키 · DB 없이 도는 시험** — `tests/mdp/api`(가짜 읽는 쪽 주입 · `TestClient`). 경로마다 정상 · 404 · 422 · 503을 보고(`/health`는
  입력이 없어 정상 · 503만), DB가 꺼져도 분봉이 살고 레이크가 꺼져도 일봉이 사는지, 가격이 JSON 글자인지, 쓰기 메서드가 405인지,
  OpenAPI가 GET 다섯 개뿐인지도 본다. 닿지 않는 DB 주소로 실제 연결 풀을 써서 503이 되는지(주소 · 비밀번호가 응답에 안 새는지)와,
  손으로 만든 작은 Delta 표를 DuckDB로 읽는 시험도 키 없이 돈다. `MDP_TEST_PG_DSN`이 있으면 실제 PostgreSQL 시험이 더 돈다.
- [x] **일봉 체크섬** — 세 종목 전 기간 응답 753 줄을 `COLUMNS` 순서 · 같은 글자 모양으로 이어 붙인 SHA-256 = PostgreSQL이 직접 계산한
  값: `5b4d0f00e1c2d2b43c3afe9db74039be94a8e99c9c8ff352423e234cd4b1740d` 둘 다 같음. 응답의 `gold_version` · `loaded_run_id`도
  DB 값과 같음.
- [x] **분봉 대조** — (종목, 날) 753 개 모두를 API로 받아, 봉 수 · 거래량 합 · 종가 합을 DuckDB로 Delta를 직접 센 값과 맞댔다.
  어긋남 0, 봉 수 합계 298,736(API) = 298,736(직접). 하루는 621 봉(정규장 380 + 마감 동시호가 1 + 장 후 240).
- [x] **응답 시간** (호스트, 서버를 막 켠 뒤, 클라이언트 쪽 시간 · 밀리초):

  | 요청 | 첫 요청 | 같은 요청 30 회 중앙값 | 최댓값 | p95 |
  |---|---:|---:|---:|---:|
  | `/v1/daily/005930` 전 기간 (251 줄) | 34.4 | 6.6 | 22.5 | 8.0 |
  | `/v1/minutes/005930/2026-10-26` (621 봉) | 201.2 | 27.5 | 32.0 | 31.5 |
  | `/v1/minutes` 753 일 훑기 (날마다 다른 요청) | — | 25.9 | 50.0 | 29.5 |

  첫 요청은 서버를 켜고 3 초 뒤(연결 풀이 연결을 마친 뒤)의 첫 일봉 · 첫 분봉이다 — DuckDB가 연결을 만들고 delta 확장을 올리는
  비용이 분봉 첫 요청에 든다(확장은 이 PC에 이미 받아져 있었다 — **처음 받는 경우의 시간은 재지 않았다, 확인 필요**).
  Compose 컨테이너(`--profile api`)에서는 첫 분봉 요청이 3.7 초(`curl` 전체 시간 · 한 번 잼), 이후 5 회가 0.08 ~ 0.09 초였다(`curl` 프로세스 시간 포함,
  Windows 폴더 연결을 거침).
- [x] **import-linter** — 새 계약 `조회 API(api)는 쓰는 쪽(spark · bronze · silver · gold)을 import 하지 않는다` 포함 3 개 통과(KEPT).
  `mdp.api.store`에 `from mdp.gold import …`를 일부러 넣으면 BROKEN(`mdp.api.store -> mdp.gold.kr_stocks`), 쓰는 쪽이 아닌
  `from mdp.query import duck`를 넣어도 `mdp.query.duck -> mdp.spark.session` 간접 경로로 BROKEN. 둘 다 되돌린 뒤 통과.
- [x] **`mdp_reader` 거부** — 실제 DB에서 `mdp_reader`로 `SELECT`는 `gold_kr_daily` 753 줄 · `pipeline_runs`를 읽고,
  `INSERT`는 `ReadOnlySqlTransaction`(세션이 읽기 전용)으로 거부. 세션 읽기 전용을 끄고 다시 해도
  `InsufficientPrivilege: permission denied for table gold_kr_daily`로 거부(권한이 막는다). 준 적 없는 `run_artifacts`를
  읽는 것도 `InsufficientPrivilege`. 거부 뒤 `gold_kr_daily`는 753 줄 그대로.

## 설계와 달라진 점 (구현 뒤)

| 달라진 것 | 이유 |
|---|---|
| 일봉 · 실행 기록(`DbReader`)과 분봉(`LakeReader`)을 **따로** 주입한다 | 규칙 6(DB가 꺼져도 분봉 경로가 산다)을 구조로 만들려고. 환경 변수 `MDP_PG_DSN`이 없으면 DB 쪽만 503이고 분봉은 산다 |
| `mdp.query.duck`을 쓰지 않고 `mdp/api/lake.py`가 DuckDB 연결을 직접 만든다(약 10 줄 겹침) | `mdp.query.duck`이 `mdp.spark.session`을 import해서, import-linter가 간접 경로로 계약 위반을 잡았다. 규칙 2를 지키려면 겹침을 받아들이는 편이 낫다. 표 위치 규칙(`<lake>/silver/<표>`)은 같다 |
| 분봉을 읽을 때 Delta 최신 버전을 먼저 알아내 `version =>`로 고정해 읽고, 응답에 `silver_version`을 싣는다 | 읽는 사이 Spark가 새 버전을 써도 응답에 적힌 버전과 읽은 버전이 어긋나지 않게. 일봉의 `gold_version`과 짝을 맞추려는 계보다 |
| `/health`는 하나라도 꺼져 있으면 **503**(몸통은 같은 모양) | '꺼진 것을 이름으로 알려 준다'에 더해, 오케스트레이터(k8s E-3)가 상태 코드만 보고 판단할 수 있게 |
| 일봉 `start` · `end`는 선택. 기간 상한 1,100 일 · 결과 상한 1,000 줄, 넘으면 **422**(조용히 자르지 않음). 기간에 날이 없으면 200 · 빈 목록, 없는 종목은 404 | 부분 결과를 '전부'로 오해하지 않게(Fail-closed). 상한은 이름 있는 상수(`MAX_DAILY_*`) |
| 분봉 하루 크기: 설계의 '약 400 봉(추정)'을 **621 봉(측정)**으로 | 장 후 240 봉 + 마감 동시호가를 빠뜨린 추정이었다 |
| API 연결은 `default_transaction_read_only=on`도 켠다 | `mdp_reader`(권한)에 더한 두 번째 자물쇠 — 실수로 관리자 주소를 줘도 쓰지 못한다. 풀은 `open(wait=False)`로 열어, 켤 때 DB가 꺼져 있어도 앱이 뜬다 |
| 마이그레이션 `008`의 비밀번호는 `mdp.runlog.migrate`가 환경 변수 `MDP_API_PG_PASSWORD`를 트랜잭션 안 세션 설정으로 넘겨 받는다(없으면 시연용 기본값) | SQL 파일은 환경 변수를 읽지 못한다. 파일 내용(체크섬)은 그대로고 비밀번호는 파일 · 기록 표에 남지 않는다. `migrate.py`를 4 줄 고쳤다 |
| `docker/api/Dockerfile` · `scripts/verify_api.py`를 더했다 | Compose 서비스에 가벼운 이미지가 필요했고(Spark 없이), 근거 숫자를 누구나 다시 재 볼 수 있게 |
| 실행 기록 응답에 `params`(인자 원문)는 싣지 않고 `params_sha256`만 | 인자에 무엇이 들어 있을지 API가 보장할 수 없다 |

## 확인하지 못한 것

- DuckDB delta 확장을 **처음 받을 때**의 시간(이 PC에는 이미 받아져 있었다). 인터넷이 없는 곳에서는 분봉 경로가 503이 된다.
- 동시 요청이 여럿일 때의 처리량 · 지연(요청을 하나씩 보냈다).
- GitHub Actions에서 실제로 돌려 본 것은 없다(사용 시간 절약 — PR을 열기 전). 대신 `bash scripts/ci_local.sh`(Docker `python:3.11-slim`, `dev`만 설치)로
  ruff · format · mypy · lint-imports(3 개 통과) · pytest 모두 통과했다.
