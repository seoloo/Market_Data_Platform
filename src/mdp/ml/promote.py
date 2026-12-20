"""승격 판정 — 기준 모델 둘과 현재 운영 모델을 모두 이겨야 별칭 ``champion`` 을 옮긴다.

언제 쓰나: 학습이 시험 구간 RMSE 를 다 잰 뒤 :func:`decide` 로 판정하고, :func:`apply_decision` 이
          레지스트리의 별칭을 옮기거나 그대로 둔다.
읽고 쓰는 것: 레지스트리(:class:`ModelRegistry` 약속 — 실제는 :mod:`mdp.ml.tracking`).

[이유] 새 모델이 나올 때마다 바꾸지 않고 정해진 비교를 넘을 때만 바꾼다(ADR 0014 4 절). 같은
값(동률)은
       이긴 것이 아니다. 첫 학습처럼 ``champion`` 이 없으면 기준 모델 둘만 본다. 판정은 별칭 이동과
       분리한 순수 함수라 MLflow 없이 시험한다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Protocol

__all__ = [
    "BASELINE_EWMA",
    "BASELINE_PRIOR",
    "CHAMPION",
    "Decision",
    "ModelRegistry",
    "apply_decision",
    "decide",
]

BASELINE_PRIOR: Final = "prior_vol_20d"
BASELINE_EWMA: Final = "ewma_094"
CHAMPION: Final = "champion"


@dataclass(frozen=True)
class Decision:
    """[쓰임] 판정 결과 — 승격 여부, 사람이 읽는 이유, 비교한 RMSE(없는 비교는 None)."""

    promote: bool
    reason: str
    candidate_rmse: float
    compared: Mapping[str, float | None]


class ModelRegistry(Protocol):
    """[쓰임] 별칭을 옮기는 쪽의 약속 — 시험은 가짜를 끼운다."""

    def set_champion(self, version: str) -> None: ...


def decide(
    candidate_rmse: float, baselines: Mapping[str, float], champion_rmse: float | None
) -> Decision:
    """[쓰임] 후보 RMSE 가 기준 모델들과(있으면) 현재 champion 보다 모두 **엄격히** 낮을 때만 승격.
    [이유] NaN 은 어떤 비교도 이기지 못한다 — 학습이 깨진 모델이 승격되지 않게(fail-closed)."""
    compared: dict[str, float | None] = dict(baselines)
    compared[CHAMPION] = champion_rmse
    losing = [
        f"{name} {value:.6f}"
        for name, value in compared.items()
        if value is not None and not candidate_rmse < value
    ]
    if losing:
        return Decision(
            False,
            f"후보 RMSE {candidate_rmse:.6f} 이(가) 이기지 못함: " + ", ".join(losing),
            candidate_rmse,
            compared,
        )
    suffix = "" if champion_rmse is not None else " (champion 없음 — 기준 모델만 비교)"
    return Decision(
        True,
        f"후보 RMSE {candidate_rmse:.6f} 이(가) 모든 비교보다 낮음{suffix}",
        candidate_rmse,
        compared,
    )


def apply_decision(registry: ModelRegistry, version: str, decision: Decision) -> bool:
    """[쓰임] 승격이면 별칭을 ``version`` 으로 옮기고 True, 아니면 아무것도 하지 않고 False."""
    if decision.promote:
        registry.set_champion(version)
    return decision.promote
