# Airflow 로 묶기 — 국내 주식 매일 흐름 (K-6)

> 2026-12-19, 손으로 차례대로 치던 명령(받기 3, Silver, 검산, Gold, 대사, 복사, 상태 화면)을 DAG
> 하나로 묶었다. 이미 받아 둔 날(2026-10-26)로 DAG 를 끝까지 돌려 **작업 모두 성공(2 분 6 초)**, 만든 표가
> 손으로 만든 결과와 **8 개 표 모두 행 단위로 같음**을 확인했다.
> 코드: [`airflow/dags/mdp_kr_daily.py`](../airflow/dags/mdp_kr_daily.py),
> [`src/mdp/orchestrate/`](../src/mdp/orchestrate)

## 왜 필요한가

명령마다 멱등이고 실행 기록도 남지만, **순서, 실패 시 멈춤, 다시 시도, 매일 자동 실행**은 사람이 기억해야
했다. 예를 들어 검산이 실패했는데 Gold 를 만들면 틀린 Silver 로 하루 봉이 만들어진다. Airflow 는 이 '사람의
기억' 을 코드(DAG)로 옮긴다.

## DAG

```text
bronze_holiday ─┐
bronze_daily   ─┼─▶ silver ─▶ check_silver ─▶ gold ─▶ check_gold ─┬─▶ want_reconcile ─▶ reconcile ─┐
bronze_minute  ─┘   (Spark)     (DuckDB)     (Spark)   (DuckDB)   └─▶ serve ───────────────────────┴─▶ report
                                                (want_reconcile 뒤: stream ─▶ reconcile)
```

| 작업 | 어디서 | 명령 |
|---|---|---|
| `bronze_holiday`, `bronze_daily`, `bronze_minute` | Airflow 컨테이너 | `python -m mdp.bronze.kis --kind … --start D --end D --require-all` |
| `silver` | Spark 컨테이너 (DockerOperator) | `python -m mdp.silver.kr_stocks` |
| `check_silver` | Airflow 컨테이너 | `python -m mdp.query.check_kr --layer silver` — 실패하면 Gold 를 만들지 않음 |
| `gold` | Spark 컨테이너 | `python -m mdp.gold.kr_stocks` |
| `check_gold` | Airflow 컨테이너 | `python -m mdp.query.check_kr --layer gold` — 실패하면 대사, 복사로 가지 않음 |
| `want_reconcile` → `stream` | Spark, compose 네트워크 | `python -m mdp.stream.kis_bars --trigger available-now --finalize-date D` |
| `reconcile` | Spark 컨테이너 | `python -m mdp.reconcile.kis_daily --date D` (스트림 봉 ↔ 배치 분봉) |
| `serve` | Airflow 컨테이너 | `python -m mdp.serve.kr_daily` (PostgreSQL 복사, 체크섬) |
| `report` | Airflow 컨테이너 | `python -m mdp.ui.report` ([상태 화면](STATUS_PAGE.md)) |

- **평소와 같은 명령을 부른다.** Airflow 전용 처리 코드는 없다. Airflow 는 순서, 다시 시도, 기록만 맡고,
  계산은 이미 시험한 명령이 한다. 그래서 DAG 로 만든 표와 손으로 만든 표가 같은 코드에서 나온다.
- **다시 시도가 안전한 이유**: 각 명령이 멱등이다(받기는 받은 목록으로 건너뜀, Silver, Gold 는 표를 통째로
  다시 씀, 대사는 그날 칸만 바꿔 끼움, 복사는 한 트랜잭션 안에서 지우고 넣기).
- **받기가 아직 이르면**: 그날 자료가 다 나오지 않았으면 `--require-all` 이 종료 코드 2 로 실패하고
  30 분마다 다시 시도한다(최대 3 시간). 자료가 나오는 정확한 시각은 **확인 필요**.
- 설정: 작업마다 2 번 다시 시도(5 분 간격), Spark 작업은 1 시간 제한, 한 번에 하루만(`max_active_runs=1`,
  단일 PC 메모리), 처음에는 꺼진 상태(`paused`).

## 언제, 어느 날을 돌리나

| 실행 | 날 |
|---|---|
| 예약 — 평일 20:30 (한국 시각) | 실행 시각을 한국 시각으로 바꾼 날. 장 후 시간외(~ 20:00)까지 끝난 뒤 |
| 수동, 다시 돌리기 | 매개변수 `day`(`YYYY-MM-DD`)가 우선 |
| 둘 다 없음 | 멈춤 — 어느 날인지 모르는 채로 돌리지 않는다 |

이 규칙은 한 함수([`window.py`](../src/mdp/orchestrate/window.py) `mdp_kr_day`)가 정하고, 모든 작업이 같은
함수를 쓴다. Airflow 는 시각을 UTC 로 주므로 시간대를 이 함수에서만 바꾼다(UTC 15:30 = 한국 다음 날 00:30).
휴장일 예약 실행은 받기가 빈 날로 끝나고 나머지는 그대로 돈다(멱등이라 해가 없다).

매개변수 두 개로 일부를 끈다:

| 매개변수 | 끄면 | 쓰는 때 |
|---|---|---|
| `fetch` | 받기 세 작업이 종료 코드 99 로 '건너뜀', Silver 는 실패만 없으면 돈다(`none_failed`) | 이미 받은 날 다시 만들기, 키 없이 시연 |
| `reconcile` | `want_reconcile` 이 스트림 봉, 대사만 건너뛰게 한다. 복사, 상태 화면은 돈다 | 그날 스트림(`kis-capture` → `stream.kis_bars`)을 안 돌린 날 |

## 돌려 본 것 (2026-12-19, 검산을 나누기 전)

```bash
export MDP_BRONZE_ROOT=F:/mdp/bronze
docker compose --profile airflow up -d
docker compose exec airflow airflow dags test mdp_kr_daily 2027-01-04T12:00:00+00:00 \
    --conf '{"day": "2026-10-26", "fetch": false, "reconcile": false}'
```

| 작업 | 결과 | 걸린 시간 |
|---|---|---:|
| 받기 셋 | 건너뜀 (`fetch=false`) | — |
| silver | 성공 | 85 초 |
| check | 성공 (불변 조건, 날 감사, Gold 재계산 모두 합격) | 5 초 |
| gold | 성공 | 22 초 |
| want_reconcile → stream, reconcile | 건너뜀 (`reconcile=false`) | — |
| serve | 성공 (753 줄, 양쪽 SHA-256 같음) | 3 초 |
| report | 성공 | 3 초 |

DAG 가 다시 만든 표(각 버전 3)를 바로 앞 버전(손으로 만든 것)과 DuckDB 로 행 단위 비교 — 8 개 표 모두 같음.

- **실행 날짜를 시작일 뒤로 준 이유**: DAG 시작일(2026-12-21)보다 앞선 실행 날짜로 `dags test` 를 하면
  Airflow 가 작업을 하나도 만들지 않고 '성공' 으로 끝낸다(처음 시도에서 겪음). 그래서 실행 날짜는 시작일 뒤로
  두고, 돌릴 날은 매개변수 `day` 로 준다.

## 고친 것 — 새 날이 들어오면 검산에서 멈추던 순서 (2026-12-27)

- **문제**: Silver 다음의 `check` 하나가 Gold 재계산까지 맞댔다. 새 날이 Silver 까지 들어온 때 Gold 는 아직
  전날까지라, 새 날마다 검산이 실패하고 Gold 를 만들지 못한다. Gold 표가 없는 첫 실행도 같은 이유로 멈춘다.
- **왜 몰랐나**: 위 2026-12-19 실행은 이미 Gold 까지 만든 날을 다시 돌린 것이라 두 표의 날이 처음부터 같았다.
- **재현**: 레이크 사본의 Gold 에서 마지막 날(2026-10-26, 3 줄)을 지우고 고치기 전 검산을 돌리면
  `gold_recount` 가 753 줄 대 750 줄로 실패했다.
- **고침**: 검산에 `--layer` 를 두고 Silver 는 Gold 를 만들기 전에, Gold 는 만든 뒤에 본다. 옵션이 없으면 예전처럼
  둘 다 본다(손으로 돌릴 때, 샘플 시연).
- **확인**: 같은 사본, 따로 만든 임시 DB 에서 위와 같은 명령으로 DAG 를 끝까지 돌렸다. 새 원본을 받은 것이 아니라
  받아 둔 원본으로 '새 날이 들어온 상태' 를 만든 것이다.

| 작업 | 결과 | 걸린 시간 |
|---|---|---:|
| silver | 성공 | 131 초 |
| check_silver | 합격 (불변 조건, 날 감사) | 9 초 |
| gold | 성공 | 28 초 |
| check_gold | 합격 (753 줄, 다른 칸 0) | 3 초 |
| serve | 성공 (753 줄, 양쪽 SHA-256 같음) | 4 초 |
| report | 성공 | 3 초 |

전체 3 분 5 초. 만든 표 8 개는 원래 레이크와 실행 번호(`run_id`)만 빼고 행 단위로 모두 같다.

## 어려웠던 점 — Spark 컨테이너에 붙일 폴더 경로

Spark 작업은 Airflow 컨테이너 안이 아니라 **호스트의 Docker** 가 띄운다. 그래서 폴더를 붙일 때 Airflow 안
경로(`/opt/mdp/lake`)가 아니라 호스트 경로(`C:\…\data\lake`, `F:\mdp\bronze`)를 줘야 한다. 경로를 설정에 따로
적으면 PC 마다 고쳐야 하므로, Airflow 컨테이너가 자기 연결 정보를 Docker 에게 물어 '이 안 경로는 호스트의
어디인가' 를 찾는다([`mounts.py`](../src/mdp/orchestrate/mounts.py)). 필요한 연결이 하나라도 없으면 Spark 가
엉뚱한 곳에 쓰지 않게 DAG 를 읽을 때 바로 멈춘다.

## 변동성 예측 주간 DAG (E-2)

`mdp_ml_weekly`([`airflow/dags/mdp_ml_weekly.py`](../airflow/dags/mdp_ml_weekly.py))는 변동성 예측 모델을 주 1회
다시 학습한다. 예약은 토요일 06:00(한국 시각)이고, 사용법은 [ML.md](ML.md), 설계는
[ADR 0014](adr/0014-ml-vol-forecast-mlflow.md)에 있다.

| 작업 | 어디서 | 내용 |
|---|---|---|
| `build_features` | Spark 컨테이너 | 특징 표 갱신, Silver 버전이 같으면 쓰지 않는다 |
| `check_version` | Airflow 안 | 특징 표 버전이 지난 학습과 같으면 뒤 작업을 건너뛴다 |
| `train` | 학습 컨테이너(`mdp-ml`) | 학습, 평가, MLflow 기록, 승격 판정 |

- 받아 둔 일봉이 2026-08-31 까지이고 갱신 경로가 없어서 특징 표 버전이 바뀌지 않는다. 그 주에는 학습을 건너뛰는 것이 정상이다.
- 지난 학습이 읽은 버전은 PostgreSQL `run_artifacts`에서 찾는다. Airflow 이미지에는 MLflow 가 없다.
- 확인한 범위: DAG 두 개 읽기 오류 없음, `airflow tasks test`로 세 작업을 따로 실행. 예약 실행으로 DAG 전체를 한 번 도는 것은 확인 필요.

## 확인 필요

- 실제 장날 예약 실행(받기, 대사 포함) — 다음 장날 2026-12-21 이후. 키는 `kis-capture` 와 같은 이름만
  Airflow 에 넘긴다(`docker-compose.yml`).
- 그날 분봉, 일봉이 완전히 나오는 시각(지금은 30 분마다 최대 3 시간 다시 시도).
