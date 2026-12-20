"""학습을 건너뛸지 정하기 시험 — 특징 표 Delta 버전이 지난 학습과 같으면 건너뛴다."""

from __future__ import annotations

from pathlib import Path

import pytest

from mdp.ml import version
from mdp.ml.data import DataError, latest_version


def _table(root: Path, versions: int) -> None:
    log = root / "gold" / "kr_vol_features" / "_delta_log"
    log.mkdir(parents=True)
    for v in range(versions):
        (log / f"{v:020d}.json").write_text("{}", encoding="utf-8")
    (log / "_staged_commits").mkdir()  # 로그 폴더 안의 다른 것은 버전이 아니다
    (log / f"{versions - 1:020d}.crc").write_text("{}", encoding="utf-8")


def test_latest_version_is_the_largest_log_number(tmp_path: Path) -> None:
    _table(tmp_path, 3)
    assert latest_version(tmp_path / "gold" / "kr_vol_features") == 2


def test_missing_table_stops_instead_of_guessing(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="특징 표가 없다"):
        latest_version(tmp_path / "gold" / "kr_vol_features")


def test_same_feature_version_is_skipped_and_a_new_one_trains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _table(tmp_path, 3)  # 지금 버전 2
    monkeypatch.setattr(version, "last_trained_version", lambda dsn: 2)
    assert not version.should_train(tmp_path, "dsn")
    monkeypatch.setattr(version, "last_trained_version", lambda dsn: 1)
    assert version.should_train(tmp_path, "dsn")


def test_never_trained_means_train(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _table(tmp_path, 1)
    monkeypatch.setattr(version, "last_trained_version", lambda dsn: None)
    assert version.should_train(tmp_path, "dsn")
