# 벤치마크 — 같은 셈을 DuckDB 와 Spark 로 (국내 주식 유니버스)

> 2026-12-19 · 코드 [`src/mdp/bench/kr_universe.py`](../src/mdp/bench/kr_universe.py) ·
> 시험 `tests/mdp/test_bench_kr_universe.py` · 실행 `python -m mdp.bench.kr_universe --rounds 3`

## 과제 (두 엔진 모두 같은 일)

유니버스 Silver `kr_universe_prices`(**3,480,030 줄**, 969 종목, 2007-01-02 ~ 2026-08-31, Delta 98MB)와
`kr_listings` 로, Gold `kr_survivorship_yearly` 와 같은 **생존 편향 셈**을 한다 — 해마다 연초 종목 수 ·
그 해 폐지 수 · 전체 평균 수익률과 생존 종목만의 평균 · 중앙값 · 차이(18 개 해).

- **Spark**: Gold 가 실제로 쓰는 함수(`mdp.gold.kr_universe.survivorship_yearly`)를 그대로 부른다.
- **DuckDB**: 같은 정의를 SQL 로 따로 적었다(`SURVIVORSHIP_SQL`) — 창 함수 대신 `arg_max`.
- 비교 규칙: 정수 칸은 정확히, 실수 칸은 상대 오차 1e-9 안.
- 시간: 판마다 엔진 안에서 '표 읽기 → 셈 → 결과 가져오기' 만. 판마다 새로 읽는다(캐시 없음).

## 결과

| 엔진 | 1 판 | 2 판 | 3 판 | 그 밖 | 답 |
|---|---:|---:|---:|---|---|
| **DuckDB** (호스트, 판마다 새 연결) | 0.30 초 | **0.18 초** | 0.18 초 | — | 기준 |
| Spark (Docker, `local[8]`, 드라이버 6GB) | 10.76 초 | 2.92 초 | 2.40 초 | 세션 띄우기 3.2 초 · 명령 전체 20.5 초 | ✅ 18 개 해 모두 같음 |

- DuckDB 결과는 실제 Gold 표(Spark 가 쓴 것)와도 18 개 해 · 11 칸 모두 같다.
- 환경: Windows 11, 6 코어 12 스레드, RAM 32GB. 원자료 `<lake>/_reports/bench/kr-universe.json`.

## 어떻게 읽나

**1. 이 크기(수백만 줄 · 100MB 아래)에서는 DuckDB 가 한참 빠르다** — 데운 뒤에도 약 13 배,
명령 한 번으로 보면 0.3 초 대 20 초. 한 프로세스 안에서 열 단위로 처리하고, 띄울 것이 없다.

**2. Spark 의 1 판이 느린 이유** — 자바 가상 머신이 코드를 처음 컴파일(JIT)하고, Delta 로그 · 파일
목록을 처음 읽는다. 2 판부터는 2 ~ 3 초. 그래도 작업 계획 · 셔플(종목 · 해로 다시 나누기) 같은 분산
준비 비용이 남는다 — 기계 여러 대로 나눌 일이 아니면 그 비용만 낸다.

**3. 같은 조건이 아니다** — Spark 는 Docker 가 Windows 폴더를 연결해 읽고, DuckDB 는 Windows 에서
직접 읽는다. 이 차이가 몇 초인지는 **확인 필요**. 메모리는 이번에 재지 않았다.

## 그래서 무엇을 정했나

| 쓰임 | 엔진 | 이유 |
|---|---|---|
| Silver · Gold 표 **쓰기** | Spark + Delta (그대로) | Delta 트랜잭션 · 스트리밍(Kafka → 1 분 봉)과 같은 엔진 · 자료가 메모리보다 커져도 같은 코드 |
| 표 **읽기 · 검산 · 분석 · 재처리 비교** | DuckDB | 같은 답을 훨씬 빨리. 검산([KR_SILVER_GOLD](KR_SILVER_GOLD.md)) · 재처리 비교([REPROCESSING](REPROCESSING.md)) · 상태 화면이 DuckDB |

'왜 둘 다인가' 의 근거는 ADR 0003. 이 자료 크기라면 DuckDB 하나로도 충분하다는 것이 정직한 결론이고,
Spark 는 스트리밍과 자료가 커질 때를 위한 선택이다.
