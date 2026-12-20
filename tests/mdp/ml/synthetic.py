"""학습 시험용 작은 가짜 특징 표 — 시드 고정, 키, DB, MLflow 없이."""

from __future__ import annotations

import numpy as np

from mdp.ml.data import FeatureData
from mdp.ml.schema import FEATURE_COLUMNS

ANNUAL = 252**0.5


def make_features(symbols: int = 12, days: int = 330, seed: int = 7) -> FeatureData:
    """[쓰임] 종목 ``symbols`` 개 × 거래일 ``days`` 개. 변동성이 종목마다, 시간에 따라 천천히
    바뀌는 수익률에서
    특징과 정답을 Spark 와 같은 정의(행 창, 표본 표준편차 × √252)로 만든다."""
    rng = np.random.default_rng(seed)
    dates = np.datetime64("2020-01-01") + np.arange(days).astype("timedelta64[D]")
    names: list[str] = []
    all_dates: list[np.datetime64] = []
    rows: list[list[float]] = []
    labels: list[float] = []
    for s in range(symbols):
        base = 0.008 + 0.002 * s
        regime = base * (1 + 0.8 * np.sin(np.arange(days) / 40.0 + s))
        ret = rng.normal(0.0, regime)
        ret[0] = np.nan  # 첫 날은 앞 종가가 없다
        volume = rng.uniform(1e5, 2e5, days)
        market = np.full(days, np.nan)
        vol = {n: np.full(days, np.nan) for n in (5, 20, 60)}
        label = np.full(days, np.nan)
        ratio = np.full(days, np.nan)
        for t in range(days):
            for n in (5, 20, 60):
                window = ret[t - n + 1 : t + 1] if t - n + 1 >= 0 else None
                if window is not None and np.isfinite(window).all():
                    vol[n][t] = window.std(ddof=1) * ANNUAL
            if t >= 20:
                ratio[t] = volume[t] / volume[t - 20 : t].mean()
            ahead = ret[t + 1 : t + 21]
            if ahead.shape[0] == 20 and np.isfinite(ahead).all():
                label[t] = ahead.std(ddof=1) * ANNUAL
        for t in range(days):
            names.append(f"{s:06d}")
            all_dates.append(dates[t])
            rows.append([ret[t], vol[5][t], vol[20][t], vol[60][t], ratio[t], market[t]])
            labels.append(label[t])
    features = np.array(rows, dtype=np.float64)
    day_index = np.tile(np.arange(days), symbols)
    vol20 = features[:, FEATURE_COLUMNS.index("vol_20d")]
    market_col = FEATURE_COLUMNS.index("market_vol_20d")
    for t in range(days):
        at = day_index == t
        features[at, market_col] = np.nanmean(vol20[at]) if np.isfinite(vol20[at]).any() else np.nan
    return FeatureData(
        symbols=np.asarray(names, dtype=np.str_),
        trade_date=np.asarray(all_dates).astype("datetime64[D]"),
        features=features,
        label=np.asarray(labels, dtype=np.float64),
        feature_version=3,
        silver_version=1,
    )
