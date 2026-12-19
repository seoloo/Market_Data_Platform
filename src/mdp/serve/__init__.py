"""복사 — Gold Delta 표를 조회용 PostgreSQL 표로 옮기고, 양쪽 체크섬으로 같음을 증명한다.

무엇: 국내 주식 하루 봉 · 일봉 대조(:mod:`mdp.serve.kr_daily`).
읽고 쓰는 것: ``<lake>/gold/*`` (DuckDB 로 읽기) → PostgreSQL 조회용 표 · 실행 기록.
"""
