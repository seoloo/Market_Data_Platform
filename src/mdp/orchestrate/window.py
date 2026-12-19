"""돌릴 날 정하기 — 수동 실행은 매개변수에서, 예약 실행은 실행 시각의 한국 날짜에서.

언제 쓰나: DAG 템플릿이 ``{{ mdp_kr_day(params, logical_date) }}`` 처럼 부른다
          (Airflow 사용자 매크로).
읽고 쓰는 것: 없음.

규칙:
- 매개변수 ``day``(``YYYY-MM-DD``)가 있으면 그 날 — 수동 실행 · 지난 날 다시 돌리기.
- 없으면 실행 시각(``logical_date``)을 **한국 시각**으로 바꾼 날 — 평일 장 마감 뒤 예약이 그날을
  돌린다.
- 둘 다 없으면 멈춘다(어느 날을 돌릴지 모르는 채로 돌리지 않는다).

[이유] Airflow 는 시각을 UTC 로 준다. 한국 장은 UTC 로 00:00 ~ 06:30 이라 날짜는 대개 같지만,
       시간대를 한 함수에서만 바꿔 작업마다 다른 날을 돌리는 실수를 막는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Final
from zoneinfo import ZoneInfo

__all__ = ["KST", "mdp_kr_day"]

KST: Final = ZoneInfo("Asia/Seoul")


def mdp_kr_day(params: Mapping[str, Any], logical_date: datetime | None) -> str:
    """[쓰임] 위 규칙으로 돌릴 날 ``YYYY-MM-DD``."""
    text = str(params.get("day") or "").strip()
    if text:
        return date.fromisoformat(text).isoformat()
    if logical_date is None:
        raise ValueError("돌릴 날을 모른다 — 매개변수 day(YYYY-MM-DD)를 주거나 예약 실행으로")
    return logical_date.astimezone(KST).date().isoformat()
