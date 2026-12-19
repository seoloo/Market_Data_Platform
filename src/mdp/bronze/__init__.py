"""Bronze 계층 — 원천 응답을 받은 그대로 보관한다.

무엇: 한국투자증권 Open API 의 시세 조회 응답(:mod:`mdp.bronze.kis`)과 미리 받아 둔 자료
      (:mod:`mdp.bronze.imported`)를 고치지 않고 저장한다.
언제 쓰나: 파이프라인 맨 앞. Silver 는 여기 있는 파일만 읽는다.
읽고 쓰는 것: 원천(읽기) → Bronze 폴더(쓰기, 한 번 쓴 파일은 바꾸지 않음) · 체크섬 목록
              CSV(``manifests/bronze/``).
"""
