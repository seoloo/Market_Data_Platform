"""Gold 계층 — 분석 · 조회에 바로 쓰는 표. 검증한 Silver 에서만 만든다.

무엇: 분봉으로 만든 하루 봉과 일봉 대조 · 수정주가 사건(:mod:`mdp.gold.kr_stocks`),
      생존 편향 · 두 출처 대조(:mod:`mdp.gold.kr_universe`).
언제 쓰나: Silver 를 만든(또는 다시 만든) 뒤. Spark 이미지 안에서 돈다.
읽고 쓰는 것: ``<lake>/silver/kr_*`` (읽기) → ``<lake>/gold/kr_*`` Delta 표.
"""
