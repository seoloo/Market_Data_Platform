# 재처리 시연 — 규칙을 바꿔 다시 만들고, 바뀐 것만 바뀌었는지 세고, 되돌리기

> 2026-12-19, 국내 주식 Silver, Gold, 코드 [`src/mdp/reprocess/`](../src/mdp/reprocess),
> 시험 `tests/mdp/test_reprocess_diff.py`, `tests/mdp/spark/test_kr_stocks.py`

## 무엇을 보이나

규칙 값 하나를 바꿔 **같은 Bronze, 같은 명령**으로 Silver → Gold 를 다시 만든 뒤,

1. 바뀌어야 할 칸만 바뀌었는가 — 표마다 추가, 삭제, 변경을 **칸 단위**로 센다.
2. 바뀌면 안 되는 표, 칸은 그대로인가 — 가격, 거래량, 장 구간, Gold.
3. 되돌릴 수 있는가 — Delta `RESTORE` 뒤 모든 표가 재처리 전과 같은가.

비교는 만든 엔진(Spark)이 아니라 **DuckDB 시간여행**으로 한다(ADR 0003). 실행 번호(`run_id`) 같은
계보 칸은 다시 만들면 늘 바뀌므로 비교에서 뺀다.

## 바꿔 본 규칙 — 시장 전체 빈 구간 기준

Silver 는 정규장 안의 빈 구간을 찾고, **모든 종목이 같은 때 N 분 넘게 비면** `market_wide` 로
표시한다(한 종목만 빈 분 = 체결 없음, 모두 함께 빈 분 = 시장 전체 정지로 보임). 평소 N = 10.

재처리 전에 DuckDB 로 본 시장 전체 빈 구간 (36 개):

| 길이 | 종류 | 개수 | 날 |
|---:|---|---:|---:|
| 29 분 | 장 중 | 21 | 9 |
| 30 분 | 장 중 | 9 | 5 |
| 60 분 | 늦게 열림 | 6 | 2 |

그래서 N 을 **30** 으로 올리면 29 분짜리 21 개만 시장 전체에서 빠져야 한다고 **미리 예측**했다.
영향 범위도 미리 정해진다: 빈 구간 표의 `market_wide` 와, 그것을 더하는 날 감사의
`market_wide_gap_minutes` 뿐이다.

## 돌린 것

```bash
docker compose --profile db up -d                      # 실행 기록 (없어도 돈다)
export MDP_BRONZE_ROOT=F:/mdp/bronze                   # Bronze 위치
python -m mdp.reprocess.main --market-wide-min-minutes 30
docker compose run --rm spark python -m mdp.reprocess.restore \
    --report /lake/_reports/reprocess/kr-20261219T002600Z.json
python -m mdp.reprocess.diff --report data/lake/_reports/reprocess/kr-20261219T002600Z.json \
    --against-latest                                   # 같으면 종료 코드 0
```

재처리 전체(Silver 다시 만들기 + Gold 다시 만들기 + 8 개 표 비교)는 **1 분 37 초**.

## 결과 — 예측과 같았다

| 표 | 행 (전 → 후) | 추가 | 삭제 | 변경 | 바뀐 칸 |
|---|---:|---:|---:|---:|---|
| silver/kr_trading_calendar | 365 → 365 | 0 | 0 | 0 | — |
| silver/kr_daily_bars | 17,292 → 17,292 | 0 | 0 | 0 | — |
| silver/kr_minute_bars | 298,736 → 298,736 | 0 | 0 | 0 | — |
| silver/kr_minute_quarantine | 0 → 0 | 0 | 0 | 0 | — |
| **silver/kr_minute_gaps** | 64 → 64 | 0 | 0 | **21** | `market_wide` 21 |
| **silver/kr_minute_audit_daily** | 753 → 753 | 0 | 0 | **21** | `market_wide_gap_minutes` 21 |
| gold/kr_daily_from_minutes | 753 → 753 | 0 | 0 | 0 | — |
| gold/kr_adjustment_events | 31 → 31 | 0 | 0 | 0 | — |

- 바뀐 것은 예측한 두 칸 21 줄씩뿐이다. 분봉 298,736 줄의 가격, 거래량, 장 구간은 하나도 바뀌지
  않았다.
- 되돌린 뒤(`RESTORE`, 표마다 새 버전 2) 8 개 표 **모두 재처리 전(버전 0)과 같음**.
  재처리한 버전 1 도 이력에 남아 있어 다시 앞으로 갈 수 있다.
- 덤으로 확인한 것: 코인 원천을 걷어 내며 공용 함수를 옮긴 코드로 다시 만든 Silver, Gold 가
  바뀐 규칙 밖의 모든 칸에서 이전 결과와 같다 — 리팩토링이 결과를 바꾸지 않았다.

## 실제 규칙 수정에 쓴 예 (2026-12-27)

마감 봉 규칙의 실수를 고친 뒤 같은 명령으로 다시 만들어, 예측한 7 행만 바뀐 것을 확인했다 —
[발견 기록](findings/2026-12-27-kr-late-closing-bar.md). 위 시장 전체 기준 변경은 시연이고, 이것은 실제 수정이다.

## 지켜야 할 것

- **재처리 전용 코드를 두지 않는다.** 재처리는 평소의 `mdp.silver.kr_stocks`, `mdp.gold.kr_stocks`
  를 인자만 바꿔 부른다 — 평소 결과와 재처리 결과가 다른 코드에서 나오지 않게.
- **규칙 값도 계보다.** Silver 실행 기록의 인자에 `market_wide_min_minutes` 가 남는다.
- **Bronze 위치를 잘못 주면 멈춘다.** 완료된 페이지가 하나도 없는 부분이 있으면 Silver 는 빈 표로
  덮어쓰지 않고 `SourceUnavailableError` 로 멈춘다(시험 `test_empty_bronze_stops_…`).
