# 변동성 예측 ML 파이프라인 (E-2)

> 종목별 **향후 20 거래일 실현 변동성(연율)** 을 예측한다. 방향, 수익률, 매매 신호는 예측하지 않는다(절대 규칙 1).
> Spark가 특징 표를 만들고, 학습 컨테이너가 모델을 학습해 MLflow에 기록하고, 기준을 넘은 모델만 별칭 `champion`을 받고,
> 조회 API가 그 모델로 예측을 내준다. 설계: [ADR 0014](adr/0014-ml-vol-forecast-mlflow.md), 그림
> [6 흐름도](diagrams/06_e2_ml_flow.png), [7 아키텍처](diagrams/07_e2_architecture.png).
> 코드: [`gold/kr_vol_features.py`](../src/mdp/gold/kr_vol_features.py), [`ml/`](../src/mdp/ml),
> [`api/predict.py`](../src/mdp/api/predict.py), [`airflow/dags/mdp_ml_weekly.py`](../airflow/dags/mdp_ml_weekly.py)

MLflow 서버와 API에 인증이 없다. 둘 다 이 PC(127.0.0.1)에서만 열린다.

## 순서

```text
Silver kr_universe_prices ─▶ Spark: gold/kr_vol_features ─▶ DuckDB(버전 고정) ─▶ 학습, 평가 ─▶ MLflow 등록 ─▶ 승격 판정
                                                                                                          │ 기준 둘과 champion을 모두 이기면
                                                                              API ◀── 별칭 champion ◀─────┘
```

| 단계 | 명령 | 어디서 |
|---|---|---|
| 특징 표 | `docker compose --profile spark run --rm spark python -m mdp.gold.kr_vol_features` | Spark 컨테이너 |
| MLflow 서버 | `docker compose --profile db --profile ml up -d mlflow` → <http://127.0.0.1:58050> | 컨테이너 |
| 학습 | `docker compose --profile db --profile ml run --rm ml-train` | 컨테이너(이미지 `mdp-ml`) |
| 예측 API | `MDP_MLFLOW_URI=http://127.0.0.1:58050 python -m mdp.api` → `GET /v1/predict/vol/005930` | 호스트 또는 프로필 `api` |
| 주간 DAG | `mdp_ml_weekly` (토요일 06:00, 처음에는 꺼져 있다) | Airflow |

- 레이크가 저장소 밖(`data/`)이면 `MDP_LAKE_ROOT`를 준다. 모델 파일은 `MDP_MLFLOW_ARTIFACTS`(기본 `./data/mlflow-artifacts`, Git 밖).
- 처음 한 번 `docker compose --profile ml build`로 이미지 `mdp-ml`을 만든다. 학습 컨테이너에는 `.git`이 없어 커밋을
  `MDP_GIT_COMMIT=$(git rev-parse HEAD)`로 넘긴다(MLflow 태그 `git_commit`).
- 호스트에서 직접 돌리려면 `pip install -e ".[lake,api,ml]"` 후 `python -m mdp.ml.train`.

## 특징 표 `gold/kr_vol_features`

(종목, 날짜)마다 한 줄. 모든 특징은 **그날 종가까지의 값만** 쓴다.

| 열 | 내용 |
|---|---|
| `ret_1d` | 당일 로그 수익률 `ln(종가_t / 종가_(t-1))` (수정주가) |
| `vol_5d`, `vol_20d`, `vol_60d` | 직전 5, 20, 60 거래일 수익률의 표본 표준편차(n-1) × √252 |
| `volume_ratio_20d` | 당일 거래량 / 직전 20 거래일 평균 거래량(오늘 제외). 평균이 0이면 null |
| `market_vol_20d` | 같은 날 전 종목 `vol_20d` 평균 |
| `label_vol_20d` | 정답: 다음 20 거래일 수익률의 표본 표준편차 × √252. 마지막 20 거래일은 null |
| `silver_version`, `run_id` | 읽은 Silver Delta 버전, 만든 실행(계보) |

- 정밀도를 잃은 종가(`close_precision_lost`)가 낀 수익률은 null이고, 창 안에 null이 하나라도 있으면 그 창의 값도 null이다.
- Silver 버전이 지난번과 같으면 표를 다시 쓰지 않는다. 특징 코드를 바꾼 뒤에는 `--force`.

## 학습과 승격

- 분할: 날짜 순서로 학습 70 % | 20 거래일 제외 | 검증 15 % | 20 거래일 제외 | 시험(나머지). 정답이 앞 20 거래일을 보기 때문이다.
- 모델: `HistGradientBoostingRegressor` 하나(전 종목). 반복 횟수는 검증 구간 RMSE로 고른다. 시드를 고정해 같은 입력이면 같은 지표다.
- 기준 모델: 직전 20일 변동성(`vol_20d`), EWMA(RiskMetrics λ = 0.94). 같은 시험 줄에서 잰다.
- 지표: RMSE(승격 판정), MAE, QLIKE(변동성 바닥 1 %).
- 승격: 시험 RMSE가 기준 둘과 현재 `champion`보다 **모두 엄격히** 낮을 때만 별칭 `champion`을 옮긴다(동률은 승격 아님). 모델은 판정과
  무관하게 새 버전으로 등록하고, 판정과 비교한 값은 실행 태그(`promotion.*`)에 남는다.
- 실행마다 MLflow에 특징 표 버전, Silver 버전, git 커밋, 분할 날짜 경계, 인자, 지표가 남는다.

## 예측 API

`GET /v1/predict/vol/{symbol}` — 특징 표의 그 종목 **가장 최근 날** 행에 `champion` 모델을 적용한다.

```json
{"symbol": "005930", "as_of": "2026-08-31", "predicted_vol_20d": 0.7195109569377082,
 "model_name": "kr_vol_20d", "model_version": "1", "mlflow_run_id": "427ce2def7cf41598bc57733239774e8", "feature_version": 0}
```

| 코드 | 언제 |
|---|---|
| 200 | 정상 |
| 404 | 특징 표에 없는 종목, 또는 그 종목 최신 행의 특징이 비어 있음 |
| 422 | 종목 코드 모양이 틀림 |
| 503 | MLflow에서 `champion`을 확인하지 못함, 모델을 읽지 못함, 특징 표가 없음, `MDP_MLFLOW_URI` 없음. **이 경로만** 503이고 다른 경로는 그대로다 |

- `predicted_vol_20d`는 추정값이라 JSON 수다(가격 문자열 규칙, ADR 0013 규칙 3 대상이 아니다).
- 별칭이 가리키는 버전을 60 초마다(`MDP_PREDICT_REFRESH_S`) 확인하고 바뀌면 새 모델을 읽는다. 승격 때 API를 다시 배포하지 않는다.
- 학습, 승격은 API에서 하지 않는다. `mdp.api`는 `mdp.ml` 학습 코드를 import하지 못한다(열 이름 상수 `mdp.ml.schema`만 예외).

## 다시 재 보기

```bash
python scripts/verify_vol_features.py                     # 특징 표를 DuckDB로 다시 셈해 3,480,030 줄과 맞댄다
python -m mdp.api &                                       # MDP_MLFLOW_URI, MDP_LAKE_ROOT 필요
python -m scripts.verify_predict                          # API 응답 ↔ MLflow 계보, 직접 계산한 예측
docker compose --profile spark run --rm spark python -m pytest tests/mdp/spark   # 특징 시점, 정답 시험(컨테이너)
bash scripts/ci_local.sh                                  # ruff, format, mypy, lint-imports, pytest
```

키, DB, MLflow 없이 도는 시험: [`tests/mdp/ml/`](../tests/mdp/ml)(분할 간격, 승격 거절, 기준 모델, 지표, 재현),
[`tests/mdp/api/test_predict.py`](../tests/mdp/api/test_predict.py)(응답 계보, 별칭 바뀜, 503, 404).
잰 숫자는 [ADR 0014 근거](adr/0014-ml-vol-forecast-mlflow.md#근거).

## 한계

- 받아 둔 일봉이 2026-08-31에서 끝나고 갱신 경로가 없다. 특징 표 버전이 바뀌지 않으면 주간 DAG는 학습을 건너뛴다.
- 모델 파일은 로컬 폴더에만 있고 백업이 없다. 잃으면 MLflow에 남은 특징 버전, 커밋, 인자로 다시 학습한다.
- 시험 구간이 하나라 기준 모델과의 차이가 견고한지 재지 않았다(확인 필요).
