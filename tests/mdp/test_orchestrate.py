"""오케스트레이션 도우미 시험 — 돌릴 날 정하기, Spark 컨테이너 연결 목록.

Airflow, Docker 없이 돈다.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from mdp.orchestrate.mounts import (
    AIRFLOW_TO_ML,
    AIRFLOW_TO_SPARK,
    host_sources,
    ml_mounts,
    spark_mounts,
)
from mdp.orchestrate.window import mdp_kr_day


def test_day_param_wins_over_logical_date() -> None:
    late = datetime(2026, 10, 27, 11, 30, tzinfo=UTC)
    assert mdp_kr_day({"day": "2026-10-23"}, late) == "2026-10-23"
    for params in ({}, {"day": ""}, {"day": "  "}):
        assert mdp_kr_day(params, late) == "2026-10-27"


def test_logical_date_is_read_in_korean_time() -> None:
    # UTC 10/27 15:30 = 한국 10/28 00:30 — 한국 날짜로 돌린다.
    assert mdp_kr_day({}, datetime(2026, 10, 27, 15, 30, tzinfo=UTC)) == "2026-10-28"


def test_unknown_day_stops() -> None:
    with pytest.raises(ValueError, match="day"):
        mdp_kr_day({}, None)


def _bind(destination: str, source: str) -> dict[str, str]:
    return {"Type": "bind", "Destination": destination, "Source": source}


def test_host_sources_keeps_bind_mounts_only() -> None:
    mounts = [
        _bind("/opt/mdp/lake", "C:\\repo\\data\\lake"),
        {"Type": "volume", "Destination": "/opt/airflow/logs", "Source": "/var/lib/docker/v"},
        {"Type": "bind", "Destination": "/empty", "Source": ""},
    ]
    assert host_sources(mounts) == {"/opt/mdp/lake": "C:\\repo\\data\\lake"}


def test_spark_mounts_maps_every_path() -> None:
    sources = {inside: f"H:{inside}" for inside in AIRFLOW_TO_SPARK}
    mounts = spark_mounts(sources)
    assert ("H:/opt/mdp/lake", "/lake", "bind", False) in mounts
    assert ("H:/opt/mdp/bronze", "/lake/bronze", "bind", True) in mounts  # Bronze 는 읽기만
    assert len(mounts) == len(AIRFLOW_TO_SPARK)


def test_spark_mounts_stops_when_a_path_is_missing() -> None:
    sources = {inside: "H:" for inside in AIRFLOW_TO_SPARK if inside != "/opt/mdp/bronze"}
    with pytest.raises(RuntimeError, match="/opt/mdp/bronze"):
        spark_mounts(sources)


def test_ml_mounts_read_source_and_lake_only() -> None:
    """학습 컨테이너는 소스와 레이크를 읽기만 한다 — 쓰는 곳은 MLflow 서버뿐이다."""
    sources = {inside: f"H:{inside}" for inside in AIRFLOW_TO_SPARK}
    mounts = ml_mounts(sources)
    assert ("H:/opt/mdp/lake", "/lake", "bind", True) in mounts
    assert ("H:/opt/mdp/src", "/app/src", "bind", True) in mounts
    assert len(mounts) == len(AIRFLOW_TO_ML)
    assert all(read_only for *_, read_only in mounts)


def test_ml_mounts_stop_when_a_path_is_missing() -> None:
    with pytest.raises(RuntimeError, match="/opt/mdp/lake"):
        ml_mounts({"/opt/mdp/src": "H:/src"})
