"""키 없는 샘플 — 합성 국내 주식 3 종목 · 4 일에 결함을 넣고, 진짜 파이프라인으로 돌려
정답지와 맞춘다.

무엇: 합성 시장(:mod:`~mdp.sample.market`) · 가짜 원천(:mod:`~mdp.sample.source`) · 만들기
      (:mod:`~mdp.sample.generate`) · 확인(:mod:`~mdp.sample.verify`) · 체결 재생
      (:mod:`~mdp.sample.replay`) · 시연기(:mod:`~mdp.sample.demo`).
읽고 쓰는 것: ``data/sample/`` 아래 · Kafka 샘플 토픽.
"""
