"""모든 시험 공통 안전장치 — 시험이 진짜 원천(한국투자증권 Open API 등)에 닿지 못하게.

진짜 네트워크 전송(``httpx.HTTPTransport``)을 막는다 — 가짜 전송(``MockTransport``)은 된다.
시험이 실수로 진짜 접속 창구를 만들어도 요청이 나가지 않고 바로 실패한다. 키 · 요청 한도 · 계정이
시험에 섞이지 않게 하려는 것이다.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest


class RealNetworkBlockedError(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def blocked(self: Any, request: httpx.Request) -> httpx.Response:
        raise RealNetworkBlockedError(f"시험에서 진짜 네트워크 금지: {request.url.host}")

    async def blocked_async(self: Any, request: httpx.Request) -> httpx.Response:
        raise RealNetworkBlockedError(f"시험에서 진짜 네트워크 금지: {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", blocked)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", blocked_async)
    yield
