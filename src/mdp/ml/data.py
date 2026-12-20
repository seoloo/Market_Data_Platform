"""특징 표 읽기 — DuckDB 로 Delta 버전을 고정해 읽는다 (쓰기는 Spark, 읽기는 DuckDB, ADR 0003).

언제 쓰나: 학습(:mod:`mdp.ml.train`)이 시작할 때 :func:`read_features` 한 번.
읽고 쓰는 것: ``<레이크>/gold/kr_vol_features`` Delta 표(읽기만). 레이크 위치는 ``MDP_LAKE_ROOT``.

[이유] 표 버전을 먼저 알아내 **그 버전으로** 읽는다(``version =>``). 학습 중 Spark 가 새 버전을 써도
       MLflow 에 적은 버전과 실제로 읽은 버전이 같다(ADR 0013 분봉 경로와 같은 방식).
       ``mdp.spark`` 는 import 하지 않는다(import-linter 계약) — 레이크 위치 규칙만 같다.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mdp.ml.schema import FEATURE_COLUMNS, FEATURE_TABLE_PARTS, LABEL_COLUMN

if TYPE_CHECKING:
    import duckdb
    import numpy as np
    from numpy.typing import NDArray

__all__ = ["DataError", "FeatureData", "lake_root", "latest_version", "read_features"]

DEFAULT_LAKE: Final = Path(__file__).resolve().parents[3] / "data" / "lake"
DUCKDB_THREADS: Final = 4
DUCKDB_MEMORY: Final = "4GB"


class DataError(Exception):
    """[쓰임] 특징 표를 읽을 수 없거나 모양이 기대와 다르다 — 학습을 멈춘다(fail-closed)."""


def lake_root() -> Path:
    """[쓰임] 레이크 맨 위 폴더 — ``MDP_LAKE_ROOT`` 또는 ``<저장소>/data/lake`` (Git 밖)."""
    from_env = os.environ.get("MDP_LAKE_ROOT")
    return Path(from_env) if from_env else DEFAULT_LAKE


def feature_table_dir(root: Path) -> Path:
    """[쓰임] 특징 표 폴더."""
    return root.joinpath(*FEATURE_TABLE_PARTS)


def latest_version(table_dir: Path) -> int:
    """[쓰임] ``_delta_log/<번호>.json`` 중 가장 큰 번호 — 로그 파일 이름만 본다. 표가 없으면
    DataError."""
    log = table_dir / "_delta_log"
    versions = [int(p.stem) for p in log.glob("*.json") if re.fullmatch(r"\d+", p.stem)]
    if not versions:
        raise DataError(f"특징 표가 없다: {table_dir}")
    return max(versions)


@dataclass(frozen=True)
class FeatureData:
    """[쓰임] 특징 표 한 버전 전체 — (종목, 날짜) 순으로 정렬돼 있다.

    ``features`` 는 ``(줄 수, 열 수)`` 실수 행렬(열 순서는 :data:`mdp.ml.schema.FEATURE_COLUMNS`),
    ``label`` 은 정답(없으면 NaN), ``trade_date`` 는 ``datetime64[D]``."""

    symbols: NDArray[np.str_]
    trade_date: NDArray[np.datetime64]
    features: NDArray[np.float64]
    label: NDArray[np.float64]
    feature_version: int
    silver_version: int

    def __len__(self) -> int:
        return int(self.label.shape[0])

    def complete(self) -> NDArray[np.bool_]:
        """[쓰임] 특징 열이 모두 있고 정답도 있는 줄 — 학습, 평가에 쓰는 줄."""
        import numpy as np

        return np.asarray(
            np.isfinite(self.features).all(axis=1) & np.isfinite(self.label), dtype=np.bool_
        )


def _connect() -> duckdb.DuckDBPyConnection:
    import duckdb

    try:
        con = duckdb.connect()
        con.execute("INSTALL delta")  # 이미 받았으면 아무 일도 하지 않는다
        con.execute("LOAD delta")
        con.execute(f"SET threads = {DUCKDB_THREADS}")
        con.execute(f"SET memory_limit = '{DUCKDB_MEMORY}'")
    except duckdb.Error as exc:
        raise DataError(f"DuckDB 를 켜지 못했다 ({type(exc).__name__}: {exc})") from exc
    return con


def read_features(root: Path | None = None, version: int | None = None) -> FeatureData:
    """[쓰임] 특징 표를 ``version``(없으면 지금 가장 새 버전)으로 읽어 :class:`FeatureData` 로.
    Silver 버전은 표 안의 ``silver_version`` 열에서 읽고, 하나가 아니면 DataError."""
    import duckdb
    import numpy as np

    table_dir = feature_table_dir(root if root is not None else lake_root())
    pinned = latest_version(table_dir) if version is None else version
    path = table_dir.as_posix().replace("'", "''")
    columns = ", ".join((*FEATURE_COLUMNS, LABEL_COLUMN))
    source = f"delta_scan('{path}', version => {int(pinned)})"
    con = _connect()
    try:
        result = con.execute(
            f"SELECT symbol, trade_date, {columns} FROM {source} ORDER BY symbol, trade_date"
        ).fetchnumpy()
        silver = con.execute(f"SELECT DISTINCT silver_version FROM {source}").fetchall()
    except duckdb.Error as exc:
        raise DataError(f"특징 표를 읽지 못했다 ({type(exc).__name__}: {exc})") from exc
    finally:
        con.close()
    if len(silver) != 1:
        raise DataError(f"특징 표 안 Silver 버전이 하나가 아니다: {sorted(s[0] for s in silver)}")

    def column(name: str) -> NDArray[np.float64]:
        return np.asarray(np.ma.filled(result[name].astype(np.float64), np.nan), dtype=np.float64)

    features = np.column_stack([column(name) for name in FEATURE_COLUMNS])
    return FeatureData(
        symbols=np.asarray(result["symbol"], dtype=np.str_),
        trade_date=np.asarray(result["trade_date"]).astype("datetime64[D]"),
        features=features,
        label=column(LABEL_COLUMN),
        feature_version=int(pinned),
        silver_version=int(silver[0][0]),
    )
