"""레이크(Delta)에서 읽는 쪽 — Silver 1분봉 ``kr_minute_bars`` 를 DuckDB 로 (읽기만).

언제 쓰나: :func:`mdp.api.app.create_app_from_env` 가 만든다.
읽고 쓰는 것: ``<lake>/silver/kr_minute_bars`` Delta 표(읽기만). 레이크 위치는 ``MDP_LAKE_ROOT``.

[이유] 요청마다 DuckDB 를 새로 띄우지 않고 연결 하나를 두고 요청마다 ``cursor()`` 만 만든다 —
       delta 확장을 매번 올리면 느리다. 표 버전을 먼저 읽고 **그 버전으로** 읽는다(``version =>``) —
       응답에 적는 ``silver_version`` 이 실제로 읽은 버전과 어긋나지 않게
       (읽는 사이 Spark 가 새 버전을 써도).
       ``mdp.query.duck`` 을 쓰지 않는 까닭: 그 모듈이 ``mdp.spark`` 를 import 해서, 조회 API 가
       쓰는 쪽을 끌어오지 않는다는 계약(ADR 0013 규칙 2)을 깬다. 표 위치 규칙
       (``<lake>/silver/<표>``)만 같게 둔다.
"""

from __future__ import annotations

import os
import re
import threading
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mdp.api.schemas import MinuteBar, MinutePage
from mdp.api.store import StoreUnavailableError

if TYPE_CHECKING:
    import duckdb

__all__ = ["DuckLakeReader", "lake_root"]

DEFAULT_LAKE: Final = Path(__file__).resolve().parents[3] / "data" / "lake"
TABLE: Final = ("silver", "kr_minute_bars")
MAX_MINUTE_ROWS: Final = 2000
"""하루 상한 안전장치 — 실제 하루는 621 줄(정규장 380 + 마감 1 + 장 후 240, 2026-12-20 측정)."""
DUCKDB_THREADS: Final = 4
DUCKDB_MEMORY: Final = "2GB"


def lake_root() -> Path:
    """[쓰임] 레이크 맨 위 폴더 — ``MDP_LAKE_ROOT`` 또는 ``<저장소>/data/lake`` (Git 밖)."""
    from_env = os.environ.get("MDP_LAKE_ROOT")
    return Path(from_env) if from_env else DEFAULT_LAKE


def _latest_version(table_dir: Path) -> int:
    """[쓰임] ``_delta_log/<번호>.json`` 중 가장 큰 번호 — 로그 파일 이름만 본다."""
    log = table_dir / "_delta_log"
    versions = [int(p.stem) for p in log.glob("*.json") if re.fullmatch(r"\d+", p.stem)]
    if not versions:
        raise StoreUnavailableError("레이크 표가 없다 (silver/kr_minute_bars)")
    return max(versions)


class DuckLakeReader:
    """[쓰임] :class:`mdp.api.store.LakeReader` 의 DuckDB + Delta 구현."""

    def __init__(self, root: Path) -> None:
        self._table_dir = root.joinpath(*TABLE)
        self._lock = threading.Lock()
        self._con: duckdb.DuckDBPyConnection | None = None

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        """[쓰임] 요청마다 쓸 cursor — 연결은 처음 쓸 때 한 번 만든다(delta 확장을 올림)."""
        import duckdb

        with self._lock:
            if self._con is None:
                try:
                    con = duckdb.connect()
                    con.execute("INSTALL delta")  # 이미 받았으면 아무 일도 하지 않는다
                    con.execute("LOAD delta")
                    con.execute(f"SET threads = {DUCKDB_THREADS}")
                    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY}'")
                except duckdb.Error as exc:
                    raise StoreUnavailableError(
                        f"DuckDB 를 켜지 못했다 ({type(exc).__name__})"
                    ) from exc
                self._con = con
            return self._con.cursor()

    def ping(self) -> str:
        version = _latest_version(self._table_dir)
        return f"{'/'.join(TABLE)} v{version}"

    def minutes(self, symbol: str, day: date) -> MinutePage | None:
        import duckdb

        version = _latest_version(self._table_dir)
        path = self._table_dir.as_posix().replace("'", "''")
        sql = (
            "SELECT bar_time, minute_of_day, session, open, high, low, close, volume, cum_value"
            f" FROM delta_scan('{path}', version => {version})"
            " WHERE symbol = ? AND trade_date = ? ORDER BY minute_of_day LIMIT ?"
        )
        try:
            cursor = self._cursor()
            try:
                result = cursor.execute(sql, [symbol, day, MAX_MINUTE_ROWS])
                columns = [c[0] for c in result.description]
                rows = [dict(zip(columns, row, strict=True)) for row in result.fetchall()]
            finally:
                cursor.close()
        except duckdb.Error as exc:
            raise StoreUnavailableError(f"레이크에서 읽지 못했다 ({type(exc).__name__})") from exc
        if not rows:
            return None
        return MinutePage(
            bars=[MinuteBar.model_validate(row) for row in rows], silver_version=version
        )
