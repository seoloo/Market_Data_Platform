"""변동성 예측 학습 (E-2, ADR 0014) — 특징 표를 읽어 모델을 학습, 평가, 등록하고 승격을 판정한다.

[이유] 이 패키지는 가볍게 import 되도록 비워 둔다. numpy, scikit-learn, mlflow 는 각 모듈이 쓸 때
       불러온다(Airflow 이미지에는 그 라이브러리가 없다, ADR 0008). 조회 API 는 이 패키지 가운데
       열 이름 상수 :mod:`mdp.ml.schema` 만 import 할 수 있다(import-linter 계약).
"""
