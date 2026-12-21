"""Tableau 계산 필드와 같은 식을 파이썬으로 — 내보내기 전에 정답지와 맞추는 데 쓴다.

언제 쓰나: :mod:`mdp.bi.tableau_export` 가 CSV 를 쓰기 전에 :func:`rmse` 같은 함수로 같은 식을
계산해
          레이크에서 직접 센 값과 맞춘다. :mod:`mdp.bi.workbook` 는 ``TABLEAU_*`` 식을 통합 문서에
          그대로 적는다.
읽고 쓰는 것: 없음.

[이유] 식이 두 곳(통합 문서, 검증)에 따로 있으면 한쪽만 고쳐졌을 때 대시보드 숫자가 조용히 틀린다.
식 문자열과
       파이썬 함수를 한 파일에 나란히 둬서 같이 고친다. 합계로만 식을 세우는 것도 같은 이유다 —
       Tableau 는
       마크마다 합계(SUM)를 먼저 내므로, 행이 어떻게 묶여도 같은 값이 나오게 CSV 에는 합계를 둔다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Final

__all__ = [
    "TABLEAU_AVG_SECONDS",
    "TABLEAU_BIAS",
    "TABLEAU_GAIN_RMSE",
    "TABLEAU_MAE",
    "TABLEAU_MATCH_RATE",
    "TABLEAU_RMSE",
    "TABLEAU_SUCCESS_RATE",
    "avg_seconds",
    "bias",
    "gain_rmse",
    "mae",
    "match_rate",
    "rmse",
    "success_rate",
]

Row = Mapping[str, float]

TABLEAU_RMSE: Final = "SQRT(SUM([sum_sq_err]) / SUM([n_rows]))"
TABLEAU_MAE: Final = "SUM([sum_abs_err]) / SUM([n_rows])"
TABLEAU_GAIN_RMSE: Final = "1 - SQRT(SUM([sum_sq_err_model]) / SUM([sum_sq_err_base]))"
TABLEAU_BIAS: Final = "[mean_return_survivors] - [mean_return_all]"
TABLEAU_SUCCESS_RATE: Final = "SUM([succeeded]) / (SUM([succeeded]) + SUM([failed]))"
TABLEAU_AVG_SECONDS: Final = "SUM([succeeded_seconds]) / SUM([succeeded])"
TABLEAU_MATCH_RATE: Final = "SUM([matched]) / SUM([n_days])"


def _sum(rows: Iterable[Row], column: str) -> float:
    return math.fsum(row[column] for row in rows)


def rmse(rows: Iterable[Row]) -> float:
    """[쓰임] 평균 제곱근 오차 — 행마다 (오차 제곱 합, 줄 수) 가 있을 때 묶은 값."""
    group = list(rows)
    return math.sqrt(_sum(group, "sum_sq_err") / _sum(group, "n_rows"))


def mae(rows: Iterable[Row]) -> float:
    """[쓰임] 평균 절대 오차."""
    group = list(rows)
    return _sum(group, "sum_abs_err") / _sum(group, "n_rows")


def gain_rmse(rows: Iterable[Row]) -> float:
    """[쓰임] 기준 모델 대비 RMSE 개선율 — 모델 RMSE 가 기준보다 얼마나 낮은가(줄 수가 같아 합만
    쓴다)."""
    group = list(rows)
    return 1.0 - math.sqrt(_sum(group, "sum_sq_err_model") / _sum(group, "sum_sq_err_base"))


def bias(row: Row) -> float:
    """[쓰임] 생존 편향 = 생존 종목 평균 수익률 − 전체 종목 평균 수익률."""
    return row["mean_return_survivors"] - row["mean_return_all"]


def success_rate(rows: Iterable[Row]) -> float:
    """[쓰임] 작업 성공률 = 성공 / (성공 + 실패). 실행 중인 줄은 끝나지 않았으니 뺀다."""
    group = list(rows)
    done = _sum(group, "succeeded")
    return done / (done + _sum(group, "failed"))


def avg_seconds(rows: Iterable[Row]) -> float:
    """[쓰임] 성공한 실행의 평균 걸린 시간(초)."""
    group = list(rows)
    return _sum(group, "succeeded_seconds") / _sum(group, "succeeded")


def match_rate(rows: Iterable[Row]) -> float:
    """[쓰임] 일치율 = 일치한 날 / 비교한 날."""
    group = list(rows)
    return _sum(group, "matched") / _sum(group, "n_days")
