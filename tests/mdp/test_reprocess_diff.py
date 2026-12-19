"""재처리 비교 시험 — 추가 · 삭제 · 칸별 변경을 세는지, 표 목록이 키와 계보 칸을 갖췄는지."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

duckdb = pytest.importorskip("duckdb")

from mdp.query.duck import latest_delta_version  # noqa: E402
from mdp.reprocess.diff import TABLES, diff_relations  # noqa: E402
from mdp.spark.docker import spark_command  # noqa: E402

OLD = "SELECT * FROM (VALUES (1, 10.0, FALSE), (2, 20.0, FALSE), (3, 30.0, FALSE)) t(k, v, flag)"
NEW = "SELECT * FROM (VALUES (1, 10.0, FALSE), (2, 20.0, TRUE), (4, 40.0, FALSE)) t(k, v, flag)"


def test_counts_added_removed_and_changed_columns() -> None:
    con: Any = duckdb.connect()
    diff = diff_relations(con, OLD, NEW, ("k",), "t", (0, 1))
    assert (diff.old_rows, diff.new_rows, diff.added, diff.removed, diff.changed) == (3, 3, 1, 1, 1)
    assert diff.changed_by_column == {"flag": 1}  # 값(v)은 그대로, 표시만 바뀜
    assert not diff.identical


def test_same_contents_are_identical() -> None:
    con: Any = duckdb.connect()
    assert diff_relations(con, OLD, OLD, ("k",)).identical


def test_composite_keys_match_rows_by_all_key_columns() -> None:
    con: Any = duckdb.connect()
    old = "SELECT * FROM (VALUES ('A', 1, 5), ('B', 1, 6)) t(symbol, d, x)"
    new = "SELECT * FROM (VALUES ('A', 1, 5), ('B', 1, 7)) t(symbol, d, x)"
    diff = diff_relations(con, old, new, ("symbol", "d"))
    assert (diff.added, diff.removed, diff.changed) == (0, 0, 1)


def test_every_table_spec_has_keys_and_lineage_columns_ignored() -> None:
    labels = {spec.label for spec in TABLES}
    assert {"silver/kr_minute_gaps", "silver/kr_minute_audit_daily"} <= labels
    assert {"gold/kr_daily_from_minutes"} <= labels
    assert all(spec.keys and "run_id" in spec.ignore for spec in TABLES)


def test_spark_steps_use_the_same_commands_as_daily_runs() -> None:
    command = spark_command("mdp.silver.kr_stocks", "--market-wide-min-minutes", "30")
    assert command[:5] == ["docker", "compose", "run", "--rm", "spark"]
    assert command[-3:] == ["mdp.silver.kr_stocks", "--market-wide-min-minutes", "30"]


def test_latest_delta_version_reads_log_file_names(tmp_path: Path) -> None:
    log = tmp_path / "_delta_log"
    log.mkdir()
    for name in ("00000000000000000000.json", "00000000000000000003.json", "x.crc"):
        (log / name).write_text("{}", encoding="utf-8")
    assert latest_delta_version(tmp_path) == 3
    with pytest.raises(FileNotFoundError):
        latest_delta_version(tmp_path / "missing")
