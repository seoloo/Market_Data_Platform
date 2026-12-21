"""Tableau 대시보드용 집계 내보내기와 통합 문서 생성 (ADR 0015).

[이유] 이 패키지는 가볍게 import 되도록 비워 둔다. numpy, mlflow 는 변동성
평가(:mod:`mdp.bi.vol_eval`)가
       쓸 때만 불러온다. Spark 로 쓰는 층(``mdp.spark``, ``silver``, ``gold``)은 import 하지
       않는다 —
       Gold 는 DuckDB 로 읽는다(ADR 0003, import-linter 계약).
"""
