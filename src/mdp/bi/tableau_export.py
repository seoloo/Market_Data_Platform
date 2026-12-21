"""``python -m mdp.bi.tableau_export`` — Tableau 대시보드용 집계 CSV 를 만든다 (ADR 0015).

언제 쓰나: 대시보드 데이터를 새로 만들 때. 호스트에서는 ``--only survivorship,quality``(numpy,
mlflow 없이),
          변동성 평가까지 모두는 이미지 ``mdp-ml`` 안에서(``docker compose --profile db --profile
          ml run --rm
          tableau-export``, MLflow 서버 필요).
읽고 쓰는 것:
- 읽기: ``<레이크>/gold/kr_survivorship_yearly``, ``kr_daily_from_minutes``,
``kr_price_source_check``(Delta,
  버전 고정, DuckDB), PostgreSQL ``pipeline_runs``, MLflow 별칭 ``champion`` 과
  ``gold/kr_vol_features``.
- 쓰기: ``--out`` 폴더(기본 ``tableau/data``, Git 밖)의 CSV 와 ``manifest.json``.

[이유] Tableau Public 에 올린 데이터는 누구나 내려받는다. 실제 시세의 재배포 조건이 확인되지
않았으므로
       (ADR 0011, 0012) **종목별 일별 가격, 거래량, 종목 코드는 CSV 에 넣지 않는다** — 연도, 월,
       구간, 작업
       단위 집계만 쓴다. 쓰기 전에 (1) 종목 코드 모양, 가격 열 이름이 없는지 훑고, (2) Tableau
       계산 필드와 같은
       식(:mod:`mdp.bi.formulas`)을 CSV 합계에 적용한 값이 레이크, DB 에서 직접 센 정답지와 같은지
       맞춰 보고,
       하나라도 다르면 아무 파일도 쓰지 않고 멈춘다. ``mdp.spark`` 는 import 하지 않는다(Spark 는
       쓰는 쪽,
       ADR 0003) — 표 위치 규칙만 같다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from mdp.bi import formulas
from mdp.logs import log_json, setup_cli_logging

if TYPE_CHECKING:
    import duckdb

__all__ = [
    "Check",
    "ExportError",
    "GuardError",
    "Table",
    "guard_public",
    "main",
    "run_export",
]

REPO_ROOT: Final = Path(__file__).resolve().parents[3]
DEFAULT_OUT: Final = REPO_ROOT / "tableau" / "data"
DEFAULT_LAKE: Final = REPO_ROOT / "data" / "lake"
SECTIONS: Final = ("survivorship", "quality", "vol")
DOCUMENTED_ROWS: Final = {
    "kr_survivorship_yearly": 18,
    "kr_daily_from_minutes": 753,
    "kr_price_source_check": 5724,
}
"""사용자가 정한 문서 숫자(README, KR_UNIVERSE) — 레이크가 이와 다르면 문서와 대시보드가 어긋난
것이라 멈춘다."""
FORBIDDEN_COLUMNS: Final = frozenset(
    {"symbol", "ticker", "close", "open", "high", "low", "volume", "price", "trade_date", "date"}
)
SYMBOL_CODE: Final = re.compile(r"^\d{6}$")
FLOAT_TOLERANCE: Final = 1e-9

RESULT_LABELS: Final = {
    "match_raw": "원주가와 같음",
    "match_adjusted": "수정주가와 같음",
    "price_basis_differs": "가격 기준 다름",
    "no_daily": "일봉 없음",
    "no_closing_bar": "마감 봉 없음",
    "other": "그 밖",
}
GROUP_ALL: Final = "전체 종목"
GROUP_SURVIVORS: Final = "생존 종목"
MODEL_LABELS: Final = {"model": "모델", "ewma": "EWMA", "prior_20d": "직전 20일"}
BASELINES: Final = ("ewma", "prior_20d")


class ExportError(Exception):
    """[쓰임] 정답지와 다르거나 레이크, DB 를 읽을 수 없다 — 파일을 쓰지 않고
    멈춘다(fail-closed)."""


class GuardError(ExportError):
    """[쓰임] 공개하면 안 되는 모양(종목 코드, 가격 열)이 CSV 에 들어가려 한다."""


@dataclass(frozen=True)
class Table:
    """[쓰임] CSV 한 장 — 이름, 열 이름, 줄."""

    name: str
    columns: tuple[str, ...]
    rows: Sequence[tuple[object, ...]]

    def dicts(self) -> list[dict[str, Any]]:
        """[쓰임] 줄을 열 이름으로 찾을 수 있게."""
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


@dataclass(frozen=True)
class Check:
    """[쓰임] 정답지 대조 한 건 — 기대값, 실제값, 허용 오차."""

    name: str
    expected: float
    actual: float
    tolerance: float = FLOAT_TOLERANCE

    @property
    def ok(self) -> bool:
        return math.isclose(self.expected, self.actual, rel_tol=0.0, abs_tol=self.tolerance)


@dataclass
class Built:
    """[쓰임] 한 영역에서 나온 표, 대조, 매니페스트에 남길 값."""

    tables: list[Table] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- 레이크 읽기
def lake_root() -> Path:
    """[쓰임] 레이크 위치 — ``MDP_LAKE_ROOT`` 또는 ``<저장소>/data/lake``."""
    from_env = os.environ.get("MDP_LAKE_ROOT")
    return Path(from_env) if from_env else DEFAULT_LAKE


def delta_version(table_dir: Path) -> int:
    """[쓰임] ``_delta_log/<번호>.json`` 중 가장 큰 번호."""
    versions = [
        int(p.stem)
        for p in (table_dir / "_delta_log").glob("*.json")
        if re.fullmatch(r"\d+", p.stem)
    ]
    if not versions:
        raise ExportError(f"Delta 표가 없다: {table_dir}")
    return max(versions)


def _connect() -> duckdb.DuckDBPyConnection:
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL delta")
    con.execute("LOAD delta")
    con.execute("SET threads = 4")
    return con


class Lake:
    """[쓰임] Gold 표를 **버전을 고정해** 읽는 DuckDB 창구 — 한 번의 내보내기 동안 표마다 한
    버전."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.con = _connect()
        self.versions: dict[str, int] = {}

    def source(self, name: str) -> str:
        """[쓰임] ``delta_scan('경로', version => N)`` — 처음 부를 때 버전을 정하고 그 뒤로 같은
        버전."""
        table_dir = self.root / "gold" / name
        if name not in self.versions:
            self.versions[name] = delta_version(table_dir)
        path = table_dir.as_posix().replace("'", "''")
        return f"delta_scan('{path}', version => {self.versions[name]})"

    def query(self, sql: str) -> list[tuple[Any, ...]]:
        import duckdb

        try:
            return self.con.execute(sql).fetchall()
        except duckdb.Error as exc:
            raise ExportError(f"레이크를 읽지 못했다 ({type(exc).__name__}: {exc})") from exc


def _require_rows(name: str, actual: int) -> Check:
    return Check(f"문서 줄 수 {name}", float(DOCUMENTED_ROWS[name]), float(actual), 0.0)


# ---------------------------------------------------------------- 영역 1: 생존 편향
def build_survivorship(lake: Lake) -> Built:
    """[쓰임] ``gold/kr_survivorship_yearly``(18 줄) → 해마다 표와, 전체/생존을 겹쳐 그리기 쉬운
    긴 표."""
    src = lake.source("kr_survivorship_yearly")
    cols = (
        "year, members_at_start, delisted_in_year, survivors, excluded_tiny_price, "
        "mean_return_all, mean_return_survivors, median_return_all, median_return_survivors, "
        "survivorship_bias"
    )
    raw = lake.query(f"SELECT {cols} FROM {src} ORDER BY year")
    names = tuple(c.strip() for c in cols.split(","))
    yearly = Table("survivorship_yearly", names, [tuple(r) for r in raw])
    long_rows: list[tuple[object, ...]] = []
    for r in yearly.dicts():
        long_rows.append((r["year"], GROUP_ALL, r["mean_return_all"], r["median_return_all"]))
        long_rows.append(
            (r["year"], GROUP_SURVIVORS, r["mean_return_survivors"], r["median_return_survivors"])
        )
    returns = Table(
        "survivorship_returns", ("year", "group", "mean_return", "median_return"), long_rows
    )
    built = Built(tables=[yearly, returns])
    built.checks.append(_require_rows("kr_survivorship_yearly", len(raw)))
    for r in yearly.dicts():
        built.checks.append(
            Check(
                f"생존 편향 {r['year']} (계산 필드 vs Gold 열)",
                float(r["survivorship_bias"]),
                formulas.bias(r),
            )
        )
    by_year = {r["year"]: r for r in yearly.dicts()}
    built.checks.append(
        Check(
            "생존 편향 2010 %p (KR_UNIVERSE 문서 표 +6.29)",
            6.29,
            round(formulas.bias(by_year[2010]) * 100, 2),
            0.0,
        )
    )
    built.meta = {
        "years": [min(by_year), max(by_year)],
        "delta_version": lake.versions["kr_survivorship_yearly"],
        "rows": len(raw),
    }
    return built


# ---------------------------------------------------------------- 영역 2: 데이터 품질
JOB_SQL: Final = (
    "SELECT job, status, EXTRACT(EPOCH FROM (finished_at - started_at)) FROM pipeline_runs"
)


def fetch_pipeline_runs(dsn: str) -> list[tuple[str, str, float | None]]:
    """[쓰임] 실행 기록 줄마다 (작업, 상태, 걸린 초). 다른 열(인자, 호스트, 오류 글)은 읽지
    않는다."""
    import psycopg

    try:
        with psycopg.connect(dsn, connect_timeout=10) as conn:
            return [
                (str(job), str(status), None if sec is None else float(sec))
                for job, status, sec in conn.execute(JOB_SQL).fetchall()
            ]
    except psycopg.Error as exc:
        raise ExportError(f"실행 기록을 읽지 못했다 ({type(exc).__name__}: {exc})") from exc


def aggregate_jobs(runs: Sequence[tuple[str, str, float | None]]) -> Table:
    """[쓰임] 작업마다 실행 수, 성공, 실패, 실행 중, 성공한 실행의 걸린 시간 합."""
    acc: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for job, status, seconds in runs:
        entry = acc[job]
        entry["runs"] += 1
        if status in ("succeeded", "failed", "running"):
            entry[status] += 1
        if status == "succeeded" and seconds is not None:
            entry["succeeded_seconds"] += seconds
    cols = ("job", "runs", "succeeded", "failed", "running", "succeeded_seconds")
    rows = [
        (
            job,
            int(e["runs"]),
            int(e["succeeded"]),
            int(e["failed"]),
            int(e["running"]),
            round(e["succeeded_seconds"], 3),
        )
        for job, e in sorted(acc.items())
    ]
    return Table("job_runs", cols, rows)


def build_quality(lake: Lake, pg_dsn: str | None) -> Built:
    """[쓰임] 작업 실행 기록, 분봉 ↔ 일봉 대사 결과, 두 출처 종가 일치를 집계 표로."""
    if not pg_dsn:
        raise ExportError("MDP_PG_DSN 이 없다 — 작업 실행 기록(pipeline_runs)을 읽을 수 없다")
    built = Built()

    runs = fetch_pipeline_runs(pg_dsn)
    jobs = aggregate_jobs(runs)
    built.tables.append(jobs)
    job_rows = jobs.dicts()
    for status, column in (
        ("succeeded", "succeeded"),
        ("failed", "failed"),
        ("running", "running"),
    ):
        built.checks.append(
            Check(
                f"작업 실행 수 {status} (CSV 합 vs 줄 센 값)",
                float(sum(1 for _, s, _ in runs if s == status)),
                float(sum(r[column] for r in job_rows)),
                0.0,
            )
        )
    finished = [r for r in runs if r[1] in ("succeeded", "failed")]
    built.checks.append(
        Check(
            "작업 성공률 전체 (계산 필드 vs 직접 센 값)",
            sum(1 for _, s, _ in finished if s == "succeeded") / len(finished),
            formulas.success_rate(
                {k: float(v) for k, v in r.items() if k != "job"} for r in job_rows
            ),
        )
    )
    for r in job_rows:
        job_done = [x for x in runs if x[0] == r["job"] and x[1] in ("succeeded", "failed")]
        if job_done:
            built.checks.append(
                Check(
                    f"작업 성공률 {r['job']}",
                    sum(1 for _, s, _ in job_done if s == "succeeded") / len(job_done),
                    formulas.success_rate([{k: float(v) for k, v in r.items() if k != "job"}]),
                )
            )
        ok_seconds = [
            sec for j, s, sec in runs if j == r["job"] and s == "succeeded" and sec is not None
        ]
        if ok_seconds:
            built.checks.append(
                Check(
                    f"평균 걸린 시간 {r['job']} (초)",
                    math.fsum(ok_seconds) / len(ok_seconds),
                    formulas.avg_seconds([{k: float(v) for k, v in r.items() if k != "job"}]),
                    1e-3,
                )
            )

    recon_src = lake.source("kr_daily_from_minutes")
    recon_raw = lake.query(
        f"SELECT strftime(trade_date, '%Y-%m'), result, count(*) FROM {recon_src} "
        "GROUP BY 1, 2 ORDER BY 1, 2"
    )
    unknown = {r for _, r, _ in recon_raw} - set(RESULT_LABELS)
    if unknown:
        raise ExportError(f"모르는 대사 결과 이름: {sorted(unknown)}")
    recon = Table(
        "recon_result",
        ("month", "result", "result_label", "n_days"),
        [(m, r, RESULT_LABELS[r], int(n)) for m, r, n in recon_raw],
    )
    built.tables.append(recon)
    total = int(lake.query(f"SELECT count(*) FROM {recon_src}")[0][0])
    built.checks.append(_require_rows("kr_daily_from_minutes", total))
    built.checks.append(
        Check(
            "대사 줄 수 (CSV 합 vs 표 줄 수)",
            float(total),
            float(sum(r["n_days"] for r in recon.dicts())),
            0.0,
        )
    )
    for result, count in lake.query(f"SELECT result, count(*) FROM {recon_src} GROUP BY 1"):
        built.checks.append(
            Check(
                f"대사 결과 {result} 날 수",
                float(count),
                float(sum(r["n_days"] for r in recon.dicts() if r["result"] == result)),
                0.0,
            )
        )

    chk_src = lake.source("kr_price_source_check")
    chk_raw = lake.query(
        f"SELECT year(trade_date), count(*), sum(same::int), sum(volume_same::int), "
        f"sum(close_rounded::int), sum(volume_rounded::int) FROM {chk_src} GROUP BY 1 ORDER BY 1"
    )
    source = Table(
        "source_check",
        ("year", "n_days", "matched", "volume_matched", "close_rounded", "volume_rounded"),
        [tuple(r) for r in chk_raw],
    )
    built.tables.append(source)
    chk_total = int(lake.query(f"SELECT count(*) FROM {chk_src}")[0][0])
    built.checks.append(_require_rows("kr_price_source_check", chk_total))
    built.checks.append(
        Check(
            "종가 일치율 전체 (계산 필드 vs 직접 센 값)",
            float(lake.query(f"SELECT avg(same::int) FROM {chk_src}")[0][0]),
            formulas.match_rate({k: float(v) for k, v in r.items()} for r in source.dicts()),
        )
    )
    for year, rate in lake.query(
        f"SELECT year(trade_date), avg(same::int) FROM {chk_src} GROUP BY 1"
    ):
        built.checks.append(
            Check(
                f"종가 일치율 {year}",
                float(rate),
                formulas.match_rate(
                    [
                        {k: float(v) for k, v in r.items()}
                        for r in source.dicts()
                        if r["year"] == year
                    ]
                ),
            )
        )
    built.meta = {
        "pipeline_runs": len(runs),
        "jobs": len(job_rows),
        "recon_days": total,
        "recon_delta_version": lake.versions["kr_daily_from_minutes"],
        "source_check_days": chk_total,
        "source_check_delta_version": lake.versions["kr_price_source_check"],
        "close_matched": int(sum(r[2] for r in chk_raw)),
    }
    return built


# ---------------------------------------------------------------- 영역 3: 변동성 예측 평가
def build_vol(root: Path, mlflow_uri: str) -> Built:
    """[쓰임] champion 의 시험 구간 평가 → 월별, 분위별 오차 합계 표와 개선율 표."""
    from mdp.bi import vol_eval

    evaluation = vol_eval.evaluate_champion(root, mlflow_uri)
    built = Built()

    def long_table(
        name: str, key_col: str, sums: list[vol_eval.GroupSums], label: Callable[[str], str]
    ) -> Table:
        rows = [
            (label(s.key), MODEL_LABELS[s.model], s.n_rows, s.sum_sq_err, s.sum_abs_err)
            for s in sums
        ]
        return Table(name, (key_col, "model", "n_rows", "sum_sq_err", "sum_abs_err"), rows)

    def gain_table(
        name: str, key_col: str, sums: list[vol_eval.GroupSums], label: Callable[[str], str]
    ) -> Table:
        index = {(s.key, s.model): s for s in sums}
        rows: list[tuple[object, ...]] = []
        for key in sorted({s.key for s in sums}):
            for base in BASELINES:
                m, b = index[(key, "model")], index[(key, base)]
                rows.append((label(key), MODEL_LABELS[base], m.n_rows, m.sum_sq_err, b.sum_sq_err))
        return Table(
            name, (key_col, "baseline", "n_rows", "sum_sq_err_model", "sum_sq_err_base"), rows
        )

    month_label: Callable[[str], str] = str
    bucket_label: Callable[[str], str] = evaluation.bucket_labels.__getitem__
    tables = [
        long_table("vol_month", "month", evaluation.monthly, month_label),
        long_table("vol_bucket", "bucket", evaluation.bucketed, bucket_label),
        gain_table("vol_gain_month", "month", evaluation.monthly, month_label),
        gain_table("vol_gain_bucket", "bucket", evaluation.bucketed, bucket_label),
    ]
    built.tables.extend(tables)

    # 정답지 1: 계산 필드를 월별, 분위별 합계에 적용한 값 = 줄 전체에서 직접 센 값
    for sums, labeler in ((evaluation.monthly, month_label), (evaluation.bucketed, bucket_label)):
        for s in sums:
            rows = [
                {
                    "n_rows": float(s.n_rows),
                    "sum_sq_err": s.sum_sq_err,
                    "sum_abs_err": s.sum_abs_err,
                }
            ]
            direct = evaluation.answer_by_group[(s.key, s.model)]
            built.checks.append(
                Check(
                    f"RMSE {labeler(s.key)} {MODEL_LABELS[s.model]}",
                    direct["rmse"],
                    formulas.rmse(rows),
                )
            )
            built.checks.append(
                Check(
                    f"MAE {labeler(s.key)} {MODEL_LABELS[s.model]}",
                    direct["mae"],
                    formulas.mae(rows),
                )
            )
    # 정답지 2: 시험 구간 전체 RMSE — 월별 합계로 다시 묶은 값, MLflow 실행 지표, ADR 0014 숫자
    for model in vol_eval.MODELS:
        month_rows = [
            {"n_rows": float(s.n_rows), "sum_sq_err": s.sum_sq_err, "sum_abs_err": s.sum_abs_err}
            for s in evaluation.monthly
            if s.model == model
        ]
        bucket_rows = [
            {"n_rows": float(s.n_rows), "sum_sq_err": s.sum_sq_err, "sum_abs_err": s.sum_abs_err}
            for s in evaluation.bucketed
            if s.model == model
        ]
        overall = formulas.rmse(month_rows)
        built.checks.append(
            Check(
                f"시험 RMSE {MODEL_LABELS[model]} (월 합계 vs 줄 전체)",
                evaluation.answer_overall[model]["rmse"],
                overall,
            )
        )
        built.checks.append(
            Check(
                f"시험 RMSE {MODEL_LABELS[model]} (분위 합계 vs 줄 전체)",
                evaluation.answer_overall[model]["rmse"],
                formulas.rmse(bucket_rows),
            )
        )
        built.checks.append(
            Check(
                f"시험 RMSE {MODEL_LABELS[model]} (MLflow 실행 지표)",
                evaluation.mlflow_rmse[model],
                overall,
                1e-6,
            )
        )
        built.checks.append(
            Check(
                f"시험 RMSE {MODEL_LABELS[model]} (ADR 0014 소수 넷)",
                vol_eval.ADR_TEST_RMSE[model],
                round(overall, 4),
                0.0,
            )
        )
        built.checks.append(
            Check(
                f"시험 MAE {MODEL_LABELS[model]} (월 합계 vs 줄 전체)",
                evaluation.answer_overall[model]["mae"],
                formulas.mae(month_rows),
            )
        )
    # 정답지 3: 개선율
    gain_rows = {t.name: t.dicts() for t in tables if t.name.startswith("vol_gain")}
    for name, rows_for in gain_rows.items():
        for base in BASELINES:
            for r in [x for x in rows_for if x["baseline"] == MODEL_LABELS[base]]:
                key_col = "month" if name.endswith("month") else "bucket"
                key = next(
                    k
                    for k in (
                        {
                            s.key
                            for s in (
                                evaluation.monthly if key_col == "month" else evaluation.bucketed
                            )
                        }
                    )
                    if (month_label if key_col == "month" else bucket_label)(k) == r[key_col]
                )
                direct_gain = 1.0 - (
                    evaluation.answer_by_group[(key, "model")]["rmse"]
                    / evaluation.answer_by_group[(key, base)]["rmse"]
                )
                built.checks.append(
                    Check(
                        f"개선율 {r[key_col]} 대 {MODEL_LABELS[base]}",
                        direct_gain,
                        formulas.gain_rmse(
                            [{k: float(r[k]) for k in ("sum_sq_err_model", "sum_sq_err_base")}]
                        ),
                    )
                )
    overall_gain = {
        base: formulas.gain_rmse(
            [
                {
                    "sum_sq_err_model": float(r["sum_sq_err_model"]),
                    "sum_sq_err_base": float(r["sum_sq_err_base"]),
                }
                for r in gain_rows["vol_gain_month"]
                if r["baseline"] == MODEL_LABELS[base]
            ]
        )
        for base in BASELINES
    }
    built.meta = {
        **evaluation.meta,
        "rmse": {m: evaluation.answer_overall[m]["rmse"] for m in vol_eval.MODELS},
        "mae": {m: evaluation.answer_overall[m]["mae"] for m in vol_eval.MODELS},
        "gain_rmse": overall_gain,
        "bucket_labels": evaluation.bucket_labels,
        "adr_0014_rmse": vol_eval.ADR_TEST_RMSE,
    }
    return built


# ---------------------------------------------------------------- 공개 점검, 쓰기
def guard_public(tables: Sequence[Table]) -> None:
    """[쓰임] 공개하면 안 되는 모양을 훑는다 — 가격, 거래량, 날짜 열 이름, 6 자리 종목 코드 값.
    [이유] 집계 코드가 바뀌다 종목별 줄이 섞여 들어가는 일을 CSV 가 만들어지기 전에 막는다(ADR
    0015)."""
    for table in tables:
        banned = FORBIDDEN_COLUMNS & {c.lower() for c in table.columns}
        if banned:
            raise GuardError(f"{table.name}: 공개하지 않는 열 이름 {sorted(banned)}")
        for row in table.rows:
            for value in row:
                if isinstance(value, str) and SYMBOL_CODE.fullmatch(value):
                    raise GuardError(f"{table.name}: 종목 코드 모양의 값 {value!r}")


def verify(checks: Sequence[Check]) -> None:
    """[쓰임] 대조를 모두 로그에 남기고, 하나라도 다르면 :class:`ExportError`."""
    failed = [c for c in checks if not c.ok]
    log_json(event="checks", total=len(checks), failed=len(failed))
    for c in failed:
        log_json(event="check_failed", name=c.name, expected=c.expected, actual=c.actual)
    if failed:
        raise ExportError(
            f"정답지와 다른 값 {len(failed)} 건 — 파일을 쓰지 않았다: {failed[0].name}"
        )


def write_csv(table: Table, folder: Path) -> dict[str, Any]:
    """[쓰임] CSV 한 장을 쓴다(UTF-8 BOM — Tableau 가 한글을 바로 읽게). 이름, 줄 수, SHA-256 을
    돌려준다."""
    path = folder / f"{table.name}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(table.columns)
        for row in table.rows:
            writer.writerow([repr(v) if isinstance(v, float) else v for v in row])
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"file": path.name, "rows": len(table.rows), "sha256": digest}


def run_export(
    out: Path,
    sections: Sequence[str],
    root: Path,
    pg_dsn: str | None,
    mlflow_uri: str | None,
) -> dict[str, Any]:
    """[쓰임] 영역마다 만들고, 공개 점검과 정답지 대조를 모두 통과한 뒤에만 CSV 를 쓴다."""
    lake = Lake(root)
    built: list[Built] = []
    if "survivorship" in sections:
        built.append(build_survivorship(lake))
    if "quality" in sections:
        built.append(build_quality(lake, pg_dsn))
    if "vol" in sections:
        if not mlflow_uri:
            raise ExportError("MDP_MLFLOW_URI 가 없다 — 변동성 평가를 만들 수 없다")
        built.append(build_vol(root, mlflow_uri))
    tables = [t for b in built for t in b.tables]
    guard_public(tables)
    verify([c for b in built for c in b.checks])

    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    )
    manifest.setdefault("files", {})
    manifest.setdefault("sections", {})
    manifest["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    manifest["delta_versions"] = {**manifest.get("delta_versions", {}), **lake.versions}
    for table in tables:
        manifest["files"][table.name] = write_csv(table, out)
    for section, b in zip([s for s in SECTIONS if s in sections], built, strict=True):
        manifest["sections"][section] = {**b.meta, "checks": len(b.checks)}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    log_json(event="exported", out=str(out), files=sorted(t.name for t in tables))
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행."""
    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.bi.tableau_export")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--only", default=",".join(SECTIONS), help="쉼표로 영역 고르기: survivorship, quality, vol"
    )
    parser.add_argument("--pg-dsn", default=os.environ.get("MDP_PG_DSN"))
    parser.add_argument("--mlflow-uri", default=os.environ.get("MDP_MLFLOW_URI"))
    args = parser.parse_args(argv)
    sections = [s.strip() for s in args.only.split(",") if s.strip()]
    bad = set(sections) - set(SECTIONS)
    if bad:
        parser.error(f"모르는 영역: {sorted(bad)}")
    try:
        run_export(args.out, sections, lake_root(), args.pg_dsn, args.mlflow_uri)
    except ExportError as exc:
        log_json(event="export_failed", reason=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
