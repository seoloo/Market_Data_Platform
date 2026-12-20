"""조회 API 경로 시험 — 키, DB, 레이크 없이 가짜 읽는 쪽을 끼운다.

경로마다 정상, 404, 422, 503 을 본다 (경로에 해당하는 것만 — /health 는 입력이 없어
404, 422 가 없다).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from mdp.api.app import MAX_DAILY_ROWS, MAX_DAILY_SPAN_DAYS, MAX_RUNS_LIMIT, create_app
from tests.mdp.api.fakes import (
    GOLD_VERSION,
    RUN_ID,
    SILVER_VERSION,
    DownStore,
    FakeDb,
    FakeLake,
    make_bar,
)


@pytest.fixture
def db() -> FakeDb:
    return FakeDb()


@pytest.fixture
def client(db: FakeDb) -> Iterator[TestClient]:
    with TestClient(create_app(db, FakeLake())) as test_client:
        yield test_client


# ---------------------------------------------------------------- /health
def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "postgres": {"ok": True, "detail": "연결됨"},
        "lake": {"ok": True, "detail": "silver/kr_minute_bars v3"},
    }


def test_health_503_names_what_is_down() -> None:
    with TestClient(create_app(DownStore("PostgreSQL 에 연결하지 못했다"), FakeLake())) as c:
        response = c.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["postgres"] == {"ok": False, "detail": "PostgreSQL 에 연결하지 못했다"}
    assert body["lake"]["ok"] is True


# ---------------------------------------------------------------- /v1/symbols
def test_symbols_ok(client: TestClient) -> None:
    response = client.get("/v1/symbols")
    assert response.status_code == 200
    assert response.json() == {
        "count": 1,
        "symbols": [
            {"symbol": "005930", "first_date": "2026-10-23", "last_date": "2026-10-27", "days": 3}
        ],
    }


def test_symbols_503_when_db_down() -> None:
    with TestClient(create_app(DownStore(), FakeLake())) as c:
        assert c.get("/v1/symbols").status_code == 503


# ---------------------------------------------------------------- /v1/daily
def test_daily_ok_with_lineage_and_string_prices(client: TestClient) -> None:
    response = client.get("/v1/daily/005930")
    assert response.status_code == 200
    body = response.json()
    assert body["gold_version"] == GOLD_VERSION
    assert body["loaded_run_id"] == str(RUN_ID)
    assert body["count"] == 3
    bar = body["bars"][0]
    # 가격은 JSON 글자 — 끝 0 도 그대로 (실수라면 101.5, 100 이 된다)
    assert bar["m_close"] == "101.50"
    assert bar["m_open"] == "100.00"
    assert bar["raw_high"] is None
    assert body["bars"][2]["m_close"] == "0.10"  # 0.1 이 0.1000000000000000055 로 새지 않는다
    assert isinstance(bar["m_volume"], int)


def test_daily_prices_are_strings_in_raw_json(client: TestClient) -> None:
    text = client.get("/v1/daily/005930").text
    assert '"m_close":"101.50"' in text.replace(" ", "")
    assert '"m_close":101.5' not in text.replace(" ", "")


def test_daily_range_filters_inclusive(client: TestClient) -> None:
    body = client.get("/v1/daily/005930?start=2026-10-26&end=2026-10-26").json()
    assert [b["trade_date"] for b in body["bars"]] == ["2026-10-26"]
    assert body["start"] == "2026-10-26" and body["end"] == "2026-10-26"


def test_daily_empty_range_is_200_not_404(client: TestClient) -> None:
    response = client.get("/v1/daily/005930?start=2020-01-01&end=2020-01-31")
    assert response.status_code == 200
    assert response.json()["count"] == 0
    assert response.json()["gold_version"] == GOLD_VERSION


def test_daily_unknown_symbol_404(client: TestClient) -> None:
    assert client.get("/v1/daily/999999").status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "/v1/daily/abc",  # 6 자리가 아니다
        "/v1/daily/00593",
        "/v1/daily/005930?start=not-a-date",
        "/v1/daily/005930?start=2026-10-27&end=2026-10-23",  # start > end
        "/v1/daily/005930?start=2020-01-01&end=2026-01-01",  # 기간 상한(1100 일) 초과
    ],
)
def test_daily_bad_input_422(client: TestClient, url: str) -> None:
    assert client.get(url).status_code == 422


def test_daily_span_limit_is_exact(client: TestClient) -> None:
    start = date(2023, 1, 1)
    ok = start + timedelta(days=MAX_DAILY_SPAN_DAYS)
    too_long = ok + timedelta(days=1)
    assert client.get(f"/v1/daily/005930?start={start}&end={ok}").status_code == 200
    assert client.get(f"/v1/daily/005930?start={start}&end={too_long}").status_code == 422


def test_daily_row_limit_422_and_asks_one_extra(client: TestClient, db: FakeDb) -> None:
    db.bars = [make_bar(date(2000, 1, 1) + timedelta(days=i)) for i in range(MAX_DAILY_ROWS + 1)]
    response = client.get("/v1/daily/005930")
    assert response.status_code == 422
    assert db.last_limit == MAX_DAILY_ROWS + 1  # 상한 + 1 줄을 요청해 '넘쳤나' 를 안다
    db.bars = db.bars[:MAX_DAILY_ROWS]
    assert client.get("/v1/daily/005930").status_code == 200  # 정확히 상한이면 통과


def test_daily_503_when_db_down() -> None:
    with TestClient(create_app(DownStore("PostgreSQL 연결 실패"), FakeLake())) as c:
        response = c.get("/v1/daily/005930")
    assert response.status_code == 503
    assert response.json() == {"detail": "PostgreSQL 연결 실패"}


# ---------------------------------------------------------------- /v1/minutes
def test_minutes_ok(client: TestClient) -> None:
    response = client.get("/v1/minutes/005930/2026-10-26")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert body["volume_total"] == 23
    assert body["silver_version"] == SILVER_VERSION
    bar = body["bars"][0]
    assert bar["close"] == "100.10"
    assert bar["cum_value"] == "123456789012"  # 큰 금액도 지수 없이 글자로
    assert bar["bar_time"] == "090000"


def test_minutes_no_such_day_404(client: TestClient) -> None:
    assert client.get("/v1/minutes/005930/2026-10-25").status_code == 404  # 일요일, 봉 없음
    assert client.get("/v1/minutes/999999/2026-10-26").status_code == 404


@pytest.mark.parametrize(
    "url",
    ["/v1/minutes/005930/20261026", "/v1/minutes/005930/2026-13-01", "/v1/minutes/12/2026-10-26"],
)
def test_minutes_bad_input_422(client: TestClient, url: str) -> None:
    assert client.get(url).status_code == 422


def test_minutes_503_when_lake_down() -> None:
    with TestClient(create_app(FakeDb(), DownStore("레이크 표가 없다"))) as c:
        assert c.get("/v1/minutes/005930/2026-10-26").status_code == 503


def test_minutes_survive_when_db_is_down() -> None:
    """DB 가 꺼져도 분봉 경로는 산다 (ADR 0013 규칙 6)."""
    with TestClient(create_app(DownStore(), FakeLake())) as c:
        assert c.get("/v1/minutes/005930/2026-10-26").status_code == 200
        assert c.get("/v1/daily/005930").status_code == 503


def test_daily_survives_when_lake_is_down() -> None:
    with TestClient(create_app(FakeDb(), DownStore())) as c:
        assert c.get("/v1/daily/005930").status_code == 200
        assert c.get("/v1/minutes/005930/2026-10-26").status_code == 503


# ---------------------------------------------------------------- /v1/runs
def test_runs_ok(client: TestClient) -> None:
    body = client.get("/v1/runs").json()
    assert body["count"] == 2
    first = body["runs"][0]
    assert first["run_id"] == str(RUN_ID)
    assert first["job"] == "serve.kr_daily"
    assert first["status"] == "succeeded"
    assert first["seconds"] == 2.57
    assert "params" not in first  # 인자 원문은 싣지 않는다


def test_runs_filter_by_job_and_limit(client: TestClient) -> None:
    body = client.get("/v1/runs?job=gold.kr_stocks&limit=5").json()
    assert [r["job"] for r in body["runs"]] == ["gold.kr_stocks"]
    assert client.get("/v1/runs?limit=1").json()["count"] == 1


def test_runs_unknown_job_404(client: TestClient) -> None:
    assert client.get("/v1/runs?job=no.such_job").status_code == 404


@pytest.mark.parametrize(
    "query",
    ["limit=0", f"limit={MAX_RUNS_LIMIT + 1}", "limit=abc", "job=Bad%20Job", "job=;drop"],
)
def test_runs_bad_input_422(client: TestClient, query: str) -> None:
    assert client.get(f"/v1/runs?{query}").status_code == 422


def test_runs_503_when_db_down() -> None:
    with TestClient(create_app(DownStore(), FakeLake())) as c:
        assert c.get("/v1/runs").status_code == 503


# ---------------------------------------------------------------- 읽기 전용, 문서
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_no_write_methods(client: TestClient, method: str) -> None:
    for path in (
        "/health",
        "/v1/symbols",
        "/v1/daily/005930",
        "/v1/runs",
        "/v1/predict/vol/005930",
    ):
        assert getattr(client, method)(path).status_code == 405


def test_openapi_documents_every_route_and_prices_as_strings(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    assert set(spec["paths"]) == {
        "/health",
        "/v1/symbols",
        "/v1/daily/{symbol}",
        "/v1/minutes/{symbol}/{day}",
        "/v1/runs",
        "/v1/predict/vol/{symbol}",
    }
    assert all(set(item) == {"get"} for item in spec["paths"].values())  # GET 만
    bar = spec["components"]["schemas"]["DailyBar"]["properties"]
    assert bar["m_close"]["type"] == "string"
