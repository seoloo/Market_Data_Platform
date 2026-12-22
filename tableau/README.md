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

Tableau Public 은 CSV 연결을 그대로(라이브 연결) 둔 통합 문서를 받지 않는다. 이 PC 의 Tableau Public 2026.3 에서
`tableau/dist/mdp.twbx` 를 바로 열면 `3C242D89` 오류(추출을 사용해야 함)가 뜨고 통합 문서가 열리지 않는다(확인함). 그래서
Tableau 2026.3(무료 Desktop 은 'Tableau Public 에 저장' 이 꺼져 있다)에서 먼저 **추출**로 바꿔 저장하고, 그 파일을
Tableau Public 앱에서 열어 게시한다.

1. `python -m mdp.bi.package` 를 돌려 `tableau/dist/mdp.twbx` 를 만든다(공개 점검을 통과해야 만들어진다).
2. `mdp.twbx` 를 **복사**해(예: `mdp_extract.twbx`) Tableau 2026.3 으로 연다.
3. 데이터 원본 9 개를 모두 추출로 바꾼다. 하나라도 라이브로 남으면 3C242D89 가 난다.
   - 첫 원본: 하단 `데이터 원본` 탭을 열고 우측 상단 `연결` 의 `라이브` 를 `추출` 로 바꾼다.
   - 나머지: 메뉴 `데이터(D)` → 원본 이름(9 개가 나열됨) → `데이터 추출(X)...` → 대화상자의 `추출` 버튼. 원본마다 한 번씩.
4. 저장한다(`Ctrl+S`). 추출 9 개가 들어가 약 90 KB 가 된다(확인함, 89,935 바이트).
5. Tableau Public 앱에서 그 파일을 연다. 오류 없이 열리고 하단 탭에 대시보드가 보인다(확인함).
6. 메뉴 `파일(F)` → `Tableau Public에 저장(S)...` 을 고르고, 저장 창에서 Tableau Public 에 로그인해 이름(예: `MDP Market Data`)을
   정한 뒤 저장한다. 이 단계는 이 문서를 만들며 누르지 않았다.
7. 게시된 페이지에서 원본 `다운로드 허용` 이 켜져 있으면 끈다. 추출에는 집계 값만 들어 있다.
8. 게시 주소를 위 표의 `게시 후 추가` 칸과 루트 `README.md` 에 적는다. 대시보드가 탭으로 보이는지 게시된 주소에서 다시 확인한다.

저장하면 열어 둔 파일이 덮어써진다. `mdp.twbx` 는 복사본으로만 열고, `mdp.twb` 는 앱으로 열지 않는다. 추출을 넣은 파일은
Git 에 넣지 않는다(`.twbx`, `.hyper` 는 `.gitignore`).

## 확인하지 못한 것

- 게시 단계(`Tableau Public에 저장`)는 누르지 않았다. 게시 후 대시보드 탭이 보이는지, 게시 페이지의 다운로드 설정 화면 이름은 확인하지 못했다
- 축이 0 부터 시작하는 것은 Tableau 기본 동작에 따른 것이다. 막대, 선 모두 화면에서 0 이 보이는 것을 확인했고, 별도 설정은 쓰지 않았다
- 한국투자증권 시세에서 나온 집계를 공개해도 되는지는 **확인 필요**. 확인 전에는 게시하지 않는 쪽이 안전하다
