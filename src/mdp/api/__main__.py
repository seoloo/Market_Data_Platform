"""``python -m mdp.api`` — 조회 API 를 연다.

언제 쓰나: 호스트에서 ``python -m mdp.api`` (기본 127.0.0.1:58000) 또는 Compose 프로필 ``api``.
읽고 쓰는 것: 환경 변수 ``MDP_PG_DSN`` · ``MDP_LAKE_ROOT`` · ``MDP_API_HOST`` ·
              ``MDP_API_PORT``(읽기만).

[이유] 주소는 늘 127.0.0.1 이 기본이다 — 인증이 없다(ADR 0013). 컨테이너 안에서만
       ``MDP_API_HOST=0.0.0.0`` 으로 바꾸고, 호스트로는 compose 가 ``127.0.0.1:58000`` 에만 연다.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from typing import Final

from mdp.logs import log_json, setup_cli_logging

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 58000


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 — 앱을 만들어 uvicorn 으로 연다."""
    import uvicorn

    from mdp.api.app import create_app_from_env

    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.api")
    parser.add_argument("--host", default=os.environ.get("MDP_API_HOST", DEFAULT_HOST))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("MDP_API_PORT", str(DEFAULT_PORT)))
    )
    args = parser.parse_args(argv)
    log_json(event="api_start", host=args.host, port=args.port)
    uvicorn.run(create_app_from_env(), host=args.host, port=args.port, log_config=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
