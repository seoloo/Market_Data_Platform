"""집계 내보내기 — 공개 점검, 계산 필드 식, 정답지 대조, 변동성 집계 (키, DB, MLflow 없이)."""

from __future__ import annotations

import math
import re

import numpy as np
import pytest

from mdp.bi import formulas, vol_eval
from mdp.bi.tableau_export import (
    Check,
    ExportError,
    GuardError,
    Table,
    aggregate_jobs,
    guard_public,
    verify,
)
from mdp.bi.workbook import SOURCES


def test_formulas_match_hand_computed_values() -> None:
    rows = [
        {"n_rows": 2.0, "sum_sq_err": 8.0, "sum_abs_err": 4.0},
        {"n_rows": 2.0, "sum_sq_err": 0.0, "sum_abs_err": 0.0},
    ]
    assert formulas.rmse(rows) == pytest.approx(math.sqrt(2.0))
    assert formulas.mae(rows) == pytest.approx(1.0)
    gain = formulas.gain_rmse([{"sum_sq_err_model": 1.0, "sum_sq_err_base": 4.0}])
    assert gain == pytest.approx(0.5)
    assert formulas.bias({"mean_return_survivors": 0.1, "mean_return_all": 0.04}) == pytest.approx(
        0.06
    )
    assert formulas.success_rate([{"succeeded": 3.0, "failed": 1.0}]) == pytest.approx(0.75)
    assert formulas.avg_seconds([{"succeeded": 2.0, "succeeded_seconds": 5.0}]) == 2.5
    assert formulas.match_rate([{"matched": 9.0, "n_days": 10.0}]) == pytest.approx(0.9)


def test_tableau_formulas_only_use_columns_the_csv_has() -> None:
    """식 문자열의 [열]이 통합 문서의 CSV 열에 모두 있다 — 식과 CSV 가 따로 고쳐지는 일을 막는다."""
    columns = {c.name for source in SOURCES for c in source.cols}
    for source in SOURCES:
        for item in source.calcs:
            used = set(re.findall(r"\[(\w+)\]", item.formula))
            assert used <= {c.name for c in source.cols}, (source.csv, item.key, used - columns)


def test_workbook_columns_never_name_prices_or_symbols() -> None:
    from mdp.bi.tableau_export import FORBIDDEN_COLUMNS

    for source in SOURCES:
        assert not FORBIDDEN_COLUMNS & {c.name.lower() for c in source.cols}


def test_guard_rejects_symbol_codes_and_price_columns() -> None:
    guard_public([Table("ok", ("job", "n_rows"), [("gold.kr_stocks", 123456)])])
    with pytest.raises(GuardError, match="종목 코드"):
        guard_public([Table("bad", ("job",), [("005930",)])])
    with pytest.raises(GuardError, match="열 이름"):
        guard_public([Table("bad", ("month", "close"), [("2026-05", "1")])])
    with pytest.raises(GuardError, match="열 이름"):
        guard_public([Table("bad", ("symbol",), [("x",)])])


def test_verify_stops_on_any_mismatch() -> None:
    verify([Check("같음", 1.0, 1.0 + 1e-12)])
    with pytest.raises(ExportError, match="1 건"):
        verify([Check("같음", 1.0, 1.0), Check("다름", 1.0, 1.001)])


def test_aggregate_jobs_counts_status_and_succeeded_seconds_only() -> None:
    table = aggregate_jobs(
        [
            ("a", "succeeded", 10.0),
            ("a", "succeeded", 20.0),
            ("a", "failed", 99.0),
            ("b", "running", None),
        ]
    )
    rows = {r["job"]: r for r in table.dicts()}
    assert rows["a"]["runs"] == 3
    assert rows["a"]["succeeded"] == 2
    assert rows["a"]["failed"] == 1
    assert rows["a"]["succeeded_seconds"] == 30.0  # 실패한 실행의 시간은 더하지 않는다
    assert rows["b"]["running"] == 1


def test_quantile_buckets_split_evenly_and_label_ranges() -> None:
    truth = np.linspace(0.0, 1.0, 1000)
    names, labels = vol_eval.quantile_buckets(truth)
    counts = {k: int((names == k).sum()) for k in labels}
    assert set(counts) == {"Q1", "Q2", "Q3", "Q4", "Q5"}
    assert all(abs(n - 200) <= 1 for n in counts.values())
    assert labels["Q1"].startswith("Q1 0.00 ~ ")
    assert labels["Q5"].endswith("~ 1.00")


def test_group_sums_agree_with_direct_metrics() -> None:
    rng = np.random.default_rng(7)
    keys = np.asarray(rng.choice(["2024-01", "2024-02", "2024-03"], size=500), dtype=np.str_)
    truth = rng.uniform(0.1, 1.0, 500)
    predictions = {
        "model": truth + rng.normal(0, 0.1, 500),
        "ewma": truth + rng.normal(0, 0.2, 500),
    }
    for item in vol_eval.group_sums(keys, truth, predictions):
        mask = keys == item.key
        error = predictions[item.model][mask] - truth[mask]
        row = {
            "n_rows": float(item.n_rows),
            "sum_sq_err": item.sum_sq_err,
            "sum_abs_err": item.sum_abs_err,
        }
        assert item.n_rows == int(mask.sum())
        assert formulas.rmse([row]) == pytest.approx(float(np.sqrt(np.mean(error**2))), abs=1e-12)
        assert formulas.mae([row]) == pytest.approx(float(np.mean(np.abs(error))), abs=1e-12)
