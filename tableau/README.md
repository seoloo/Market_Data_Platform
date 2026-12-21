# Tableau 대시보드

DuckDB 로 Gold, PostgreSQL, MLflow 를 읽어 **연도, 월, 구간, 작업 단위 집계**만 CSV 9 개로 내보내고,
통합 문서(`mdp.twb`)를 스크립트로 만든다. 종목별 일별 가격, 거래량, 종목 코드가 행마다 드러나는 표는 넣지 않는다.
결정과 근거는 [ADR 0015](../docs/adr/0015-tableau-dashboards-aggregates-only.md).

| 대시보드 | 보여 주는 것 | 공개 링크 |
|---|---|---|
| 생존 편향 분석 | 전체 종목과 생존 종목의 연도별 평균, 중앙 수익률, 생존 편향(%p), 상장폐지 종목 수 | 게시 후 추가 |
| 변동성 예측 평가 | 시험 구간(2023-10-23 ~ 2026-07-31, 514,364 줄)의 모델, EWMA, 직전 20일 RMSE, MAE, 기준 대비 개선율. 월별, 실현 변동성 5 분위별 | 게시 후 추가 |
| 데이터 품질 | 작업별 성공률, 걸린 시간, 분봉 ↔ 일봉 대사 결과(753 종목별 날), 두 출처 종가 일치율(5,724 종목별 날) | 게시 후 추가 |

![생존 편향 분석](../docs/assets/tableau_survivorship.png)

![변동성 예측 평가](../docs/assets/tableau_vol_eval.png)

![데이터 품질](../docs/assets/tableau_quality.png)

## 숫자 대조

내보내기는 CSV 합계에 Tableau 계산 필드와 같은 식(`mdp.bi.formulas`)을 파이썬으로 적용하고, 레이크, DB 에서 직접 센
값과 비교한다. 395 건 모두 같을 때만 파일을 쓴다. 변동성 시험 RMSE 는 모델 0.2338, EWMA 0.2549, 직전 20일 0.2763으로
[ADR 0014](../docs/adr/0014-ml-vol-forecast-mlflow.md) 와 같다(MLflow `kr_vol_20d@champion` 버전 1).

## 만드는 순서

저장소 루트에서, 파이썬 환경은 `.venv`.

변동성 평가는 MLflow 와 sklearn 이 필요해 `mdp-ml` 이미지 안에서 돈다(MLflow 서버를 먼저 켠다).

```powershell
docker compose --profile db --profile ml up -d mlflow
docker compose --profile ml run --rm tableau-export
```

생존 편향과 데이터 품질만 호스트에서 만들 수도 있다.

```powershell
python -m mdp.bi.tableau_export --only survivorship,quality
```

통합 문서와 업로드용 묶음.

```powershell
python -m mdp.bi.workbook
python -m mdp.bi.package
```

- `tableau/data/*.csv`, `manifest.json`: Git 밖(`.gitignore` 의 `data/`)
- `tableau/mdp.twb`: 생성 스크립트 결과, 손으로 고치지 않는다. 고칠 곳이 있으면 `src/mdp/bi/workbook.py` 를 고친다
- `tableau/dist/mdp.twbx`: 업로드용 묶음(CSV 9 개 포함, 약 16 KB), Git 밖

`mdp.twb` 를 Tableau 로 열어 저장하면 파일이 덮어써진다. 열 때는 복사본으로 연다.

## 게시 순서

로그인, 계정 만들기, 게시, 비밀번호 입력은 사용자가 직접 한다.

Tableau Public 은 CSV 연결을 그대로(라이브 연결) 둔 통합 문서를 받지 않는다(오류 3C242D89). 데이터 원본마다 **추출**로
바꿔야 한다. 무료 Tableau Desktop 은 'Tableau Public 에 저장' 메뉴가 꺼져 있어, **Tableau Public 앱**(이 PC 에
`C:\Program Files\Tableau\Tableau Public 2026.3` 으로 설치됨)으로 열어 게시한다.

1. `python -m mdp.bi.package` 를 돌려 `tableau/dist/mdp.twbx` 를 만든다(공개 점검을 통과해야 만들어진다).
2. Tableau Public 앱에서 `mdp.twbx` 를 연다. 하단 탭에서 대시보드 3 개가 보이는지 확인한다.
3. `데이터 원본` 탭에서 데이터 원본 9 개마다 연결을 `라이브` 에서 `추출` 로 바꾼다(화면의 `연결` 항목, 이름과 위치는 앱에서 확인 필요).
   9 개 모두 바꿔야 하고, 하나라도 라이브로 남으면 3C242D89 로 거절된다.
4. 저장한다. 저장 창에서 Tableau Public 에 로그인하고 이름(예: `MDP Market Data`)을 정한다.
5. 게시된 페이지에서 `다운로드 허용`(원본 다운로드)이 켜져 있으면 끈다. 추출에는 집계 값만 들어 있다.
6. 게시 주소를 위 표의 `게시 후 추가` 칸과 루트 `README.md` 에 적는다. 대시보드가 탭으로 보이는지(첫 화면에서 고를 수 있는지)
   게시된 주소에서 다시 확인한다.

`mdp.twbx` 는 Tableau Public 앱에서 저장하면 덮어써진다. 열기 전에 복사본을 만들거나, 덮어써도 `python -m mdp.bi.package` 로
다시 만들 수 있다. `mdp.twb` 는 앱으로 열지 않는다.

## 확인하지 못한 것

- Tableau Public 앱에서 데이터 원본 9 개를 추출로 바꿔 열리고 게시되는지(앱 접근 승인이 없어 열어 보지 못함. 라이브 연결 거절과 무료 Desktop 의 저장 메뉴 비활성은 사용자가 다른 통합 문서로 확인한 내용), 추출 버튼의 실제 이름과 위치
- Tableau Public 에 올렸을 때 대시보드 탭이 보이는지(Tableau 2026.3 에서는 확인함)
- 축이 0 부터 시작하는 것은 Tableau 기본 동작에 따른 것이다. 막대, 선 모두 화면에서 0 이 보이는 것을 확인했고, 별도 설정은 쓰지 않았다
- 한국투자증권 시세에서 나온 집계를 공개해도 되는지는 **확인 필요**. 확인 전에는 게시하지 않는 쪽이 안전하다
