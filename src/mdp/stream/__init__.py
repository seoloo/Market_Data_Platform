"""스트림 — 체결 원문을 Kafka 토픽에 쌓고(:mod:`mdp.stream.kis_produce`), Spark Structured Streaming
으로 1 분봉으로 묶는다(:mod:`mdp.stream.kis_bars`).

무엇: 원천은 한국투자증권 실시간 체결(웹소켓, 조회만).
읽고 쓰는 것: Kafka 토픽 ``raw.kis.domestic.ccnl`` · Delta ``<lake>/gold/kr_stream_bars_1m`` ·
실행 기록.
"""
