"""학습과 예측이 같이 쓰는 이름, 상수 — 아무것도 import 하지 않는다.

언제 쓰나: 학습(:mod:`mdp.ml.train`)과 조회 API(:mod:`mdp.api.predict`)가 특징 열 순서, 등록 모델
이름을
          맞출 때. 조회 API 가 import 해도 되는 ``mdp.ml`` 의 유일한 모듈이다.
읽고 쓰는 것: 없음.

[이유] 모델은 열 **순서**로 입력을 받는다. 학습과 예측이 각자 열 목록을 적으면 한쪽만 고쳐질 때
조용히
       엉뚱한 값을 낸다 — 한 곳에 둔다.
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "ANNUALIZATION_DAYS",
    "CHAMPION_ALIAS",
    "FEATURE_COLUMNS",
    "FEATURE_TABLE_PARTS",
    "HORIZON_DAYS",
    "LABEL_COLUMN",
    "REGISTERED_MODEL_NAME",
]

FEATURE_TABLE_PARTS: Final = ("gold", "kr_vol_features")
"""``<레이크>/gold/kr_vol_features`` — 특징 표 위치."""
FEATURE_COLUMNS: Final = (
    "ret_1d",
    "vol_5d",
    "vol_20d",
    "vol_60d",
    "volume_ratio_20d",
    "market_vol_20d",
)
"""모델 입력 열 — 이 순서."""
LABEL_COLUMN: Final = "label_vol_20d"
HORIZON_DAYS: Final = 20
"""정답이 보는 앞 거래일 수(``gold.kr_vol_features.LABEL_HORIZON_DAYS`` 와 같다 — 시험이 맞춘다)."""
ANNUALIZATION_DAYS: Final = 252
REGISTERED_MODEL_NAME: Final = "kr_vol_20d"
CHAMPION_ALIAS: Final = "champion"
