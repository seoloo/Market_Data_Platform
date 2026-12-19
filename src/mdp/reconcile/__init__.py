"""스트림 · 배치 대사 — 같은 날의 스트림 1 분봉과 배치(분봉 조회)를 분마다 맞대고, 다르면 원인을
나눈다(:mod:`mdp.reconcile.kis_daily`).

읽고 쓰는 것: Delta ``gold/kr_stream_bars_1m`` · ``silver/kr_minute_bars`` (읽기) →
``gold/kr_reconcile_minutes`` · ``gold/kr_reconcile_daily``.
"""
