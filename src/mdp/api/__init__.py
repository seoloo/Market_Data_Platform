"""읽기 전용 조회 API (E-1, ADR 0013) — 일봉 · 분봉 · 실행 기록을 HTTP 로 내준다.

언제 쓰나: ``python -m mdp.api`` 로 127.0.0.1 에 연다. 설명은 ``docs/API.md``.
읽고 쓰는 것: 읽기만 — PostgreSQL ``gold_kr_daily`` · ``pipeline_runs``,
              Delta ``silver/kr_minute_bars``.

[이유] 이 층은 쓰는 쪽(``mdp.spark`` · ``bronze`` · ``silver`` · ``gold``)을 import 하지 않는다 —
       import-linter 계약이 CI 에서 지킨다.
"""
