"""한 줄 JSON 로그 — 모든 명령이 같은 모양으로 남긴다.

언제 쓰나: 명령줄 진입점이 시작할 때 :func:`setup_cli_logging` 한 번, 그 뒤 :func:`log_json`.
읽고 쓰는 것: 표준 출력(읽기 없음).

[이유] 사람이 읽고, 오케스트레이터(Airflow)도 같은 줄을 그대로 읽는다 — 로그 모양이 명령마다 다르면
       '어디까지 했나' 를 기계가 가려낼 수 없다.
"""

from __future__ import annotations

import json
import logging
import sys

__all__ = ["log_json", "setup_cli_logging"]

log = logging.getLogger("mdp")


def log_json(**fields: object) -> None:
    """[쓰임] 한 줄 JSON 로그 — 사람이 읽고, 오케스트레이터도 그대로 읽는다."""
    log.info(json.dumps(fields, ensure_ascii=False))


def setup_cli_logging() -> None:
    """[쓰임] 명령줄 실행용 로그 설정 — 메시지(JSON)만 표준 출력으로, httpx 요청 줄은 숨긴다.
    [이유] Windows 콘솔 기본 인코딩(cp949)은 '—' 같은 글자를 못 써서 로그 한 줄이 통째로 깨진다
           — 표준 출력을 UTF-8 로 바꾼다."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
