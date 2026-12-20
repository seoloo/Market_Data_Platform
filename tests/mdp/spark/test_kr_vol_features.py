"""변동성 특징 표 시험 — 손으로 셈한 값과 맞대고, 시점 누수가 없는지 본다.

Spark 이미지 안에서만 돈다(호스트에는 pyspark 가 없어 건너뜀).
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any

import pytest

pytest.importorskip("pyspark")

from mdp.gold.kr_vol_features import ANNUALIZATION_DAYS, build_features
from mdp.spark.session import spark_session

DAYS = 130
SCHEMA = (
    "symbol STRING, trade_date DATE, close DECIMAL(18,2), volume BIGINT,"
    " close_precision_lost BOOLEAN"
)
ANNUAL = math.sqrt(ANNUALIZATION_DAYS)


@pytest.fixture(scope="module")
def spark() -> Iterator[Any]:
    session = spark_session("test-kr-vol-features")
    session.sparkContext.setLogLevel("ERROR")
    yield session


def _series(symbol: str, seed: int, lost_at: int | None = None) -> list[tuple[Any, ...]]:
    rng = random.Random(seed)
    close = 10000.0
    rows = []
    for i in range(DAYS):
        close *= math.exp(rng.gauss(0, 0.02))
        rows.append(
            (
                symbol,
                date(2020, 1, 1) + timedelta(days=i),
                Decimal(f"{close:.2f}"),
                rng.randint(1000, 5000),
                i == lost_at,
            )
        )
    return rows


def _frame(spark: Any, rows: list[tuple[Any, ...]]) -> Any:
    return spark.createDataFrame(rows, SCHEMA)


def _by_key(frame: Any) -> dict[tuple[str, date], Any]:
    return {(r["symbol"], r["trade_date"]): r for r in frame.collect()}


def _returns(rows: list[tuple[Any, ...]]) -> list[float | None]:
    out: list[float | None] = [None]
    for prev, cur in pairwise(rows):
        ok = not prev[4] and not cur[4]
        out.append(math.log(float(cur[2]) / float(prev[2])) if ok else None)
    return out


def _vol(values: list[float | None]) -> float | None:
    if any(v is None for v in values):
        return None
    return statistics.stdev([v for v in values if v is not None]) * ANNUAL


def test_features_match_hand_computation(spark: Any) -> None:
    rows = _series("000001", 1)
    result = _by_key(build_features(_frame(spark, rows), 7, "run-x"))
    ret = _returns(rows)
    for t in (0, 4, 19, 59, 60, 100, DAYS - 21, DAYS - 20, DAYS - 1):
        row = result[("000001", rows[t][1])]
        assert row["silver_version"] == 7 and row["run_id"] == "run-x"
        assert (row["ret_1d"] is None) == (ret[t] is None)
        if ret[t] is not None:
            assert row["ret_1d"] == pytest.approx(ret[t], abs=1e-12)
        for size, name in ((5, "vol_5d"), (20, "vol_20d"), (60, "vol_60d")):
            expected = _vol(ret[t - size + 1 : t + 1]) if t - size + 1 >= 0 else None
            assert (row[name] is None) == (expected is None), (name, t)
            if expected is not None:
                assert row[name] == pytest.approx(expected, abs=1e-9)
        ahead = ret[t + 1 : t + 21]
        expected_label = _vol(ahead) if len(ahead) == 20 else None
        assert (row["label_vol_20d"] is None) == (expected_label is None), t
        if expected_label is not None:
            assert row["label_vol_20d"] == pytest.approx(expected_label, abs=1e-9)
        if t >= 20:
            mean_before = statistics.fmean(float(r[3]) for r in rows[t - 20 : t])
            assert row["volume_ratio_20d"] == pytest.approx(rows[t][3] / mean_before, abs=1e-9)
        else:
            assert row["volume_ratio_20d"] is None


def test_feature_at_t_does_not_change_when_later_prices_change(spark: Any) -> None:
    """시점 누수 없음 — t 이후 종가, 거래량을 바꿔도 t 까지의 특징은 같고, 정답만 달라진다."""
    rows = _series("000001", 2) + _series("000002", 3)
    cut = date(2020, 1, 1) + timedelta(days=80)
    changed = [
        (s, d, c * Decimal("1.37") if d > cut else c, v * 3 if d > cut else v, lost)
        for s, d, c, v, lost in rows
    ]
    before = _by_key(build_features(_frame(spark, rows), 1, "a"))
    after = _by_key(build_features(_frame(spark, changed), 1, "a"))
    features = ("ret_1d", "vol_5d", "vol_20d", "vol_60d", "volume_ratio_20d", "market_vol_20d")
    for key, row in before.items():
        if key[1] > cut:
            continue
        for name in features:
            assert row[name] == after[key][name], (key, name)
    label_changed = [
        k
        for k, r in before.items()
        if k[1] <= cut and r["label_vol_20d"] != after[k]["label_vol_20d"]
    ]
    assert (
        label_changed
    )  # 정답은 앞 20 거래일을 보므로 달라진다 — 위 비교가 우연히 통과한 것이 아니다


def test_precision_lost_close_makes_every_window_touching_it_null(spark: Any) -> None:
    rows = _series("000003", 4, lost_at=70)
    result = _by_key(build_features(_frame(spark, rows), 1, "a"))

    def day(i: int) -> date:
        return rows[i][1]  # type: ignore[no-any-return]

    assert result[("000003", day(70))]["ret_1d"] is None
    assert result[("000003", day(71))]["ret_1d"] is None  # 앞 종가가 정밀도를 잃었다
    assert result[("000003", day(72))]["ret_1d"] is not None
    assert result[("000003", day(74))]["vol_5d"] is None  # 창(70 ~ 74)에 null 수익률
    assert result[("000003", day(76))]["vol_5d"] is not None
    assert result[("000003", day(80))]["vol_20d"] is None
    assert result[("000003", day(91))]["vol_20d"] is not None
    assert result[("000003", day(50))]["label_vol_20d"] is None  # 앞 20 거래일(51 ~ 70)에 걸린다
    assert result[("000003", day(49))]["label_vol_20d"] is not None


def test_zero_volume_stop_gives_null_ratio_and_market_vol_is_the_daily_mean(spark: Any) -> None:
    quiet = [
        ("000004", d, c, 0 if i < 25 else 10, False)
        for i, (_, d, c, _, _) in enumerate(_series("000004", 5))
    ]
    other = _series("000005", 6)
    result = _by_key(build_features(_frame(spark, quiet + other), 1, "a"))
    assert result[("000004", quiet[22][1])]["volume_ratio_20d"] is None  # 앞 20 일 평균 0
    assert result[("000004", quiet[30][1])]["volume_ratio_20d"] is not None
    day = quiet[100][1]
    vols = [result[(s, day)]["vol_20d"] for s in ("000004", "000005")]
    expected = statistics.fmean(v for v in vols if v is not None)
    assert result[("000004", day)]["market_vol_20d"] == pytest.approx(expected)
    assert result[("000005", day)]["market_vol_20d"] == pytest.approx(expected)


def test_output_columns_match_what_training_reads(spark: Any) -> None:
    """학습이 읽는 열 이름, 정답 기간, 연율화가 특징 표를 만드는 쪽과 같다(mdp.ml.schema)."""
    from mdp.gold.kr_vol_features import LABEL_HORIZON_DAYS
    from mdp.ml.schema import ANNUALIZATION_DAYS as ML_ANNUALIZATION
    from mdp.ml.schema import FEATURE_COLUMNS, HORIZON_DAYS, LABEL_COLUMN

    frame = build_features(_frame(spark, _series("000001", 1)), 1, "a")
    assert set(FEATURE_COLUMNS) | {LABEL_COLUMN} <= set(frame.columns)
    assert frame.columns == [
        "symbol",
        "trade_date",
        "ret_1d",
        "vol_5d",
        "vol_20d",
        "vol_60d",
        "volume_ratio_20d",
        "market_vol_20d",
        "label_vol_20d",
        "silver_version",
        "run_id",
    ]
    assert LABEL_HORIZON_DAYS == HORIZON_DAYS
    assert ANNUALIZATION_DAYS == ML_ANNUALIZATION
